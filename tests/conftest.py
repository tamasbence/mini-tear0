"""Shared fixtures: detector, synthetic truth pool, emulator, Postgres."""

from __future__ import annotations

import os

# Tiny matrices: multi-threaded BLAS only adds contention (set before numpy is imported).
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

import shutil
import socket
import subprocess
import time
import uuid

import pytest

from data_fetch.synthetic import generate_events
from services.common import db
from services.common.detector import Detector
from services.common.formats.truth_pool import write_pool

from .helpers import EMULATOR


@pytest.fixture(scope="session")
def detector() -> Detector:
    return Detector.load()


@pytest.fixture(scope="session")
def pool_path(tmp_path_factory):
    """Synthetic Z -> ll truth pool shared by all tests."""
    path = tmp_path_factory.mktemp("pool") / "events.npy"
    write_pool(path, generate_events(20000, seed=7))
    return path


@pytest.fixture(scope="session")
def emulator():
    if not EMULATOR.exists():
        pytest.skip(f"C++ emulator not built ({EMULATOR}); run `make emulator`")
    return EMULATOR


# ------------------------------------------------------------------ Postgres

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_postgres(url: str, timeout: float = 60.0) -> None:
    engine = db.make_engine(url)
    deadline = time.monotonic() + timeout
    while True:
        try:
            with engine.connect():
                return
        except Exception:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)
        finally:
            engine.dispose()


@pytest.fixture(scope="session")
def postgres_url():
    """T0_TEST_DATABASE_URL (e.g. a CI service) or a throw-away postgres:16-alpine container."""
    url = os.environ.get("T0_TEST_DATABASE_URL")
    if url:
        yield url
        return
    if not shutil.which("docker"):
        pytest.skip("needs Docker or T0_TEST_DATABASE_URL for Postgres")
    name = f"t0-test-pg-{uuid.uuid4().hex[:8]}"
    port = _free_port()
    try:
        subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-p", f"127.0.0.1:{port}:5432",
                        "-e", "POSTGRES_USER=tier0", "-e", "POSTGRES_PASSWORD=tier0", "-e", "POSTGRES_DB=tier0",
                        "postgres:16-alpine"], check=True, capture_output=True)
    except subprocess.CalledProcessError as exc:
        pytest.skip(f"cannot start Postgres container: {exc.stderr.decode()[:200]}")
    url = f"postgresql+psycopg://tier0:tier0@127.0.0.1:{port}/tier0"
    try:
        _wait_for_postgres(url)
        yield url
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)


@pytest.fixture
def engine(postgres_url):
    """Engine on a freshly created schema."""
    eng = db.make_engine(postgres_url)
    db.metadata.drop_all(eng)
    db.create_schema(eng)
    yield eng
    eng.dispose()
