# Mini Tier-0: see README.md. Every target is reproducible from a fresh clone.
SHELL := /bin/bash
.DEFAULT_GOAL := help

PYTHON      ?= python3.12
VENV        := .venv
PY          := $(VENV)/bin/python
BUILD       := build/daq_emulator
EMULATOR    := $(BUILD)/daq-emulator

# Host directory backing the T0_DISK RSE (mounted into kind and the Rucio daemons).
T0_DISK_HOST ?= $(CURDIR)/data/t0disk
TRAINING     := $(T0_DISK_HOST)/training
POOL         ?= data/pool/events.bin
MAX_MB       ?= 300

REF_RUNS      ?= 10
EVAL_RUNS     ?= 10
EVENTS_PER_LB ?= 2000
LBS_PER_RUN   ?= 20

export T0_DISK_HOST

.PHONY: help venv data data-synthetic emulator datasets test test-cpp lint test-python clean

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

datasets: venv $(EMULATOR) $(POOL)
	$(PY) -m services.trainer.dataset --emulator $(EMULATOR) --pool $(POOL) --out $(TRAINING)/reference.jsonl \
		--runs $(REF_RUNS) --first-run 900001 --seed 11 --events-per-lb $(EVENTS_PER_LB) --lbs-per-run $(LBS_PER_RUN)
	$(PY) -m services.trainer.dataset --emulator $(EMULATOR) --pool $(POOL) --out $(TRAINING)/evaluation.jsonl \
		--runs $(EVAL_RUNS) --first-run 800001 --seed 12 --fault-prob 0.5 --events-per-lb $(EVENTS_PER_LB) --lbs-per-run $(LBS_PER_RUN)

$(EMULATOR):
	$(MAKE) emulator

test: test-cpp lint test-python  ## All unit tests (C++, Python, lint)

lint: venv  ## Python lint (ruff)
	$(VENV)/bin/ruff check services data_fetch tests

test-cpp: emulator

test-python: venv $(EMULATOR)
	$(PY) -m pytest tests/unit tests/integration -q

clean:  ## Tear down generated data
	rm -rf build data/t0disk
