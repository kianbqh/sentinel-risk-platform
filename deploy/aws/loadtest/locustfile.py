"""Locust load test (closed-loop users).  Headless example:
  locust -f loadtest/locustfile.py --host http://127.0.0.1:8080 --headless -u 20 -r 5 -t 60s --csv results/locust
Reports p50/p95/p99 and requests/s in the console and results/locust_stats.csv.
"""
import itertools
import json
import random
import uuid
from pathlib import Path

from locust import HttpUser, between, task

ROWS_PATH = Path(__file__).resolve().parents[1] / "data" / "sample_requests.jsonl"
if ROWS_PATH.exists():
    ROWS = [json.loads(l) for l in ROWS_PATH.open()]
else:
    rng = random.Random(1)
    ROWS = [{"txn_id": f"syn-{i}", "amount": round(rng.lognormvariate(3, 1.2), 2), "time": float(i),
             "features": {f"V{j}": rng.gauss(0, 1) for j in range(1, 29)}} for i in range(1000)]
_cycle = itertools.cycle(ROWS)


class ScoringUser(HttpUser):
    wait_time = between(0.0, 0.05)

    @task(20)
    def score(self):
        body = dict(next(_cycle))
        body.pop("label", None)
        body["txn_id"] = f"{body['txn_id']}-{uuid.uuid4().hex[:8]}"
        self.client.post("/score", json=body, name="POST /score")

    @task(1)
    def health(self):
        self.client.get("/health", name="GET /health")
