#!/usr/bin/env bash
# STACK/STACK_PREFIX is a prefix: every deployment creates a unique application stack.
# Keep DEPLOY_STATE (default results/deployment.json) for verified teardown.
set -euo pipefail
cd "$(dirname "$0")/.."
for c in sam docker python; do command -v "$c" >/dev/null || { echo "missing: $c"; exit 1; }; done
[ -f model/artifacts/model.json ] || python model/export_serving_model.py
python - <<'PY'
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import urllib.request

import boto3


def save(path, state):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w') as stream:
        json.dump(state, stream, indent=2, default=str)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def missing_stack(error):
    details = getattr(error, 'response', {}).get('Error', {})
    return details.get('Code') == 'ValidationError' and 'does not exist' in details.get('Message', '')


def verify_new_changeset(stack, change, state):
    prefix = f"arn:aws:cloudformation:{state['region']}:{state['account']}:stack/{state['stack_name']}/"
    tags = {t['Key']: t['Value'] for t in change.get('Tags', [])}
    changes = change.get('Changes', [])
    if (stack['StackStatus'] != 'REVIEW_IN_PROGRESS' or not stack['StackId'].startswith(prefix)
            or change['StackId'] != stack['StackId'] or change.get('ExecutionStatus') != 'AVAILABLE'
            or change.get('Status') != 'CREATE_COMPLETE' or change.get('NextToken')
            or change.get('ImportExistingResources') or tags.get('SentinelDeployRun') != state['run_token']
            or not changes or any(c.get('ResourceChange', {}).get('Action') != 'Add' for c in changes)):
        raise RuntimeError('Not a new, run-tagged, add-only review stack; no change set execution')


def main():
    if any(k.startswith('AWS_ENDPOINT_URL') for k in os.environ):
        raise RuntimeError('Remove local endpoint overrides before deployment')
    receipt = Path(os.environ.get('DEPLOY_STATE', 'results/deployment.json')).resolve()
    receipt.parent.mkdir(parents=True, exist_ok=True)
    with receipt.with_name(receipt.name + '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if receipt.exists():
            old = json.loads(receipt.read_text())
            if not old.get('status', '').startswith('deleted_application'):
                raise RuntimeError('Unfinished receipt exists; teardown with the same DEPLOY_STATE first')
            archive = receipt.parent / 'deployments' / (old['stack_name'] + '.json')
            archive.parent.mkdir(exist_ok=True)
            if not archive.exists():
                shutil.copyfile(receipt, archive)
        region = os.environ.get('AWS_REGION', os.environ.get('AWS_DEFAULT_REGION', 'us-west-2'))
        session = boto3.Session(region_name=region)
        account = session.client('sts').get_caller_identity()['Account']
        cfn, s3, ecr = (session.client(service) for service in ('cloudformation', 's3', 'ecr'))
        prefix = os.environ.get('STACK_PREFIX', os.environ.get('STACK', 'sentinel-serving'))
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9-]{0,69}', prefix):
            raise RuntimeError('STACK_PREFIX must be 1-70 letters/digits/hyphens, starting with a letter')
        token = secrets.token_hex(16)
        name = prefix + '-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S') + '-' + token[:12]
        try:
            cfn.describe_stacks(StackName=name)
        except Exception as error:
            if not missing_stack(error):
                raise
        else:
            raise RuntimeError('Generated stack already exists; updates are not allowed')
        state = dict(schema=1, status='preparing', stack_name=name, run_token=token,
                     account=account, region=region, stack_id=None, model=None)
        save(receipt, state)
        try:
            subprocess.run(['sam', 'build', '--template', 'template.yaml'], cwd='infra', check=True)
            command = ['sam', 'deploy', '--stack-name', name, '--region', region, '--capabilities', 'CAPABILITY_IAM',
                       '--resolve-s3', '--resolve-image-repos', '--no-confirm-changeset', '--no-execute-changeset',
                       '--tags', 'SentinelDeployRun=' + token]
            if os.environ.get('ALARM_EMAIL'):
                command += ['--parameter-overrides', 'AlarmEmail=' + os.environ['ALARM_EMAIL']]
            state['status'] = 'preparing_change_set'
            save(receipt, state)
            subprocess.run(command, cwd='infra', check=True)
            stack = cfn.describe_stacks(StackName=name)['Stacks'][0]
            candidates = []
            for page in cfn.get_paginator('list_change_sets').paginate(StackName=name):
                candidates += [s for s in page['Summaries']
                               if s['Status'] == 'CREATE_COMPLETE' and s['ExecutionStatus'] == 'AVAILABLE']
            if len(candidates) != 1:
                raise RuntimeError('Expected exactly one available new change set')
            change = cfn.describe_change_set(ChangeSetName=candidates[0]['ChangeSetId'], StackName=stack['StackId'])
            verify_new_changeset(stack, change, state)
            state.update(stack_id=stack['StackId'], creation_time=str(stack['CreationTime']),
                         change_set_id=change['ChangeSetId'], new_stack_verified=True, status='creating_stack')
            save(receipt, state)  # Durable exact identity before executing the CREATE review.
            cfn.execute_change_set(ChangeSetName=change['ChangeSetId'], StackName=stack['StackId'], ClientRequestToken=token)
            cfn.get_waiter('stack_create_complete').wait(StackName=stack['StackId'])
            stack = cfn.describe_stacks(StackName=state['stack_id'])['Stacks'][0]
            if (stack['StackId'] != state['stack_id'] or str(stack['CreationTime']) != state['creation_time']
                    or {t['Key']: t['Value'] for t in stack.get('Tags', [])}.get('SentinelDeployRun') != token):
                raise RuntimeError('Created stack identity differs from receipt')
            outputs = {o['OutputKey']: o['OutputValue'] for o in stack['Outputs']}
            resources = []
            for page in cfn.get_paginator('list_stack_resources').paginate(StackName=state['stack_id']):
                resources += page['StackResourceSummaries']
            physical = {r['LogicalResourceId']: r.get('PhysicalResourceId') for r in resources}
            bucket = outputs['ModelBucketName']
            if bucket != physical.get('ModelBucket') or outputs['FunctionName'] != physical.get('ScoringFunction'):
                raise RuntimeError('Outputs differ from exact resource inventory')
            state.update(outputs=outputs, bucket=bucket, resources=resources)
            save(receipt, state)
            image = session.client('lambda').get_function(FunctionName=outputs['FunctionName'])['Code']['ResolvedImageUri']
            match = re.fullmatch(rf'{account}\.dkr\.ecr\.{re.escape(region)}\.amazonaws\.com/(.+)@(sha256:[0-9a-f]{{64}})', image)
            if not match:
                raise RuntimeError('Unexpected image registry or unresolved digest')
            repository = ecr.describe_repositories(registryId=account, repositoryNames=[match[1]])['repositories'][0]
            state['image_repository'] = dict(name=repository['repositoryName'], arn=repository['repositoryArn'],
                created_at=str(repository['createdAt']), resolved_image_uri=image, digest=match[2])
            save(receipt, state)
            if s3.get_bucket_versioning(Bucket=bucket, ExpectedBucketOwner=account).get('Status') != 'Enabled':
                raise RuntimeError('Model bucket versioning is not enabled')
            for page in s3.get_paginator('list_object_versions').paginate(Bucket=bucket, ExpectedBucketOwner=account):
                if page.get('Versions') or page.get('DeleteMarkers'):
                    raise RuntimeError('New bucket has objects/markers; refusing upload')
            model = Path('model/artifacts/model.json').read_bytes()
            state['model'] = dict(key='models/model.json', version_id=None, sha256=hashlib.sha256(model).hexdigest())
            save(receipt, state)
            uploaded = s3.put_object(Bucket=bucket, Key=state['model']['key'], Body=model, ContentType='application/json',
                ExpectedBucketOwner=account, Metadata={'sentinel-deploy-run': token, 'sha256': state['model']['sha256']})
            if not uploaded.get('VersionId') or uploaded['VersionId'] == 'null':
                raise RuntimeError('No exact model VersionId returned; retain receipt for inspection')
            state['model']['version_id'] = uploaded['VersionId']
            state['status'] = 'deployed'
            save(receipt, state)
            Path('results/api_url.txt').write_text(outputs['ApiUrl'] + '\n')
            with urllib.request.urlopen(outputs['ApiUrl'] + '/health', timeout=30) as response:
                print(response.read().decode())
            body = dict(txn_id='smoke-' + token, amount=42.0, time=1000.0, features={f'V{i}': 0.0 for i in range(1, 29)})
            request = urllib.request.Request(outputs['ApiUrl'] + '/score', data=json.dumps(body).encode(),
                                             headers={'content-type': 'application/json'})
            with urllib.request.urlopen(request, timeout=30) as response:
                print(response.read().decode())
            print(f"Deployed {state['stack_id']} (account {account}, region {region}). Receipt: {receipt}")
            print('Use make teardown with the same DEPLOY_STATE. SAM-managed packaging/image artifacts may remain.')
        except BaseException:
            state['status'] = 'failed'
            save(receipt, state)
            print(f'Deployment stopped. Keep {receipt}; no cleanup target is inferred from a fixed stack name.')
            raise


if __name__ == '__main__':
    main()
PY
