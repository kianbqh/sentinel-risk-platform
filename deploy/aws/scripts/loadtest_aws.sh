#!/usr/bin/env bash
# Step load against the deployed API: warm-up, then 10 / 25 / 50 req/s for 60 s each (~5.1k requests).
set -euo pipefail
cd "$(dirname "$0")/.."
API=${API:-$(cat results/api_url.txt)}
python loadtest/loadgen.py --url "$API" --rps 5 --duration 10 --out results/aws_warmup.json >/dev/null
status=0
for RPS in 10 25 50; do
  echo "=== $RPS req/s ==="
  report="results/aws_${RPS}rps.json"
  python loadtest/loadgen.py --url "$API" --rps "$RPS" --duration 60 --out "$report"
  python - "$report" <<'PY' || status=1
import json
import sys
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text())
if report["errors"] or report["ok"] != report["requests"]:
    sys.exit(f"Scoring requests failed. See {sys.argv[1]}")
PY
done
echo "Reports: results/aws_*rps.json  |  also check the CloudWatch dashboard (p99 HandlerLatency, Lambda Duration, cold starts)"
exit "$status"
