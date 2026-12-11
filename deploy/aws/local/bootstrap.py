"""Create the S3 bucket + DynamoDB tables (same schema as infra/template.yaml) and upload model.json
against any AWS-compatible endpoint (moto server, LocalStack) - used by local mode and tests."""
from __future__ import annotations

from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
NAMES = {"MODEL_BUCKET": "sentinel-local-models", "FEATURE_TABLE": "sentinel-local-features",
         "PREDICTION_TABLE": "sentinel-local-predictions", "MODEL_KEY": "models/model.json"}


def bootstrap(endpoint_url: str | None = None, model_path: Path = ROOT / "model" / "artifacts" / "model.json",
              region: str = "us-west-2") -> dict:
    s3 = boto3.client("s3", endpoint_url=endpoint_url, region_name=region)
    ddb = boto3.client("dynamodb", endpoint_url=endpoint_url, region_name=region)
    existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
    if NAMES["MODEL_BUCKET"] not in existing:
        s3.create_bucket(Bucket=NAMES["MODEL_BUCKET"], CreateBucketConfiguration={"LocationConstraint": region})
    s3.put_object(Bucket=NAMES["MODEL_BUCKET"], Key=NAMES["MODEL_KEY"], Body=model_path.read_bytes())
    tables = set(ddb.list_tables()["TableNames"])
    if NAMES["FEATURE_TABLE"] not in tables:
        ddb.create_table(TableName=NAMES["FEATURE_TABLE"], BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "entity_id", "AttributeType": "S"},
                                               {"AttributeName": "minute", "AttributeType": "N"}],
                         KeySchema=[{"AttributeName": "entity_id", "KeyType": "HASH"},
                                    {"AttributeName": "minute", "KeyType": "RANGE"}])
    if NAMES["PREDICTION_TABLE"] not in tables:
        ddb.create_table(TableName=NAMES["PREDICTION_TABLE"], BillingMode="PAY_PER_REQUEST",
                         AttributeDefinitions=[{"AttributeName": "txn_id", "AttributeType": "S"}],
                         KeySchema=[{"AttributeName": "txn_id", "KeyType": "HASH"}])
    return dict(NAMES)
