"""AWS Lambda handler (API Gateway HTTP API, payload v2) for real-time fraud scoring.

Routes
  GET  /health                  -> model version + cold-start flag
  POST /score                   -> {txn_id, amount, time, features:{V1..V28}, entity_id?}
  GET  /predictions/{txn_id}    -> stored prediction
Metrics are emitted with CloudWatch Embedded Metric Format (EMF): structured log lines that
CloudWatch turns into custom metrics without any PutMetricData calls.
"""
from __future__ import annotations

import json
import os
import sys
import time
from decimal import Decimal

sys.path.insert(0, os.path.dirname(__file__))

import boto3  # noqa: E402

from feature_store import DynamoFeatureStore  # noqa: E402
from features import PCA_COLS, engineered, feature_vector  # noqa: E402
from model import LogisticModel  # noqa: E402

NAMESPACE = os.environ.get("METRICS_NAMESPACE", "SentinelServing")
PREDICTION_TTL = 30 * 86400

_state: dict = {"model": None, "cold": True}


def _clients():
    if "ddb" not in _state:
        _state["ddb"] = boto3.resource("dynamodb")
        _state["s3"] = boto3.client("s3")
        _state["features"] = DynamoFeatureStore(_state["ddb"].Table(os.environ["FEATURE_TABLE"]))
        _state["predictions"] = _state["ddb"].Table(os.environ["PREDICTION_TABLE"])
    return _state


def _model() -> LogisticModel:
    if _state["model"] is None:
        st = _clients()
        obj = st["s3"].get_object(Bucket=os.environ["MODEL_BUCKET"], Key=os.environ.get("MODEL_KEY", "models/model.json"))
        _state["model"] = LogisticModel.from_json(obj["Body"].read())
    return _state["model"]


def _resp(code: int, body: dict) -> dict:
    return {"statusCode": code, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def _emf(metrics: dict[str, float], units: dict[str, str], props: dict) -> None:
    print(json.dumps({
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": NAMESPACE,
                "Dimensions": [["Service"]],
                "Metrics": [{"Name": k, "Unit": units.get(k, "None")} for k in metrics],
            }],
        },
        "Service": "fraud-scoring",
        **metrics,
        **props,
    }))


def _validate(body: dict) -> str | None:
    if not isinstance(body, dict):
        return "body must be a JSON object"
    if not isinstance(body.get("txn_id"), str) or not body["txn_id"] or len(body["txn_id"]) > 128:
        return "txn_id must be a non-empty string (<=128 chars)"
    for k in ("amount", "time"):
        if not isinstance(body.get(k), (int, float)) or isinstance(body.get(k), bool):
            return f"{k} must be a number"
    if body["amount"] < 0:
        return "amount must be >= 0"
    feats = body.get("features")
    if not isinstance(feats, dict):
        return "features must be an object with V1..V28"
    missing = [c for c in PCA_COLS if not isinstance(feats.get(c), (int, float))]
    if missing:
        return f"missing/non-numeric features: {missing[:5]}{'...' if len(missing) > 5 else ''}"
    ent = body.get("entity_id", "global")
    if not isinstance(ent, str) or not ent or len(ent) > 128:
        return "entity_id must be a non-empty string"
    return None


def score(body: dict) -> tuple[int, dict]:
    t0 = time.perf_counter()
    err = _validate(body)
    if err:
        return 400, {"error": err}
    st = _clients()
    model = _model()
    t_model_loaded = time.perf_counter()
    amount, t = float(body["amount"]), float(body["time"])
    agg = st["features"].record_and_aggregate(body.get("entity_id", "global"), t, amount, int(time.time()))
    t_feat = time.perf_counter()
    x = feature_vector(body["features"], amount, engineered(amount, t, agg))
    p = model.predict_proba(x)
    flagged = p >= model.threshold
    t_inf = time.perf_counter()
    st["predictions"].put_item(Item={
        "txn_id": body["txn_id"],
        "score": Decimal(repr(p)),
        "flagged": flagged,
        "model_version": model.version,
        "scored_at": int(time.time()),
        "expires_at": int(time.time()) + PREDICTION_TTL,
    })
    t_end = time.perf_counter()
    timing = {
        "model_load_ms": round((t_model_loaded - t0) * 1000, 3),
        "feature_ms": round((t_feat - t_model_loaded) * 1000, 3),
        "inference_ms": round((t_inf - t_feat) * 1000, 4),
        "write_ms": round((t_end - t_inf) * 1000, 3),
        "handler_ms": round((t_end - t0) * 1000, 3),
    }
    _emf(
        {"HandlerLatency": timing["handler_ms"], "FeatureStoreLatency": timing["feature_ms"],
         "InferenceLatency": timing["inference_ms"], "Flagged": 1.0 if flagged else 0.0,
         "ColdStart": 1.0 if _state["cold"] else 0.0},
        {"HandlerLatency": "Milliseconds", "FeatureStoreLatency": "Milliseconds",
         "InferenceLatency": "Milliseconds", "Flagged": "Count", "ColdStart": "Count"},
        {"txn_id": body["txn_id"], "model_version": model.version},
    )
    out = {"txn_id": body["txn_id"], "fraud_score": p, "flagged": flagged, "threshold": model.threshold,
           "model_version": model.version, "cold_start": _state["cold"], "timing": timing}
    _state["cold"] = False
    return 200, out


def lambda_handler(event, context=None):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    try:
        if path == "/health" and method == "GET":
            m = _model()
            return _resp(200, {"status": "ok", "model_version": m.version, "features": len(m.features),
                               "threshold": m.threshold, "cold_start": _state["cold"]})
        if path == "/score" and method == "POST":
            raw = event.get("body") or "{}"
            if event.get("isBase64Encoded"):
                import base64
                raw = base64.b64decode(raw).decode()
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                return _resp(400, {"error": "invalid JSON"})
            code, out = score(body)
            return _resp(code, out)
        if path.startswith("/predictions/") and method == "GET":
            txn = path.split("/", 2)[2]
            item = _clients()["predictions"].get_item(Key={"txn_id": txn}).get("Item")
            if not item:
                return _resp(404, {"error": "not found"})
            return _resp(200, {k: (float(v) if isinstance(v, Decimal) else v) for k, v in item.items()})
        return _resp(404, {"error": f"no route {method} {path}"})
    except Exception as e:  # surfaced as 500 + Lambda error metric via log
        print(json.dumps({"level": "ERROR", "error": repr(e)}))
        return _resp(500, {"error": "internal error"})
