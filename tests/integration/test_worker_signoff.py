"""DQ worker and sign-off controller against Postgres, with blocks pushed through the ingest API."""

import threading

import numpy as np
import pytest

from services.common import db
from services.common.catalog import CatalogError
from services.common.features import feature_names, features_from_vector
from services.common.models import ModelStore, TrainedModel
from services.common.signoff import InvalidTransition
from services.dq_worker.worker import Worker
from services.signoff.controller import SignoffController

from ..helpers import block_bytes, lepton, lepton_event
from .conftest import SETTINGS

pytestmark = pytest.mark.postgres


class FixedScoreModel:
    """Scores blocks by their lumi-block-independent electron count: deterministic flags in tests."""

    def score(self, x):
        from services.common.features import feature_groups
        return x[:, feature_groups()["electrons_per_event"]][:, 0]


def publish(model_dir, threshold=0.5):
    """Flag blocks with more than `threshold` electrons per event."""
    reference = features_from_vector(np.full(len(feature_names()), 0.5))
    model = TrainedModel("test", FixedScoreModel(), threshold, feature_names(), reference)
    return ModelStore(model_dir).save(model, {})


def ingest(service, detector, run, lb, lbs_in_run, electrons=False):
    flavour = 11 if electrons else 13
    events = [lepton_event(detector, [lepton(flavour, 40, 0.1, 0.2, 1), lepton(flavour, 41, -0.3, -2.9, -1)], i)
              for i in range(3)]
    import io
    return service.ingest(io.BytesIO(block_bytes(detector, events, run=run, lb=lb, lbs_in_run=lbs_in_run)))


@pytest.fixture
def worker(engine, tmp_path, detector):
    return Worker(engine, ModelStore(tmp_path / "models"), detector, "test-worker")


@pytest.fixture
def controller(engine, catalog):
    return SignoffController(engine, catalog, SETTINGS)


def status(engine, run):
    with engine.connect() as conn:
        return db.get_run(conn, run)


# ---------------------------------------------------------------- worker

def test_worker_waits_for_a_model(worker, ingest_service, detector, tmp_path, engine):
    ingest(ingest_service, detector, 1, 1, 1)
    assert worker.process_one() is False
    with engine.connect() as conn:
        assert db.get_block(conn, 1, 1)["status"] == "new"
    publish(tmp_path / "models")
    assert worker.process_one() is True


def test_worker_reconstructs_scores_and_stores_features(worker, ingest_service, detector, tmp_path, engine):
    publish(tmp_path / "models")
    ingest(ingest_service, detector, 1, 1, 2)
    ingest(ingest_service, detector, 1, 2, 2, electrons=True)
    assert worker.process_one() and worker.process_one() and not worker.process_one()
    with engine.connect() as conn:
        good, bad = db.get_block(conn, 1, 1), db.get_block(conn, 1, 2)
    assert good["status"] == "processed" and good["flagged"] is False and good["score"] == 0.0
    assert bad["flagged"] is True and bad["score"] == pytest.approx(2.0)
    assert good["features_json"]["muons_per_event"] == pytest.approx(2.0)
    assert good["model_version"] == 1 and good["reco_seconds"] >= 0


def test_worker_picks_up_new_model_versions(worker, ingest_service, detector, tmp_path, engine):
    publish(tmp_path / "models", threshold=0.5)
    ingest(ingest_service, detector, 1, 1, 2, electrons=True)
    worker.process_one()
    publish(tmp_path / "models", threshold=5.0)
    ingest(ingest_service, detector, 1, 2, 2, electrons=True)
    worker.process_one()
    with engine.connect() as conn:
        first, second = db.get_block(conn, 1, 1), db.get_block(conn, 1, 2)
    assert (first["model_version"], first["flagged"]) == (1, True)
    assert (second["model_version"], second["flagged"]) == (2, False)


def test_unreadable_block_is_marked_failed(worker, ingest_service, detector, tmp_path, engine):
    publish(tmp_path / "models")
    result = ingest(ingest_service, detector, 1, 1, 1)
    with open(result.path, "wb") as f:
        f.write(b"corrupted after ingest")
    assert worker.process_one() is True
    with engine.connect() as conn:
        block = db.get_block(conn, 1, 1)
    assert block["status"] == "failed" and "RawFormatError" in block["error"]


def test_worker_loop_stops(worker, tmp_path):
    publish(tmp_path / "models")
    stop = threading.Event()
    t = threading.Thread(target=worker.run, args=(stop, 0.05))
    t.start()
    stop.set()
    t.join(timeout=5)
    assert not t.is_alive()


# ---------------------------------------------------------------- sign-off

def test_clean_run_is_auto_signed_off_and_dataset_closed(worker, controller, ingest_service, detector,
                                                         tmp_path, engine, catalog):
    publish(tmp_path / "models")
    ingest(ingest_service, detector, 5, 1, 2)
    controller.step()
    assert status(engine, 5)["status"] == "open"
    ingest(ingest_service, detector, 5, 2, 2)
    controller.step()
    assert status(engine, 5)["status"] == "processing"
    worker.process_one(), worker.process_one()
    controller.step()
    run = status(engine, 5)
    assert run["status"] == "auto_signed_off" and run["signoff_mode"] == "auto" and run["dataset_closed"]
    ds = catalog.dataset_info("data26_demo", "run000005.raw")
    assert not ds.is_open and ds.metadata == {"dq_status": "good", "signoff_mode": "auto"}


def test_flagged_run_waits_for_manual_decision(worker, controller, ingest_service, detector, tmp_path, engine,
                                               catalog):
    publish(tmp_path / "models")
    ingest(ingest_service, detector, 6, 1, 2)
    ingest(ingest_service, detector, 6, 2, 2, electrons=True)
    worker.process_one(), worker.process_one()
    controller.step()
    controller.step()
    run = status(engine, 6)
    assert run["status"] == "pending_manual" and not run["dataset_closed"]
    assert catalog.dataset_info("data26_demo", "run000006.raw").is_open

    assert controller.decide(6, "reject", "alice", "calorimeter scale off") == "rejected"
    run = status(engine, 6)
    assert run["status"] == "rejected" and run["signoff_mode"] == "manual" and run["dataset_closed"]
    ds = catalog.dataset_info("data26_demo", "run000006.raw")
    assert not ds.is_open and ds.metadata["dq_status"] == "bad"
    assert ("data26_demo", "run000006_lb0002.raw") in catalog.replicas  # labelled, never deleted
    with engine.connect() as conn:
        assert db.run_decisions(conn, 6)[0]["comment"] == "calorimeter scale off"
    with pytest.raises(InvalidTransition):
        controller.decide(6, "approve", "bob")


def test_decisions_are_validated(controller, ingest_service, detector):
    ingest(ingest_service, detector, 7, 1, 2)
    with pytest.raises(InvalidTransition):
        controller.decide(7, "approve", "alice")
    with pytest.raises(KeyError):
        controller.decide(999, "approve", "alice")


def test_dataset_is_closed_only_after_rucio_recovers(worker, controller, ingest_service, detector, tmp_path,
                                                     engine, catalog):
    publish(tmp_path / "models")
    catalog.available = False
    ingest(ingest_service, detector, 8, 1, 1)
    worker.process_one()
    controller.step()
    run = status(engine, 8)
    assert run["status"] == "auto_signed_off" and not run["dataset_closed"]  # file not registered yet

    catalog.available = True
    controller.step()
    assert not status(engine, 8)["dataset_closed"]  # registration retry has not happened yet
    ingest_service.retry_pending_registrations()
    controller.step()
    assert status(engine, 8)["dataset_closed"]


def test_close_failure_is_retried(controller, worker, ingest_service, detector, tmp_path, engine, catalog,
                                  monkeypatch):
    publish(tmp_path / "models")
    ingest(ingest_service, detector, 9, 1, 1)
    worker.process_one()
    original = catalog.close_dataset

    def broken(*args):
        raise CatalogError("server error")

    monkeypatch.setattr(catalog, "close_dataset", broken)
    controller.step()
    assert not status(engine, 9)["dataset_closed"]
    monkeypatch.setattr(catalog, "close_dataset", original)
    controller.step()
    assert status(engine, 9)["dataset_closed"]
