import json

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from features import FEATURE_COLS
from model import LogisticModel
from train import export


def test_exported_json_matches_sklearn():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(3000, len(FEATURE_COLS))) * rng.uniform(0.1, 50, size=len(FEATURE_COLS))
    y = (X[:, 0] / 10 + X[:, 3] / 5 + rng.normal(size=3000) > 1.5).astype(int)
    pipe = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=2000))
    pipe.fit(X, y)
    spec = export(pipe, 0.5, {})
    m = LogisticModel.from_json(json.dumps(spec))
    ref = pipe.predict_proba(X[:500])[:, 1]
    got = np.array([m.predict_proba(list(r)) for r in X[:500]])
    assert np.max(np.abs(ref - got)) < 1e-12
    assert m.version == spec["version"]


def test_extreme_logits_are_stable():
    spec = {"features": ["a"], "scaler_mean": [0.0], "scaler_scale": [1.0], "coef": [1.0], "intercept": 0.0,
            "threshold": 0.5}
    m = LogisticModel(spec)
    assert m.predict_proba([1000.0]) == 1.0
    assert m.predict_proba([-1000.0]) == 0.0


def test_shipped_artifact_loads():
    from pathlib import Path

    p = Path(__file__).resolve().parents[1] / "model" / "artifacts" / "model.json"
    m = LogisticModel.from_json(p.read_text())
    assert m.features == FEATURE_COLS
    assert 0 < m.threshold <= 1


def test_exported_serving_model_matches_sklearn(tmp_path):
    """The Lambda-side model reproduces sentinel's committed joblib pipeline (skipped outside the monorepo)."""
    import random
    from pathlib import Path

    import pytest

    src = Path(__file__).resolve().parents[3] / "serving" / "model"
    if not (src / "model.joblib").exists():
        pytest.skip("not inside sentinel-risk-platform")
    import joblib
    import numpy as np
    from export_serving_model import export

    spec = export(src, tmp_path / "model.json")
    m = LogisticModel(spec)
    pipe = joblib.load(src / "model.joblib")
    rnd = random.Random(0)
    X = np.array([[rnd.gauss(0, 3) for _ in FEATURE_COLS] for _ in range(200)])
    ref = pipe.predict_proba(X)[:, 1]
    got = np.array([m.predict_proba(list(x)) for x in X])
    assert np.abs(ref - got).max() < 1e-9
