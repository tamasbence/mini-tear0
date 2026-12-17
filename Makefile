# Mini Tier-0: see README.md. Every target is reproducible from a fresh clone.
SHELL := /bin/bash
.DEFAULT_GOAL := help

PYTHON      ?= python3.12
VENV        := .venv
PY          := $(VENV)/bin/python
BUILD       := build/daq_emulator
EMULATOR    := $(BUILD)/daq-emulator

POOL         ?= data/pool/events.bin
MAX_MB       ?= 300

.PHONY: help venv data data-synthetic emulator test test-cpp lint test-python clean

help:  ## Show the targets
	@grep -hE '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

venv: $(VENV)/.installed  ## Python 3.12 virtualenv with all extras (+ cmake)
$(VENV)/.installed: pyproject.toml
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -e ".[data,test]" cmake ninja
	touch $@

data: venv  ## Fetch + convert ATLAS Open Data into data/pool/ (offline, once)
	$(PY) -m data_fetch.fetch --max-mb $(MAX_MB) --out data/pool

data-synthetic: venv  ## Synthetic Z events instead of a download (CI, offline)
	$(PY) -m data_fetch.fetch --synthetic 200000 --out data/pool

emulator: venv  ## Build the C++ emulator and run its unit tests
	PATH=$(CURDIR)/$(VENV)/bin:$$PATH cmake -S daq_emulator -B $(BUILD) -G Ninja -DCMAKE_BUILD_TYPE=Release
	PATH=$(CURDIR)/$(VENV)/bin:$$PATH cmake --build $(BUILD)
	$(BUILD)/daq_tests --gtest_brief=1

$(EMULATOR):
	$(MAKE) emulator

test: test-cpp lint test-python  ## All unit tests (C++, Python, lint)

lint: venv  ## Python lint (ruff)
	$(VENV)/bin/ruff check services data_fetch tests scripts

test-cpp: emulator

test-python: venv $(EMULATOR)
	$(PY) -m pytest tests/unit tests/integration -q

clean:  ## Remove build output and generated data
	rm -rf build
