"""Open-loop HTTP load generator for the scoring API (constant arrival rate, so latency is not
hidden by coordinated omission). Prints and saves a JSON report with client- and server-side
latency percentiles, throughput and errors.

  python loadtest/loadgen.py --url http://127.0.0.1:8080 --rps 50 --duration 60
  python loadtest/loadgen.py --url https://xxxx.execute-api.us-west-2.amazonaws.com --rps 20 --duration 120
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def load_requests(path: Path, n: int, seed: int):
    if path.exists():
        rows = [json.loads(l) for l in path.open()]
        for r in rows:
            r.pop("label", None)
        return rows
    rng = random.Random(seed)  # synthetic fallback if model/train.py has not been run
    return [{"txn_id": f"syn-{i}", "amount": round(rng.lognormvariate(3, 1.2), 2), "time": float(i),
             "features": {f"V{j}": rng.gauss(0, 1) for j in range(1, 29)}} for i in range(n)]


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    k = min(len(xs) - 1, max(0, int(round(p / 100 * len(xs) + 0.5)) - 1))
    return round(xs[k], 2)


async def run(args):
    reqs = load_requests(Path(args.requests), max(1000, int(args.rps * args.duration)), args.seed)
    run_id = f"{int(time.time())}"
    lat, server, cold, codes = [], [], 0, {}
    errors = 0
    arrival_lat = []
    sem = asyncio.Semaphore(args.max_inflight)
    limits = httpx.Limits(max_connections=args.max_inflight, max_keepalive_connections=args.max_inflight)
    async with httpx.AsyncClient(base_url=args.url, timeout=30, limits=limits) as client:
        r = await client.get("/health")
        print(f"[loadgen] health {r.status_code} {r.text[:200]}")
        r.raise_for_status()

        async def one(i):
            nonlocal errors, cold
            body = dict(reqs[i % len(reqs)])
            body["txn_id"] = f"{body['txn_id']}-{run_id}-{i}"
            async with sem:
                t0 = time.perf_counter()
                try:
                    resp = await client.post("/score", json=body)
                    finished = time.perf_counter()
                    dt = (finished - t0) * 1000
                    codes[resp.status_code] = codes.get(resp.status_code, 0) + 1
                    if resp.status_code == 200:
                        j = resp.json()
                        if j["txn_id"] != body["txn_id"]:
                            raise ValueError("transaction ID mismatch")
                        server.append(j["timing"]["handler_ms"])
                        lat.append(dt)
                        arrival_lat.append((finished - (start + i / args.rps)) * 1000)
                        cold += bool(j.get("cold_start"))
                    else:
                        errors += 1
                except httpx.HTTPError:
                    errors += 1
                    codes["exception"] = codes.get("exception", 0) + 1
                except (KeyError, TypeError, ValueError):
                    errors += 1

        total = int(args.rps * args.duration)
        tasks = []
        start = time.perf_counter()
        for i in range(total):  # constant arrival schedule
            delay = start + i / args.rps - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)
            tasks.append(asyncio.create_task(one(i)))
        await asyncio.gather(*tasks)
        wall = time.perf_counter() - start

    report = {
        "url": args.url, "target_rps": args.rps, "duration_s": args.duration, "requests": total,
        "ok": len(lat), "errors": errors, "status_codes": {str(k): v for k, v in codes.items()},
        "achieved_rps": round(len(lat) / wall, 1), "wall_s": round(wall, 1), "cold_starts_seen": cold,
        "client_latency_ms": {"p50": pct(lat, 50), "p90": pct(lat, 90), "p99": pct(lat, 99),
                              "max": round(max(lat), 2) if lat else None,
                              "mean": round(statistics.fmean(lat), 2) if lat else None},
        "server_handler_ms": {"p50": pct(server, 50), "p90": pct(server, 90), "p99": pct(server, 99)},
        "scheduled_arrival_to_response_ms": {f"p{p}": pct(arrival_lat, p) for p in (50, 90, 99)},
        "latency_population": "successful validated scoring responses",
    }
    print(json.dumps(report, indent=2))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(f"[loadgen] saved {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--rps", type=float, default=20)
    ap.add_argument("--duration", type=float, default=30)
    ap.add_argument("--max-inflight", type=int, default=64)
    ap.add_argument("--requests", default=str(ROOT / "data" / "sample_requests.jsonl"))
    ap.add_argument("--out", default=str(ROOT / "results" / "loadtest.json"))
    ap.add_argument("--seed", type=int, default=7)
    asyncio.run(run(ap.parse_args()))
