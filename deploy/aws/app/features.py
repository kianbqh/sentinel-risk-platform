"""Feature contract shared by offline training and online serving.

Mirrors sentinel-risk-platform's 34-feature contract (V1..V28, Amount + 5 engineered
features). Velocity features use a sliding window of per-minute buckets so they can be
maintained incrementally in DynamoDB: a transaction at time t (seconds) falls into
bucket b = floor(t / 60); its window is buckets [b - 60, b] (~1 hour), *including* itself.
The identical definition is implemented offline (pandas) and online (DynamoDB), and
tests/test_features.py checks that the two agree to 1e-9.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

PCA_COLS = [f"V{i}" for i in range(1, 29)]
ENGINEERED_COLS = ["log_amount", "hour_of_day", "txn_count_1h", "amount_ratio_1h", "amount_z_1h"]
FEATURE_COLS = PCA_COLS + ["Amount"] + ENGINEERED_COLS
BUCKET_SECONDS = 60
WINDOW_BUCKETS = 60  # previous 60 full minutes + current minute


def bucket_of(t: float) -> int:
    return int(math.floor(t / BUCKET_SECONDS))


@dataclass
class WindowAgg:
    count: float = 0.0
    total: float = 0.0
    total_sq: float = 0.0


def engineered(amount: float, t: float, agg: WindowAgg) -> dict[str, float]:
    """Engineered features given the window aggregate (which already includes this txn)."""
    n = max(agg.count, 1.0)
    mean = agg.total / n
    var = max(agg.total_sq / n - mean * mean, 0.0)
    std = math.sqrt(var)
    return {
        "log_amount": math.log1p(amount),
        "hour_of_day": float(int((t % 86400) // 3600)),
        "txn_count_1h": float(agg.count),
        "amount_ratio_1h": amount / (mean + 1.0),
        "amount_z_1h": (amount - mean) / std if std > 1e-9 else 0.0,
    }


def feature_vector(pca: dict[str, float], amount: float, eng: dict[str, float]) -> list[float]:
    return [float(pca[c]) for c in PCA_COLS] + [float(amount)] + [eng[c] for c in ENGINEERED_COLS]
