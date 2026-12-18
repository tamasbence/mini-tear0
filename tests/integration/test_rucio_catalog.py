"""RucioClientCatalog against the minimal Rucio (`make rucio`). Skipped unless RUCIO_URL is set,
e.g. RUCIO_URL=http://localhost:8090 RUCIO_PASSWORD=tier0-dev pytest -m rucio.

Uses a fresh run number per test session so it can run repeatedly against the same server.
"""

from __future__ import annotations

import os
import time
import zlib

import pytest

from services.common.catalog import CatalogError, CatalogSettings, RucioClientCatalog, close_run_dataset, register_block
from services.common.naming import deterministic_path, file_name
from services.common.settings import ensure_rucio_config

pytestmark = [pytest.mark.rucio, pytest.mark.skipif(not os.environ.get("RUCIO_URL"), reason="needs RUCIO_URL")]
T0_DISK_HOST = os.environ.get("T0_DISK_HOST", "data/t0disk")


@pytest.fixture(scope="module")
def catalog():
    ensure_rucio_config()
    return RucioClientCatalog()


@pytest.fixture(scope="module")
def run():
    return 700000 + int(time.time()) % 99999


SETTINGS = CatalogSettings(rule_lifetime_seconds=3600)


def place_file(run: int, lb: int) -> tuple[int, str]:
    """Writes a file where Rucio's deterministic path expects it; returns (size, adler32)."""
    data = f"run {run} lb {lb}".encode() * 100
    path = os.path.join(T0_DISK_HOST, deterministic_path(SETTINGS.scope, file_name(run, lb)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return len(data), f"{zlib.adler32(data):08x}"


def test_register_creates_replica_dataset_rule_and_attachment(catalog, run):
    size, adler = place_file(run, 1)
    register_block(catalog, SETTINGS, run, 1, size, adler)
    info = catalog.dataset_info(SETTINGS.scope, f"run{run:06d}.raw")
    assert info.is_open and info.files == [file_name(run, 1)]
    assert len(info.rules) == 1 and info.rules[0].rse_expression == "T0_DISK"
    assert info.rules[0].expires_at is not None
    replica = next(catalog.client.list_replicas([{"scope": SETTINGS.scope, "name": file_name(run, 1)}]))
    assert replica["adler32"] == adler and replica["bytes"] == size


def test_re_registration_is_idempotent(catalog, run):
    size, adler = place_file(run, 1)
    register_block(catalog, SETTINGS, run, 1, size, adler)
    size2, adler2 = place_file(run, 2)
    register_block(catalog, SETTINGS, run, 2, size2, adler2)
    register_block(catalog, SETTINGS, run, 2, size2, adler2)
    info = catalog.dataset_info(SETTINGS.scope, f"run{run:06d}.raw")
    assert sorted(info.files) == [file_name(run, 1), file_name(run, 2)] and len(info.rules) == 1


def test_close_sets_metadata_and_closes(catalog, run):
    close_run_dataset(catalog, SETTINGS, run, "good", "auto")
    close_run_dataset(catalog, SETTINGS, run, "good", "auto")  # idempotent
    info = catalog.dataset_info(SETTINGS.scope, f"run{run:06d}.raw")
    assert not info.is_open
    assert info.metadata.get("dq_status") == "good" and info.metadata.get("signoff_mode") == "auto"


def test_attaching_to_a_closed_dataset_fails_loudly(catalog, run):
    size, adler = place_file(run, 3)
    with pytest.raises(CatalogError):
        register_block(catalog, SETTINGS, run, 3, size, adler)
