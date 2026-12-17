# Mini Tier-0: see README.md. Every target is reproducible from a fresh clone.
SHELL := /bin/bash
.DEFAULT_GOAL := help

BUILD       := build/daq_emulator
EMULATOR    := $(BUILD)/daq-emulator

.PHONY: help emulator test test-cpp clean

help:  ## Show the targets
	@grep -hE '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

emulator:  ## Build the C++ emulator and run its unit tests
	cmake -S daq_emulator -B $(BUILD) -DCMAKE_BUILD_TYPE=Release
	cmake --build $(BUILD)
	$(BUILD)/daq_tests --gtest_brief=1

test: test-cpp  ## All unit tests

test-cpp: emulator

clean:  ## Remove build output and generated data
	rm -rf build
