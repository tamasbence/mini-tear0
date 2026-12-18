"""End-to-end in one process: C++ emulator -> ingest API -> Postgres queue -> DQ worker ->
sign-off controller -> dashboard API, with Rucio replaced by the in-memory FakeCatalog.

The docker-compose variant (test_local_mode.py) runs the same scenario against the real
services and the minimal Rucio.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from services.common.catalog import CatalogSettings, FakeCatalog
from services.common.models import ModelStore
from services.dashboard.app import Dashboard
from services.dashboard.app import create_app as create_dashboard
from services.dq_worker.worker import Worker
from services.ingest_api.app import IngestService
from services.ingest_api.app import create_app as create_ingest
from services.signoff.controller import SignoffController
from services.trainer import dataset, train

from ..helpers import read_jsonl, run_emulator
from . import scenario

pytestmark = [pytest.mark.e2e, pytest.mark.emulator, pytest.mark.postgres]
SETTINGS = CatalogSettings(rule_lifetime_seconds=2 * 3600)


@pytest.fixture(scope="module")
def outcome(tmp_path_factory, emulator, pool_path, postgres_url, detector):
    from services.common import db

    tmp = tmp_path_factory.mktemp("e2e")
    engine = db.make_engine(postgres_url)
    db.metadata.drop_all(engine)
    db.create_schema(engine)
    catalog = FakeCatalog()

    # 1. reference pass (no faults) + trainer
    reference = dataset.generate(scenario.reference_spec(emulator, pool_path), tmp / "reference.jsonl")
    models, _ = train.train_and_evaluate(reference, [], ("isolation_forest",), target_fpr=0.0,
                                         margin=scenario.THRESHOLD_MARGIN)
    store = ModelStore(tmp / "models")
    store.save(models["isolation_forest"], {})

    # 2. the services
    ingest_service = IngestService(engine, catalog, SETTINGS, tmp / "t0disk", detector)
    worker = Worker(engine, store, detector, "e2e-worker")
    controller = SignoffController(engine, catalog, SETTINGS)
    dashboard = Dashboard(engine, catalog, SETTINGS, store, timedelta(hours=1))

    # 3. the DAQ: emulator writes blocks, the "uploader" posts them
    with TestClient(create_ingest(ingest_service, retry_seconds=None)) as ingest:
        for spec in scenario.runs():
            outbox = tmp / "outbox"
            run_emulator(pool_path, outbox, truth_dir=tmp, **scenario.emulator_args(spec))
            for path in sorted(outbox.glob("*.raw")):
                with open(path, "rb") as f:
                    resp = ingest.post("/blocks", files={"file": (path.name, f, "application/octet-stream")})
                assert resp.status_code == 201, resp.text
                path.unlink()
                worker.process_one()
                controller.step()
    while worker.process_one():
        pass
    controller.step()
    controller.step()

    with TestClient(create_dashboard(dashboard)) as dash:
        runs = {spec.run: dash.get(f"/api/runs/{spec.run}").json() for spec in scenario.runs()}
        listing = dash.get("/api/runs").json()
    truth = {(t["run"], t["lb"]): t["fault"] for t in read_jsonl(tmp / "truth_faults.jsonl")}
    yield runs, truth, listing, catalog, engine, controller
    engine.dispose()


def test_scenario_outcome(outcome):
    runs, truth, *_ = outcome
    metrics = scenario.check_outcome(runs, truth)
    print(f"\ne2e: recall {metrics['recall']:.2f}, FPR {metrics['fpr']:.2f} "
          f"({metrics['n_faulty']} faulty / {metrics['n_good']} good blocks)")


def test_run_listing_matches(outcome):
    runs, _, listing, *_ = outcome
    assert {r["run"]: r["status"] for r in listing} == {run: v["run"]["status"] for run, v in runs.items()}


def test_rucio_rules_carry_the_buffer_lifetime(outcome):
    runs, *_ = outcome
    for view in runs.values():
        rules = view["dataset"]["rules"]
        assert len(rules) == 1 and rules[0]["rse_expression"] == "T0_DISK"
        assert rules[0]["expires_at"] == "+7200s"


def test_manual_approval_closes_the_remaining_datasets(outcome):
    runs, _, _, catalog, _, controller = outcome
    for spec in scenario.runs()[1:]:
        controller.decide(spec.run, "approve", "shifter", "checked by e2e")
        info = catalog.dataset_info("data26_demo", f"run{spec.run:06d}.raw")
        assert not info.is_open and info.metadata == {"dq_status": "good", "signoff_mode": "manual"}
