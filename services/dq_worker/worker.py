"""DQ worker: claims lumi blocks, reconstructs leptons, computes features and scores them.

Run several replicas; Postgres `FOR UPDATE SKIP LOCKED` hands each block to exactly one.
Workers wait until a model exists and switch to newer model versions as they appear.

    python -m services.dq_worker.worker
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from datetime import timedelta

from sqlalchemy.engine import Engine

from services.common import db
from services.common.detector import Detector
from services.common.features import block_features
from services.common.formats.raw import read_block
from services.common.models import ModelStore, TrainedModel
from services.common.reco import reconstruct_block
from services.common.settings import Settings, configure_logging

log = logging.getLogger("dq_worker")
STALE_CLAIM = timedelta(minutes=10)


class Worker:
    def __init__(self, engine: Engine, store: ModelStore, detector: Detector, worker_id: str) -> None:
        self.engine = engine
        self.store = store
        self.detector = detector
        self.worker_id = worker_id
        self.model: TrainedModel | None = None

    def current_model(self) -> TrainedModel | None:
        """The newest published model (reloaded when a new version appears)."""
        latest = self.store.latest_version()
        if latest is not None and (self.model is None or self.model.version != latest):
            self.model = self.store.load(latest)
            log.info("%s: using model v%d (%s, threshold %.4g)", self.worker_id, latest,
                     self.model.kind, self.model.threshold)
        return self.model

    def process_one(self) -> bool:
        """Processes one block; returns False if there was nothing to do."""
        model = self.current_model()
        if model is None:
            return False
        block = db.claim_next_block(self.engine, self.worker_id)
        if block is None:
            return False
        run, lb = block["run"], block["lb"]
        try:
            reco = reconstruct_block(read_block(block["path"]), self.detector)
            features = block_features(reco)
            score = float(model.score([features])[0])
        except Exception as exc:  # noqa: BLE001 - a bad block must not kill the worker
            log.exception("run %d lb %d failed", run, lb)
            db.fail_block(self.engine, run, lb, f"{type(exc).__name__}: {exc}")
            return True
        flagged = model.is_flagged(score)
        db.complete_block(self.engine, run, lb, score=score, flagged=flagged, features=features,
                          model_version=model.version, reco_seconds=reco.reco_seconds)
        log.info("run %d lb %d: score %.4g%s (reco %.2fs)", run, lb, score, " FLAGGED" if flagged else "",
                 reco.reco_seconds)
        return True

    def run(self, stop: threading.Event, idle_seconds: float = 1.0) -> None:
        last_requeue = 0.0
        while not stop.is_set():
            if time.monotonic() - last_requeue > 60:
                if n := db.requeue_stale_claims(self.engine, STALE_CLAIM):
                    log.warning("requeued %d stale claims", n)
                last_requeue = time.monotonic()
            try:
                busy = self.process_one()
            except Exception:  # noqa: BLE001 - e.g. DB restart: back off and retry
                log.exception("worker step failed")
                busy = False
            if not busy:
                stop.wait(idle_seconds)


def main() -> None:
    configure_logging()
    settings = Settings()
    engine = db.make_engine(settings.database_url)
    db.create_schema(engine)
    worker_id = os.environ.get("WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}"
    worker = Worker(engine, ModelStore(settings.model_dir), Detector.load(settings.detector_config), worker_id)
    log.info("%s started; models from %s", worker_id, settings.model_dir)
    worker.run(threading.Event(), idle_seconds=settings.poll_seconds)


if __name__ == "__main__":
    main()
