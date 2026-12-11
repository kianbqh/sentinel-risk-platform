"""Dependency-free inference for the exported logistic-regression model (model.json).

The model is StandardScaler + LogisticRegression exported to plain JSON, so the Lambda
image needs no numpy/scikit-learn: inference is one dot product (~microseconds).
"""
from __future__ import annotations

import hashlib
import json
import math


class LogisticModel:
    def __init__(self, spec: dict):
        self.features: list[str] = spec["features"]
        self.mean: list[float] = spec["scaler_mean"]
        self.scale: list[float] = spec["scaler_scale"]
        self.coef: list[float] = spec["coef"]
        self.intercept: float = spec["intercept"]
        self.threshold: float = spec["threshold"]
        self.version: str = spec.get("version") or hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]
        n = len(self.features)
        if not (len(self.mean) == len(self.scale) == len(self.coef) == n):
            raise ValueError("model.json: inconsistent vector lengths")
        # Fold the scaler into the weights: w_i / s_i and b - sum(w_i * m_i / s_i)
        self._w = [c / s for c, s in zip(self.coef, self.scale)]
        self._b = self.intercept - sum(w * m for w, m in zip(self._w, self.mean))

    @classmethod
    def from_json(cls, text: str | bytes) -> "LogisticModel":
        return cls(json.loads(text))

    def predict_proba(self, x: list[float]) -> float:
        z = self._b + sum(w * v for w, v in zip(self._w, x))
        if z >= 0:
            return 1.0 / (1.0 + math.exp(-z))
        e = math.exp(z)
        return e / (1.0 + e)
