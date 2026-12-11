PY ?= python3
VENV ?= .venv
BIN = $(VENV)/bin

setup:            ## create venv + install deps (~3 min)
	$(PY) -m venv "$(VENV)"
	"$(BIN)/python" -m pip install -r requirements.txt
	"$(BIN)/python" -m pip check

export-model:     ## export sentinel's committed serving/model to model.json (seconds, no dataset needed)
	"$(BIN)/python" model/export_serving_model.py

train:            ## OPTIONAL retrain on bucketed features: download data (73 MB, first time) + train + export model.json (~1 min)
	"$(BIN)/python" model/train.py

test:             ## unit + parity + handler tests with moto, template lint (~1 min)
	test -x "$(BIN)/cfn-lint"
	PATH="$(BIN):$$PATH" "$(BIN)/python" -m pytest --capture=sys -q -W error::sklearn.exceptions.InconsistentVersionWarning tests

local:            ## local API on :8080 (moto, no AWS/Docker); Ctrl-C to stop
	"$(BIN)/python" local/run_local.py --port 8080

loadtest-local:   ## run in a 2nd terminal while `make local` is running
	"$(BIN)/python" loadtest/loadgen.py --url http://127.0.0.1:8080 --rps 50 --duration 30 --out results/loadtest_local.json

deploy:           ## AWS: build image, deploy stack, upload model, smoke test
	PATH="$(BIN):$$PATH" ./scripts/deploy.sh

loadtest-aws:     ## AWS: 10/25/50 rps step test (~4 min, ~5k requests)
	PATH="$(BIN):$$PATH" ./scripts/loadtest_aws.sh

teardown:         ## AWS: delete everything
	PATH="$(BIN):$$PATH" ./scripts/teardown.sh

.PHONY: setup export-model train test local loadtest-local deploy loadtest-aws teardown
