"""Service wiring for integration tests: Postgres + FakeCatalog + temporary T0_DISK."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.common.catalog import CatalogSettings, FakeCatalog
from services.ingest_api.app import IngestService, create_app

SETTINGS = CatalogSettings(scope="data26_demo", rse="T0_DISK", rule_lifetime_seconds=7200)


@pytest.fixture
def catalog():
    return FakeCatalog()


@pytest.fixture
def t0_disk(tmp_path):
    path = tmp_path / "t0disk"
    path.mkdir()
    return path


@pytest.fixture
def ingest_service(engine, catalog, t0_disk, detector):
    return IngestService(engine, catalog, SETTINGS, t0_disk, detector)


@pytest.fixture
def ingest_client(ingest_service):
    with TestClient(create_app(ingest_service, retry_seconds=None)) as client:
        yield client
