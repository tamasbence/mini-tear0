"""Ingest API: receives lumi-block files from the DAQ uploader.

POST /blocks stores the file at its deterministic path on T0_DISK, registers it in Rucio
and queues it for the DQ workers. Idempotent on (run, lb). Rucio outages never block
ingestion: the block is queued with rucio_status='pending' and registered later.

    uvicorn services.ingest_api.app:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
import zlib
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine

from services.common import db
from services.common.catalog import CatalogError, CatalogSettings, RucioCatalog, register_block
from services.common.detector import Detector
from services.common.formats.raw import BlockHeader, RawFormatError, validate_file
from services.common.naming import deterministic_path, file_name
from services.common.settings import Settings, configure_logging

log = logging.getLogger("ingest")
CHUNK = 1 << 20


class IngestError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class IngestResult:
    run: int
    lb: int
    created: bool
    rucio_status: str
    path: str


class IngestService:
    def __init__(self, engine: Engine, catalog: RucioCatalog, catalog_settings: CatalogSettings,
                 t0_disk: Path, detector: Detector) -> None:
        self.engine = engine
        self.catalog = catalog
        self.catalog_settings = catalog_settings
        self.t0_disk = Path(t0_disk)
        self.detector = detector
        self.incoming = self.t0_disk / ".incoming"
        self.incoming.mkdir(parents=True, exist_ok=True)

    def ingest(self, stream) -> IngestResult:
        """Store, validate, queue and register one block read from a binary stream."""
        tmp = self.incoming / f"{uuid.uuid4().hex}.part"
        try:
            size, adler32 = _copy_with_checksum(stream, tmp)
            header = self._validate(tmp)
            return self._store(tmp, header, size, adler32)
        finally:
            tmp.unlink(missing_ok=True)

    def _validate(self, path: Path) -> BlockHeader:
        try:
            header = validate_file(path)
        except RawFormatError as exc:
            raise IngestError(422, str(exc)) from exc
        if header.detector_hash != self.detector.hash:
            raise IngestError(422, f"detector config hash {header.detector_hash:#x} does not match "
                                   f"the pipeline's {self.detector.hash:#x}")
        return header

    def _store(self, tmp: Path, header: BlockHeader, size: int, adler32: str) -> IngestResult:
        relative = deterministic_path(self.catalog_settings.scope, file_name(header.run, header.lb))
        final = self.t0_disk / relative
        with self.engine.connect() as conn:
            existing = db.get_block(conn, header.run, header.lb)
        if existing is None:
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, final)
            with self.engine.begin() as conn:
                existing, created = db.record_block(conn, header.run, header.lb, header.lbs_in_run,
                                                    str(final), size, adler32)
        else:
            created = False
        if existing["adler32"] != adler32:
            raise IngestError(409, f"run {header.run} lb {header.lb} already ingested with a different checksum")
        if existing["rucio_status"] != db.RUCIO_REGISTERED:
            self.register(header.run, header.lb, size, adler32)
        with self.engine.connect() as conn:
            row = db.get_block(conn, header.run, header.lb)
        return IngestResult(header.run, header.lb, created, row["rucio_status"], row["path"])

    def register(self, run: int, lb: int, size: int, adler32: str) -> bool:
        try:
            register_block(self.catalog, self.catalog_settings, run, lb, size, adler32)
        except CatalogError as exc:
            log.warning("run %d lb %d: Rucio registration deferred: %s", run, lb, exc)
            return False
        with self.engine.begin() as conn:
            db.set_rucio_status(conn, run, lb, db.RUCIO_REGISTERED)
        return True

    def retry_pending_registrations(self, limit: int = 100) -> int:
        """Registers blocks that were ingested while Rucio was unavailable; returns how many succeeded."""
        with self.engine.connect() as conn:
            pending = db.blocks_pending_rucio(conn, limit)
        done = 0
        for block in pending:
            if not self.register(block["run"], block["lb"], block["size_bytes"], block["adler32"]):
                break  # Rucio still down: try again next round
            done += 1
        return done


def _copy_with_checksum(stream, dest: Path) -> tuple[int, str]:
    adler, size = 1, 0
    with open(dest, "wb") as out:
        while chunk := stream.read(CHUNK):
            adler = zlib.adler32(chunk, adler)
            size += len(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    return size, f"{adler & 0xFFFFFFFF:08x}"


def create_app(service: IngestService | None = None, retry_seconds: float | None = 10.0) -> FastAPI:
    """`service=None` builds everything from the environment (production entry point)."""
    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal service
        if service is None:
            settings = Settings()
            engine = db.make_engine(settings.database_url)
            db.create_schema(engine)
            service = IngestService(engine, settings.make_catalog(), settings.catalog_settings,
                                    settings.t0_disk, Detector.load(settings.detector_config))
        app.state.service = service
        if retry_seconds:
            threading.Thread(target=_retry_loop, args=(service, stop, retry_seconds), daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="Tier-0 ingest API", lifespan=lifespan)

    @app.post("/blocks")
    def post_block(file: UploadFile = File(...)):
        try:
            result = app.state.service.ingest(file.file)
        except IngestError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc
        return JSONResponse(status_code=201 if result.created else 200, content={
            "run": result.run, "lb": result.lb, "status": "created" if result.created else "duplicate",
            "rucio_status": result.rucio_status})

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/metrics")
    def metrics():
        with app.state.service.engine.connect() as conn:
            return db.pipeline_metrics(conn)

    return app


def _retry_loop(service: IngestService, stop: threading.Event, every: float) -> None:
    while not stop.wait(every):
        try:
            service.retry_pending_registrations()
        except Exception:  # noqa: BLE001 - keep retrying across DB hiccups
            log.exception("Rucio retry round failed")


configure_logging()
app = create_app()
