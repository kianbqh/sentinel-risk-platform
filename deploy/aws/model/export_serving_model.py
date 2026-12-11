"""Export sentinel-risk-platform's committed serving model (serving/model/model.joblib) to model.json.

This is the model the platform's gateway already serves; the AWS module serves the *same* artifact.
  python model/export_serving_model.py            # reads ../../serving/model, writes model/artifacts/model.json
Needs scikit-learn + joblib (already in requirements.txt); the Lambda image itself needs neither.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import joblib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from features import FEATURE_COLS  # noqa: E402

DEFAULT_SRC = ROOT.parents[1] / "serving" / "model"  # <repo>/serving/model when this module lives in deploy/aws


def export(src: Path, out: Path) -> dict:
    pipe = joblib.load(src / "model.joblib")
    meta = json.loads((src / "model_meta.json").read_text())
    if meta["features"] != FEATURE_COLS:
        raise SystemExit("feature contract mismatch between serving/model_meta.json and app/features.py")
    scaler, lr = pipe.named_steps["standardscaler"], pipe.named_steps["logisticregression"]
    spec = {"model": meta["model"], "features": FEATURE_COLS,
            "scaler_mean": scaler.mean_.tolist(), "scaler_scale": scaler.scale_.tolist(),
            "coef": lr.coef_[0].tolist(), "intercept": float(lr.intercept_[0]),
            "threshold": float(meta["threshold"]), "target_precision": meta.get("target_precision"),
            "test_metrics": meta.get("test_metrics"), "source": "sentinel-risk-platform/serving/model"}
    spec["version"] = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(spec, indent=1))
    (out.parent / "metrics.json").write_text(json.dumps(meta.get("test_metrics") or {}, indent=1))
    return spec


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--out", type=Path, default=ROOT / "model" / "artifacts" / "model.json")
    a = ap.parse_args()
    s = export(a.src, a.out)
    print(f"[export] {s['model']} version={s['version']} threshold={s['threshold']:.6f} -> {a.out}")
    print("[export] test_metrics:", json.dumps(s["test_metrics"]))
