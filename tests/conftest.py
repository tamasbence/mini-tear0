"""Shared fixtures: detector, synthetic truth pool, emulator."""

from __future__ import annotations

import os

# Tiny matrices: multi-threaded BLAS only adds contention (set before numpy is imported).
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

import pytest

from data_fetch.synthetic import generate_events
from services.common.detector import Detector
from services.common.formats.truth_pool import write_pool

from .helpers import EMULATOR


@pytest.fixture(scope="session")
def detector() -> Detector:
    return Detector.load()


@pytest.fixture(scope="session")
def pool_path(tmp_path_factory):
    """Synthetic Z -> ll truth pool shared by all tests."""
    path = tmp_path_factory.mktemp("pool") / "events.bin"
    write_pool(path, generate_events(20000, seed=7))
    return path


@pytest.fixture(scope="session")
def emulator():
    if not EMULATOR.exists():
        pytest.skip(f"C++ emulator not built ({EMULATOR}); run `make emulator`")
    return EMULATOR

