"""Offline (batch) implementation of the feature contract in app/features.py, vectorised in pandas."""
from __future__ import annotations

import numpy as np
import pandas as pd

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from features import BUCKET_SECONDS, WINDOW_BUCKETS  # noqa: E402


def build_features(df: pd.DataFrame, time_col: str = "Time", amount_col: str = "Amount") -> pd.DataFrame:
    """Rows must be in arrival order (the order the online service would see them)."""
    out = df.copy()
    t = out[time_col].to_numpy(dtype=float)
    a = out[amount_col].to_numpy(dtype=float)
    b = np.floor(t / BUCKET_SECONDS).astype(np.int64)
    b0 = b.min()
    nb = int(b.max() - b0 + 1)
    idx = b - b0
    cnt = np.bincount(idx, minlength=nb).astype(float)
    s1 = np.bincount(idx, weights=a, minlength=nb)
    s2 = np.bincount(idx, weights=a * a, minlength=nb)
    # prefix sums over whole buckets: P[k] = sum of buckets < k
    P = [np.concatenate([[0.0], np.cumsum(x)]) for x in (cnt, s1, s2)]
    lo = np.maximum(idx - WINDOW_BUCKETS, 0)
    prev = [p[idx] - p[lo] for p in P]  # buckets [b-60, b-1]
    # running totals inside the current bucket, up to and including this row
    g = pd.Series(idx)
    cur_cnt = g.groupby(g).cumcount().to_numpy() + 1.0
    cur_s1 = pd.Series(a).groupby(idx).cumsum().to_numpy()
    cur_s2 = pd.Series(a * a).groupby(idx).cumsum().to_numpy()
    n = prev[0] + cur_cnt
    tot = prev[1] + cur_s1
    tot2 = prev[2] + cur_s2
    mean = tot / np.maximum(n, 1.0)
    std = np.sqrt(np.maximum(tot2 / np.maximum(n, 1.0) - mean * mean, 0.0))
    out["log_amount"] = np.log1p(a)
    out["hour_of_day"] = ((t % 86400) // 3600).astype(int).astype(float)
    out["txn_count_1h"] = n
    out["amount_ratio_1h"] = a / (mean + 1.0)
    out["amount_z_1h"] = np.where(std > 1e-9, (a - mean) / np.where(std > 1e-9, std, 1.0), 0.0)
    return out
