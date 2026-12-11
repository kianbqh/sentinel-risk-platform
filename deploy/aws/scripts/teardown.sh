#!/usr/bin/env bash
# Delete only the recorded application stack and uploaded model VersionId.
# SAM-managed packaging/image resources are reported, never broadly cleared.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v python >/dev/null || { echo 'missing: python'; exit 1; }
python - <<'PY'
import fcntl
import json
import os
from pathlib import Path

import boto3


def save(path, state):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w') as stream:
        json.dump(state, stream, indent=2, default=str)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def code(error):
    return getattr(error, 'response', {}).get('Error', {}).get('Code')


def stack_or_absent(cfn, stack_id):
    try:
        return cfn.describe_stacks(StackName=stack_id)['Stacks'][0]
    except Exception as error:
        details = getattr(error, 'response', {}).get('Error', {})
        if details.get('Code') == 'ValidationError' and 'does not exist' in details.get('Message', ''):
            return None
        raise  # AccessDenied, expired sessions and network failure do not mean deleted.


def verify_stack(stack, state):
    if (stack['StackId'] != state['stack_id'] or stack['StackName'] != state['stack_name']
            or str(stack['CreationTime']) != state['creation_time']):
        raise RuntimeError('Stack ID/name/creation identity differs; no deletion')
    if stack['StackStatus'] != 'REVIEW_IN_PROGRESS':
        if {t['Key']: t['Value'] for t in stack.get('Tags', [])}.get('SentinelDeployRun') != state['run_token']:
            raise RuntimeError('Stack ownership tag differs; no deletion')


def owned_version_only(s3, state):
    items, markers = [], []
    for page in s3.get_paginator('list_object_versions').paginate(Bucket=state['bucket'], ExpectedBucketOwner=state['account']):
        items += page.get('Versions', [])
        markers += page.get('DeleteMarkers', [])
    if markers:
        raise RuntimeError('Unexpected delete markers; refusing object/stack deletion')
    model = state.get('model')
    expected = (model['key'], model['version_id']) if model and model.get('version_id') else None
    if len(items) > 1 or any((v['Key'], v['VersionId']) != expected for v in items):
        raise RuntimeError('Extra or unrecorded object versions; refusing object/stack deletion')
    if items:
        v = items[0]
        metadata = s3.head_object(Bucket=state['bucket'], Key=v['Key'], VersionId=v['VersionId'],
                                  ExpectedBucketOwner=state['account']).get('Metadata', {})
        if metadata.get('sentinel-deploy-run') != state['run_token'] or metadata.get('sha256') != model['sha256']:
            raise RuntimeError('Recorded model version metadata differs; no deletion')
    return items


def main():
    if any(k.startswith('AWS_ENDPOINT_URL') for k in os.environ):
        raise RuntimeError('Remove local endpoint overrides before teardown')
    receipt = Path(os.environ.get('DEPLOY_STATE', 'results/deployment.json')).resolve()
    if not receipt.is_file():
        raise RuntimeError('No deployment receipt; a stack name alone is never a cleanup target')
    with receipt.with_name(receipt.name + '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(receipt.read_text())
        if state.get('schema') != 1 or not state.get('new_stack_verified') or not state.get('stack_id'):
            raise RuntimeError('No verified new StackId recorded; inspect SAM state without automatic deletion')
        prefix = f"arn:aws:cloudformation:{state['region']}:{state['account']}:stack/{state['stack_name']}/"
        if not state['stack_id'].startswith(prefix):
            raise RuntimeError('Receipt ARN does not match account/region/name')
        requested = os.environ.get('AWS_REGION', os.environ.get('AWS_DEFAULT_REGION'))
        if requested and requested != state['region']:
            raise RuntimeError('Requested region differs from receipt')
        session = boto3.Session(region_name=state['region'])
        if session.client('sts').get_caller_identity()['Account'] != state['account']:
            raise RuntimeError('Authenticated account differs from deployment receipt')
        cfn, s3, ecr = (session.client(service) for service in ('cloudformation', 's3', 'ecr'))
        print(f"Target: {state['stack_id']} (account {state['account']}, region {state['region']})")
        stack = stack_or_absent(cfn, state['stack_id'])
        if stack and stack['StackStatus'] != 'DELETE_COMPLETE':
            verify_stack(stack, state)
            if stack['StackStatus'] != 'DELETE_IN_PROGRESS':
                if stack['StackStatus'] == 'REVIEW_IN_PROGRESS':
                    change = cfn.describe_change_set(ChangeSetName=state['change_set_id'], StackName=state['stack_id'])
                    if (change['StackId'] != state['stack_id'] or
                            {t['Key']: t['Value'] for t in change.get('Tags', [])}.get('SentinelDeployRun') != state['run_token']):
                        raise RuntimeError('Review change-set ownership differs')
                else:
                    resources = []
                    for page in cfn.get_paginator('list_stack_resources').paginate(StackName=state['stack_id']):
                        resources += page['StackResourceSummaries']
                    buckets = [r for r in resources if r['ResourceType'] == 'AWS::S3::Bucket' and r.get('PhysicalResourceId')]
                    if len(buckets) > 1 or (buckets and buckets[0]['LogicalResourceId'] != 'ModelBucket'):
                        raise RuntimeError('Unexpected bucket inventory; no stack deletion')
                    if buckets:
                        bucket = buckets[0]['PhysicalResourceId']
                        if state.get('bucket') and state['bucket'] != bucket:
                            raise RuntimeError('Bucket differs from deployment receipt')
                        state['bucket'] = bucket
                        try:
                            tags = s3.get_bucket_tagging(Bucket=bucket, ExpectedBucketOwner=state['account'])['TagSet']
                        except Exception as error:
                            if code(error) not in ('NoSuchBucket', '404', 'NotFound'):
                                raise
                        else:
                            if {t['Key']: t['Value'] for t in tags}.get('aws:cloudformation:stack-id') != state['stack_id']:
                                raise RuntimeError('Bucket lacks the exact CloudFormation stack tag')
                            items = owned_version_only(s3, state)
                            save(receipt, state)
                            if items:
                                s3.delete_object(Bucket=bucket, Key=items[0]['Key'], VersionId=items[0]['VersionId'],
                                                 ExpectedBucketOwner=state['account'])
                            if owned_version_only(s3, state):
                                raise RuntimeError('Model version remains; no stack deletion')
                state['status'] = 'deleting_application'
                save(receipt, state)
                cfn.delete_stack(StackName=state['stack_id'])
            cfn.get_waiter('stack_delete_complete').wait(StackName=state['stack_id'])
        final = stack_or_absent(cfn, state['stack_id'])
        if final and final['StackStatus'] != 'DELETE_COMPLETE':
            raise RuntimeError('Exact application stack has not been deleted')
        if state.get('bucket'):
            try:
                s3.head_bucket(Bucket=state['bucket'], ExpectedBucketOwner=state['account'])
            except Exception as error:
                if code(error) not in ('404', 'NoSuchBucket', 'NotFound'):
                    raise
            else:
                raise RuntimeError('Model bucket still exists; not claiming application deletion')
        repository = state.get('image_repository')
        if repository:
            try:
                current = ecr.describe_repositories(registryId=state['account'], repositoryNames=[repository['name']])['repositories'][0]
            except Exception as error:
                if code(error) != 'RepositoryNotFoundException':
                    raise
                state['sam_image_repository_status'] = 'verified absent'
            else:
                if current['repositoryArn'] != repository['arn'] or str(current['createdAt']) != repository['created_at']:
                    raise RuntimeError('Image repository identity changed; no image/repository deletion attempted')
                state['sam_image_repository_status'] = 'retained SAM-managed artifact; no exclusive ownership assumed'
                print(f"SAM-managed ECR retained: {repository['arn']} (image {repository['digest']})")
        else:
            state['sam_image_repository_status'] = 'not recorded; inspect SAM helper for packaging artifacts'
        state['status'] = 'deleted_application_sam_artifacts_may_remain'
        save(receipt, state)
        print('Exact application stack and recorded model bucket verified deleted.')
        print('SAM-managed packaging buckets/template objects and retained ECR repositories were NOT cleared. This is not a zero-resource claim.')


if __name__ == '__main__':
    main()
PY
