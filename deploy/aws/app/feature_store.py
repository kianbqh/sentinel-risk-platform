"""Online feature store on DynamoDB: per-entity per-minute aggregates (count, sum, sum of squares).

Table schema: PK entity_id (S), SK minute (N); attributes cnt, amt, amt_sq (N), expires_at (TTL).
One UpdateItem (atomic ADD) + one Query (<= 61 items) per scored transaction.
"""
from __future__ import annotations

from decimal import Decimal

from boto3.dynamodb.conditions import Key

from features import BUCKET_SECONDS, WINDOW_BUCKETS, WindowAgg, bucket_of

TTL_SECONDS = 2 * 3600


class DynamoFeatureStore:
    def __init__(self, table):
        self.table = table

    def record_and_aggregate(self, entity_id: str, t: float, amount: float, now_epoch: int) -> WindowAgg:
        b = bucket_of(t)
        amt = Decimal(repr(float(amount)))
        self.table.update_item(
            Key={"entity_id": entity_id, "minute": b},
            UpdateExpression="ADD cnt :one, amt :a, amt_sq :a2 SET expires_at = :ttl",
            ExpressionAttributeValues={
                ":one": 1,
                ":a": amt,
                ":a2": amt * amt,
                ":ttl": now_epoch + TTL_SECONDS,
            },
        )
        resp = self.table.query(
            KeyConditionExpression=Key("entity_id").eq(entity_id) & Key("minute").between(b - WINDOW_BUCKETS, b),
            ConsistentRead=True,
        )
        agg = WindowAgg()
        for it in resp["Items"]:
            agg.count += float(it["cnt"])
            agg.total += float(it["amt"])
            agg.total_sq += float(it["amt_sq"])
        return agg


__all__ = ["DynamoFeatureStore", "BUCKET_SECONDS"]
