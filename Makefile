# Mini Tier-0: see README.md. Every target is reproducible from a fresh clone.
SHELL := /bin/bash
.DEFAULT_GOAL := help

PYTHON      ?= python3.12
VENV        := .venv
PY          := $(VENV)/bin/python
BUILD       := build/daq_emulator
EMULATOR    := $(BUILD)/daq-emulator
IMAGE       := mini-tier0:dev

# Host directory backing the T0_DISK RSE (mounted into kind and the Rucio daemons).
T0_DISK_HOST ?= $(CURDIR)/data/t0disk
TRAINING     := $(T0_DISK_HOST)/training
POOL         ?= data/pool/events.bin
MAX_MB       ?= 300

# Demo knobs (rate x ~20 kB/event x rule lifetime bounds the disk use: 50 Hz, 30 min ~ 1.8 GB).
RATE          ?= 50
FAULT_PROB    ?= 0.15
SEED          ?= 1
RULE_LIFETIME ?= 1800
REF_RUNS      ?= 10
EVAL_RUNS     ?= 10
EVENTS_PER_LB ?= 2000
LBS_PER_RUN   ?= 20

# kind
CLUSTER  := tier0
KUBECTL  := kubectl --context kind-$(CLUSTER) -n tier0
MODE     ?= local          # local | kind: where `make train` runs the trainer
NETWORK  = $(if $(filter kind,$(strip $(MODE))),kind,tier0)

export T0_DISK_HOST

.PHONY: help venv data data-synthetic emulator network rucio cluster datasets train local local-emulator test \
        test-cpp lint test-python lint-manifests e2e e2e-local clean

help:  ## Show the targets
	@grep -hE '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

venv: $(VENV)/.installed  ## Python 3.12 virtualenv with all extras (+ cmake)
$(VENV)/.installed: pyproject.toml
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -e ".[data,plots,rucio,test]" cmake ninja
	touch $@

data: venv  ## Fetch + convert ATLAS Open Data into data/pool/ (offline, once)
	$(PY) -m data_fetch.fetch --max-mb $(MAX_MB) --out data/pool

data-synthetic: venv  ## Synthetic Z events instead of a download (CI, offline)
	$(PY) -m data_fetch.fetch --synthetic 200000 --out data/pool

emulator: venv  ## Build the C++ emulator and run its unit tests
	PATH=$(CURDIR)/$(VENV)/bin:$$PATH cmake -S daq_emulator -B $(BUILD) -G Ninja -DCMAKE_BUILD_TYPE=Release
	PATH=$(CURDIR)/$(VENV)/bin:$$PATH cmake --build $(BUILD)
	$(BUILD)/daq_tests --gtest_brief=1

network:
	@docker network inspect $(NETWORK) >/dev/null 2>&1 || docker network create $(NETWORK) >/dev/null
	@mkdir -p $(T0_DISK_HOST) $(TRAINING)

rucio: network  ## Start minimal Rucio (docker compose) and run the idempotent bootstrap
	T0_NETWORK=$(NETWORK) docker compose -f rucio/docker-compose.yml up -d --wait rucio-server judge-evaluator judge-cleaner reaper
	T0_NETWORK=$(NETWORK) docker compose -f rucio/docker-compose.yml run --rm rucio-client bash /bootstrap.sh

cluster: MODE=kind
cluster:  ## Create the kind cluster, build + load the image, apply the manifests
	@mkdir -p $(T0_DISK_HOST) $(TRAINING)
	kind get clusters | grep -qx $(CLUSTER) || envsubst < deploy/kind-config.yaml | kind create cluster --config -
	docker build -t $(IMAGE) .
	kind load docker-image $(IMAGE) --name $(CLUSTER)
	kubectl kustomize --load-restrictor=LoadRestrictionsNone deploy/k8s | sed 's/RULE_LIFETIME_SECONDS: "7200"/RULE_LIFETIME_SECONDS: "$(RULE_LIFETIME)"/' | kubectl --context kind-$(CLUSTER) apply -f -
	$(KUBECTL) rollout status deploy --timeout=180s

datasets: venv $(EMULATOR) $(POOL)
	$(PY) -m services.trainer.dataset --emulator $(EMULATOR) --pool $(POOL) --out $(TRAINING)/reference.jsonl \
		--runs $(REF_RUNS) --first-run 900001 --seed 11 --events-per-lb $(EVENTS_PER_LB) --lbs-per-run $(LBS_PER_RUN)
	$(PY) -m services.trainer.dataset --emulator $(EMULATOR) --pool $(POOL) --out $(TRAINING)/evaluation.jsonl \
		--runs $(EVAL_RUNS) --first-run 800001 --seed 12 --fault-prob 0.5 --events-per-lb $(EVENTS_PER_LB) --lbs-per-run $(LBS_PER_RUN)

train: datasets  ## Reference emulator pass (no faults) + evaluation pass, then the trainer (MODE=local|kind)
ifeq ($(strip $(MODE)),kind)
	$(KUBECTL) delete job trainer --ignore-not-found
	kubectl --context kind-$(CLUSTER) apply -f deploy/k8s/trainer-job.yaml
	$(KUBECTL) wait --for=condition=complete job/trainer --timeout=600s
	$(KUBECTL) logs job/trainer | tail -20
else
	docker compose --profile train run --rm trainer
endif

local: MODE=local
local: network rucio  ## Local mode: compose (services + Rucio) + host-run emulator and uploader
	RULE_LIFETIME_SECONDS=$(RULE_LIFETIME) docker compose up -d --build --wait
	$(MAKE) train MODE=local
	$(MAKE) local-emulator
	@echo "Dashboard: http://localhost:8080"

local-emulator: $(EMULATOR)  ## (re)start the host emulator + uploader in the background
	mkdir -p data/outbox data/sent data/truth
	nohup $(EMULATOR) --pool $(POOL) --detector formats/detector.yaml --outdir data/outbox \
		--truth-dir data/truth --rate $(RATE) --seed $(SEED) --fault-prob $(FAULT_PROB) > data/emulator.log 2>&1 &
	INGEST_URL=http://localhost:8000 OUTBOX=data/outbox SENT=data/sent \
		nohup provisioning/modules/tier0daq/files/daq-uploader.sh > data/uploader.log 2>&1 &

$(EMULATOR):
	$(MAKE) emulator

test: test-cpp lint test-python lint-manifests  ## All unit tests (C++, Python, lint, manifest checks)

lint: venv  ## Python lint (ruff)
	$(VENV)/bin/ruff check services data_fetch tests

test-cpp: emulator

test-python: venv $(EMULATOR)
	$(PY) -m pytest tests/unit tests/integration -q

lint-manifests: venv
	$(PY) -m pytest tests/unit/test_deployment_config.py -q

e2e: venv $(EMULATOR)  ## End-to-end test (in-process services + real emulator + Postgres)
	$(PY) -m pytest tests/e2e -q -s

e2e-local: venv  ## End-to-end against the running local mode (make local first)
	E2E_INGEST_URL=http://localhost:8000 E2E_DASHBOARD_URL=http://localhost:8080 \
		$(PY) -m pytest tests/e2e/test_local_mode.py -q -s

clean:  ## Tear down cluster, Rucio, generated data
	-kind delete cluster --name $(CLUSTER)
	-docker compose --profile train down -v
	-T0_NETWORK=tier0 docker compose -f rucio/docker-compose.yml down -v
	-pkill -f "$(EMULATOR) --pool" ; pkill -f daq-uploader.sh
	rm -rf build data/t0disk data/outbox data/sent data/truth data/*.log
