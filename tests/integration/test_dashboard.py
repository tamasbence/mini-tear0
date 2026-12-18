import io
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from services.common.models import ModelStore
from services.dashboard.app import Dashboard, create_app
from services.dq_worker.worker import Worker
from services.signoff.controller import SignoffController

from ..helpers import block_bytes, lepton, lepton_event
from .conftest import SETTINGS
from .test_worker_signoff import publish

pytestmark = pytest.mark.postgres


@pytest.fixture
def populated(engine, catalog, ingest_service, detector, tmp_path):
    """Run 1: auto-signed-off. Run 2: pending manual (lb 2 has electrons -> flagged)."""
    publish(tmp_path / "models")
    for run, electron_lbs in ((1, ()), (2, (2,))):
        for lb in (1, 2):
            flavour = 11 if lb in electron_lbs else 13
            events = [lepton_event(detector, [lepton(flavour, 45, 0.2, 0.4, 1), lepton(flavour, 45, -0.2, -2.7, -1)], i)
                      for i in range(4)]
            ingest_service.ingest(io.BytesIO(block_bytes(detector, events, run=run, lb=lb, lbs_in_run=2)))
    worker = Worker(engine, ModelStore(tmp_path / "models"), detector, "w")
    while worker.process_one():
        pass
    controller = SignoffController(engine, catalog, SETTINGS)
    controller.step()
    controller.step()
    return engine


@pytest.fixture
def client(populated, catalog, tmp_path):
    dashboard = Dashboard(populated, catalog, SETTINGS, ModelStore(tmp_path / "models"), timedelta(minutes=60))
    with TestClient(create_app(dashboard)) as c:
        yield c


def test_run_list(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "auto signed off" in page.text and "pending manual" in page.text
    runs = client.get("/api/runs").json()
    assert [(r["run"], r["status"]) for r in runs] == [(2, "pending_manual"), (1, "auto_signed_off")]
    assert runs[0]["flagged"] == 1 and runs[1]["dataset_closed"] is True


def test_run_detail_shows_blocks_and_rucio_state(client):
    page = client.get("/runs/2")
    assert page.status_code == 200
    assert "Approve" in page.text and "Reject" in page.text
    assert "data26_demo:run000002.raw" in page.text and "<b>open</b>" in page.text
    data = client.get("/api/runs/2").json()
    assert [b["flagged"] for b in data["blocks"]] == [False, True]
    assert data["dataset"]["n_files"] == 2 and data["dataset"]["rules"][0]["state"] == "OK"
    assert "features_json" not in data["blocks"][0]
    assert data["blocks"][0]["latency_s"] >= 0


def test_signed_off_run_has_no_decision_form_and_closed_dataset(client):
    page = client.get("/runs/1")
    assert "Approve" not in page.text and "<b>closed</b>" in page.text
    assert "dq_status=good" in page.text


def test_approve_writes_decision_and_closes_dataset(client, populated, catalog):
    resp = client.post("/runs/2/decision", data={"action": "approve", "user": "carol", "comment": "ok"},
                       follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/runs/2"
    data = client.get("/api/runs/2").json()
    assert data["run"]["status"] == "approved" and data["decisions"][0]["user"] == "carol"
    assert data["dataset"]["is_open"] is False
    assert catalog.dataset_info("data26_demo", "run000002.raw").metadata["signoff_mode"] == "manual"


def test_invalid_decisions(client):
    assert client.post("/runs/1/decision", data={"action": "approve", "user": "x"}).status_code == 409
    assert client.post("/runs/2/decision", data={"action": "approve", "user": "  "}).status_code == 422
    assert client.post("/runs/42/decision", data={"action": "approve", "user": "x"}).status_code == 404
    assert client.post("/runs/2/decision", data={"action": "nuke", "user": "x"}).status_code == 409


def test_block_page_has_histograms_vs_reference(client):
    page = client.get("/runs/2/blocks/2")
    assert page.status_code == 200
    assert page.text.count("<svg") >= 6
    assert "block / reference" in page.text and "zee_mass" in page.text
    assert client.get("/runs/2/blocks/9").status_code == 404


def test_ops_page_and_metrics(client):
    assert "Backlog" in client.get("/ops").text
    m = client.get("/api/metrics").json()
    assert m["blocks_total"] == 4 and m["backlog"] == 0 and len(m["recent_blocks"]) == 4


def test_unknown_run_is_404(client):
    assert client.get("/runs/77").status_code == 404
    assert client.get("/api/runs/77").status_code == 404


def test_rucio_outage_does_not_break_pages(client, catalog):
    catalog.available = False
    page = client.get("/runs/2")
    assert page.status_code == 200 and "Rucio unavailable" in page.text


def test_overdue_pending_runs_are_highlighted(populated, catalog, tmp_path):
    dashboard = Dashboard(populated, catalog, SETTINGS, ModelStore(tmp_path / "models"), timedelta(seconds=-1))
    with TestClient(create_app(dashboard)) as c:
        runs = {r["run"]: r for r in c.get("/api/runs").json()}
        assert runs[2]["overdue"] and not runs[1]["overdue"]
        assert "overdue" in c.get("/").text


def test_static_assets(client):
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/healthz").json() == {"status": "ok"}
