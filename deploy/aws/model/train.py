"""Train the fraud model on the public credit-card fraud dataset and export it for serving.

  python model/train.py                 # downloads data (73 MB) on first run, ~1 min on a laptop
Outputs
  model/artifacts/model.json     portable model (scaler + logistic regression + threshold)
  model/artifacts/metrics.json   out-of-time test metrics
  data/sample_requests.jsonl     test-set transactions as /score requests (for load tests)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "model"))
from features import FEATURE_COLS, PCA_COLS  # noqa: E402
from offline_features import build_features  # noqa: E402

# OpenML dataset 1597 ("creditcard", ULB / Worldline), public, no login. Same source as sentinel-risk-platform.
DATASET_URL = "https://data.openml.org/datasets/0000/1597/dataset_1597.pq"
DATA = ROOT / "data" / "creditcard.parquet"
ART = ROOT / "model" / "artifacts"
SEED = 42
TARGET_PRECISION = 0.90


def load() -> pd.DataFrame:
    DATA.parent.mkdir(parents=True, exist_ok=True)
    if not DATA.exists():
        print(f"[data] downloading {DATASET_URL}")
        urllib.request.urlretrieve(DATASET_URL, DATA)
    df = pd.read_parquet(DATA)
    df["label"] = df["Class"].astype(str).str.strip("'\"").astype(int)
    df = df.drop(columns=["Class"]).drop_duplicates().reset_index(drop=True)
    return df.sort_values("Time", kind="stable").reset_index(drop=True)


def threshold_at_precision(y, s, target):
    p, _, thr = precision_recall_curve(y, s)
    ok = np.where(p[:-1] >= target)[0]
    return float(thr[ok[0]]) if len(ok) else 1.0


def evaluate(y, s, thr):
    pred = s >= thr
    tp = int((pred & (y == 1)).sum())
    return {"pr_auc": float(average_precision_score(y, s)), "roc_auc": float(roc_auc_score(y, s)),
            "threshold": thr, "precision_at_thr": tp / max(int(pred.sum()), 1),
            "recall_at_thr": tp / max(int((y == 1).sum()), 1), "flagged": int(pred.sum()),
            "positives": int((y == 1).sum()), "rows": int(len(y))}


def export(pipe, threshold: float, metrics: dict) -> dict:
    scaler, lr = pipe.named_steps["standardscaler"], pipe.named_steps["logisticregression"]
    spec = {"model": "logreg_balanced", "features": FEATURE_COLS,
            "scaler_mean": scaler.mean_.tolist(), "scaler_scale": scaler.scale_.tolist(),
            "coef": lr.coef_[0].tolist(), "intercept": float(lr.intercept_[0]),
            "threshold": threshold, "target_precision": TARGET_PRECISION, "test_metrics": metrics}
    spec["version"] = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]
    return spec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample-requests", type=int, default=5000)
    args = ap.parse_args()
    t0 = time.perf_counter()
    df = build_features(load())
    cutoff = df["Time"].quantile(0.8, interpolation="lower")
    train, test = df[df.Time <= cutoff], df[df.Time > cutoff]
    vcut = train["Time"].quantile(0.8, interpolation="lower")
    fit, val = train[train.Time <= vcut], train[train.Time > vcut]
    pipe = make_pipeline(StandardScaler(),
                         LogisticRegression(class_weight="balanced", max_iter=3000, random_state=SEED))
    pipe.fit(fit[FEATURE_COLS].to_numpy(), fit["label"].to_numpy())
    thr = threshold_at_precision(val["label"].to_numpy(), pipe.predict_proba(val[FEATURE_COLS].to_numpy())[:, 1],
                                 TARGET_PRECISION)
    s_test = pipe.predict_proba(test[FEATURE_COLS].to_numpy())[:, 1]
    metrics = evaluate(test["label"].to_numpy(), s_test, thr)
    metrics["split"] = {"fit": len(fit), "val": len(val), "test": len(test), "time_cutoff_s": float(cutoff)}
    spec = export(pipe, thr, metrics)
    ART.mkdir(parents=True, exist_ok=True)
    (ART / "model.json").write_text(json.dumps(spec, indent=1))
    (ART / "metrics.json").write_text(json.dumps(metrics, indent=2))
    # Requests for load tests: test-set rows in arrival order
    with open(ROOT / "data" / "sample_requests.jsonl", "w") as f:
        for i, r in enumerate(test.head(args.sample_requests).itertuples(index=False)):
            row = r._asdict()
            f.write(json.dumps({"txn_id": f"test-{i:06d}", "amount": float(row["Amount"]), "time": float(row["Time"]),
                                "features": {c: float(row[c]) for c in PCA_COLS}, "label": int(row["label"])}) + "\n")
    print(json.dumps(metrics, indent=2))
    print(f"[train] model version {spec['version']} -> {ART / 'model.json'}  ({time.perf_counter() - t0:.1f}s)")


if __name__ == "__main__":
    main()
