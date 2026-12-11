"""Training/serving parity: the pandas batch features must equal what the DynamoDB feature store
computes online when the same stream is replayed through it."""
import boto3
import numpy as np
import pandas as pd

from feature_store import DynamoFeatureStore
from features import ENGINEERED_COLS, engineered
from offline_features import build_features


def _stream(n=1500, seed=3):
    rng = np.random.default_rng(seed)
    t = np.sort(rng.uniform(0, 3 * 3600, size=n)).round(0)  # 3 hours, many same-second ties
    amt = rng.lognormal(3, 1.3, size=n).round(2)
    amt[::97] = 0.0
    return pd.DataFrame({"Time": t, "Amount": amt})


def test_offline_equals_online(aws_env):
    df = _stream()
    off = build_features(df)
    store = DynamoFeatureStore(boto3.resource("dynamodb").Table(aws_env["FEATURE_TABLE"]))
    rows = []
    for r in df.itertuples(index=False):
        agg = store.record_and_aggregate("global", r.Time, r.Amount, 1_700_000_000)
        rows.append(engineered(r.Amount, r.Time, agg))
    on = pd.DataFrame(rows)
    for c in ENGINEERED_COLS:
        np.testing.assert_allclose(on[c].to_numpy(), off[c].to_numpy(), rtol=1e-9, atol=1e-9, err_msg=c)


def test_window_is_about_one_hour():
    df = pd.DataFrame({"Time": [0.0, 1800.0, 3599.0, 3700.0, 7300.0], "Amount": [10.0, 20, 30, 40, 50]})
    off = build_features(df)
    # t=3700 -> bucket 61, window [1, 61] excludes t=0 (bucket 0);
    # t=7300 -> bucket 121, window [61, 121] still includes t=3700
    assert off["txn_count_1h"].tolist() == [1, 2, 3, 3, 2]


def test_entities_are_isolated(aws_env):
    store = DynamoFeatureStore(boto3.resource("dynamodb").Table(aws_env["FEATURE_TABLE"]))
    store.record_and_aggregate("card-a", 100, 5.0, 0)
    store.record_and_aggregate("card-a", 110, 7.0, 0)
    agg_b = store.record_and_aggregate("card-b", 120, 9.0, 0)
    assert agg_b.count == 1 and agg_b.total == 9.0
