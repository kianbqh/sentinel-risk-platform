import json

import boto3


def _event(method, path, body=None):
    return {"version": "2.0", "rawPath": path, "requestContext": {"http": {"method": method}},
            "body": json.dumps(body) if body is not None else None, "isBase64Encoded": False}


def _txn(i=0, amount=12.5):
    return {"txn_id": f"t-{i}", "amount": amount, "time": 1000.0 + i,
            "features": {f"V{j}": 0.1 * j for j in range(1, 29)}}


def test_health(aws_env):
    import handler

    r = handler.lambda_handler(_event("GET", "/health"))
    assert r["statusCode"] == 200
    b = json.loads(r["body"])
    assert b["status"] == "ok" and b["features"] == 34


def test_score_writes_prediction_and_emits_emf(aws_env, capsys):
    import handler

    r = handler.lambda_handler(_event("POST", "/score", _txn(1)))
    assert r["statusCode"] == 200, r
    b = json.loads(r["body"])
    assert 0.0 <= b["fraud_score"] <= 1.0 and b["cold_start"] is True
    assert set(b["timing"]) >= {"feature_ms", "inference_ms", "handler_ms"}
    r2 = json.loads(handler.lambda_handler(_event("POST", "/score", _txn(2)))["body"])
    assert r2["cold_start"] is False
    item = boto3.resource("dynamodb").Table(aws_env["PREDICTION_TABLE"]).get_item(Key={"txn_id": "t-1"})["Item"]
    assert float(item["score"]) == b["fraud_score"]
    emf = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith('{"_aws"')]
    assert len(emf) == 2
    names = {m["Name"] for m in emf[0]["_aws"]["CloudWatchMetrics"][0]["Metrics"]}
    assert {"HandlerLatency", "FeatureStoreLatency", "InferenceLatency", "Flagged", "ColdStart"} <= names
    got = json.loads(handler.lambda_handler(_event("GET", "/predictions/t-1"))["body"])
    assert got["txn_id"] == "t-1"


def test_validation_errors(aws_env):
    import handler

    bad = _txn()
    del bad["features"]["V7"]
    assert handler.lambda_handler(_event("POST", "/score", bad))["statusCode"] == 400
    assert handler.lambda_handler(_event("POST", "/score", {**_txn(), "amount": -1}))["statusCode"] == 400
    ev = _event("POST", "/score")
    ev["body"] = "{not json"
    assert handler.lambda_handler(ev)["statusCode"] == 400
    assert handler.lambda_handler(_event("GET", "/nope"))["statusCode"] == 404
    assert handler.lambda_handler(_event("GET", "/predictions/missing"))["statusCode"] == 404


def test_velocity_features_accumulate(aws_env):
    import handler

    for i in range(5):
        handler.lambda_handler(_event("POST", "/score", {**_txn(i), "entity_id": "card-42"}))
    agg = handler._state["features"].record_and_aggregate("card-42", 1010.0, 1.0, 0)
    assert agg.count == 6
