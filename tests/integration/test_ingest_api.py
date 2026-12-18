import zlib

import pytest

from services.common import db
from services.common.formats.raw import RawEvent
from services.common.naming import deterministic_path

from ..helpers import block_bytes, lepton, lepton_event

pytestmark = pytest.mark.postgres


def block(detector, run=1, lb=1, lbs_in_run=3, **kwargs):
    events = [lepton_event(detector, [lepton(13, 40, 0.1, 0.2, 1), lepton(13, 41, -0.3, -2.9, -1)], 1),
              RawEvent.empty(2)]
    return block_bytes(detector, events, run=run, lb=lb, lbs_in_run=lbs_in_run, **kwargs)


def post(client, data, name="run000001_lb0001.raw"):
    return client.post("/blocks", files={"file": (name, data, "application/octet-stream")})


def test_ingest_stores_registers_and_queues(ingest_client, engine, catalog, t0_disk, detector):
    data = block(detector, run=12, lb=2, lbs_in_run=20)
    resp = post(ingest_client, data)
    assert resp.status_code == 201
    assert resp.json() == {"run": 12, "lb": 2, "status": "created", "rucio_status": "registered"}

    path = t0_disk / deterministic_path("data26_demo", "run000012_lb0002.raw")
    assert path.read_bytes() == data
    with engine.connect() as conn:
        row = db.get_block(conn, 12, 2)
        run = db.get_run(conn, 12)
    assert row["path"] == str(path) and row["size_bytes"] == len(data)
    assert row["adler32"] == f"{zlib.adler32(data):08x}" and row["status"] == "new"
    assert run["expected_lbs"] == 20
    assert catalog.replicas[("data26_demo", "run000012_lb0002.raw")]["adler32"] == row["adler32"]
    assert catalog.dataset_info("data26_demo", "run000012.raw").files == ["run000012_lb0002.raw"]
    assert not list((t0_disk / ".incoming").iterdir())


def test_ingest_is_idempotent_including_rucio(ingest_client, engine, catalog, detector):
    data = block(detector)
    assert post(ingest_client, data).status_code == 201
    again = post(ingest_client, data)
    assert again.status_code == 200 and again.json()["status"] == "duplicate"
    assert len(catalog.replicas) == 1
    assert catalog.dataset_info("data26_demo", "run000001.raw").files == ["run000001_lb0001.raw"]
    with engine.connect() as conn:
        assert db.run_block_counts(conn, 1)["received"] == 1


def test_same_block_with_different_content_is_a_conflict(ingest_client, detector, t0_disk):
    assert post(ingest_client, block(detector)).status_code == 201
    other = block_bytes(detector, [RawEvent.empty(99)], run=1, lb=1, lbs_in_run=3)
    resp = post(ingest_client, other)
    assert resp.status_code == 409
    stored = t0_disk / deterministic_path("data26_demo", "run000001_lb0001.raw")
    assert stored.read_bytes() == block(detector)  # the original is untouched


@pytest.mark.parametrize("make_bad, detail", [
    (lambda det: block(det)[:-5], "truncated"),
    (lambda det: b"garbage" * 20, "magic"),
    (lambda det: block(det, detector_hash=0x1234), "detector config hash"),
])
def test_invalid_blocks_are_rejected(ingest_client, engine, detector, t0_disk, make_bad, detail):
    resp = post(ingest_client, make_bad(detector))
    assert resp.status_code == 422 and detail in resp.json()["detail"]
    with engine.connect() as conn:
        assert db.get_block(conn, 1, 1) is None
    assert not list((t0_disk / ".incoming").iterdir())


def test_rucio_outage_does_not_block_ingest(ingest_client, ingest_service, engine, catalog, detector):
    catalog.available = False
    resp = post(ingest_client, block(detector))
    assert resp.status_code == 201 and resp.json()["rucio_status"] == "pending"
    with engine.connect() as conn:
        assert db.get_block(conn, 1, 1)["status"] == "new"  # processing is not held up

    assert ingest_service.retry_pending_registrations() == 0  # still down
    catalog.available = True
    assert ingest_service.retry_pending_registrations() == 1
    with engine.connect() as conn:
        assert db.get_block(conn, 1, 1)["rucio_status"] == "registered"
    assert catalog.dataset_info("data26_demo", "run000001.raw").files == ["run000001_lb0001.raw"]


def test_resending_a_pending_block_retries_rucio(ingest_client, catalog, detector):
    catalog.available = False
    post(ingest_client, block(detector))
    catalog.available = True
    resp = post(ingest_client, block(detector))
    assert resp.status_code == 200 and resp.json()["rucio_status"] == "registered"


def test_health_and_metrics(ingest_client, detector):
    assert ingest_client.get("/healthz").json() == {"status": "ok"}
    post(ingest_client, block(detector, lb=1))
    post(ingest_client, block(detector, lb=2))
    m = ingest_client.get("/metrics").json()
    assert m["backlog"] == 2 and m["blocks_total"] == 2
    assert m["ingest_blocks_per_s"] == pytest.approx(2 / 60)
    assert m["ingest_mb_per_s"] > 0
