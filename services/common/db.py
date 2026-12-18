"""Postgres state: runs, lumi blocks (also the work queue) and the manual-decision audit log."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    and_,
    case,
    create_engine,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

# Lumi-block processing status.
BLOCK_NEW, BLOCK_PROCESSING, BLOCK_PROCESSED, BLOCK_FAILED = "new", "processing", "processed", "failed"
# Rucio registration status of a block.
RUCIO_PENDING, RUCIO_REGISTERED = "pending", "registered"

metadata = MetaData()

runs = Table(
    "runs", metadata,
    Column("run", Integer, primary_key=True, autoincrement=False),
    Column("status", String(32), nullable=False),
    Column("expected_lbs", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("signed_off_at", DateTime(timezone=True)),
    Column("signoff_mode", String(16)),
    Column("dataset_closed", Boolean, nullable=False, default=False),
)

lumi_blocks = Table(
    "lumi_blocks", metadata,
    Column("run", Integer, primary_key=True, autoincrement=False),
    Column("lb", Integer, primary_key=True, autoincrement=False),
    Column("path", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("adler32", String(8), nullable=False),
    Column("status", String(16), nullable=False, index=True),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("claimed_at", DateTime(timezone=True)),
    Column("claimed_by", String(128)),
    Column("processed_at", DateTime(timezone=True)),
    Column("reco_seconds", Float),
    Column("score", Float),
    Column("flagged", Boolean),
    Column("features_json", JSON),
    Column("model_version", Integer),
    Column("rucio_status", String(16), nullable=False, index=True),
    Column("error", Text),
)

decisions = Table(
    "decisions", metadata,
    Column("id", Integer, primary_key=True),
    Column("run", Integer, nullable=False, index=True),
    Column("user", String(64), nullable=False),
    Column("action", String(16), nullable=False),
    Column("comment", Text, nullable=False, default=""),
    Column("at", DateTime(timezone=True), nullable=False),
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def make_engine(url: str | None = None) -> Engine:
    url = url or os.environ.get("DATABASE_URL", "postgresql+psycopg://tier0:tier0@localhost:5432/tier0")
    return create_engine(url, pool_pre_ping=True, future=True)


def create_schema(engine: Engine) -> None:
    metadata.create_all(engine)


# ---------------------------------------------------------------- ingest

def record_block(conn: Connection, run: int, lb: int, lbs_in_run: int, path: str, size: int,
                 adler32: str) -> tuple[dict, bool]:
    """Insert the run (if new) and the block; returns (block row, created)."""
    now = utcnow()
    try:
        with conn.begin_nested():  # savepoint: a duplicate only rolls back this insert
            conn.execute(insert(runs).values(run=run, status="open", expected_lbs=lbs_in_run,
                                             created_at=now, updated_at=now, dataset_closed=False))
    except IntegrityError:
        pass  # run already known (possibly inserted concurrently)
    created = True
    try:
        with conn.begin_nested():
            conn.execute(insert(lumi_blocks).values(
                run=run, lb=lb, path=path, size_bytes=size, adler32=adler32, status=BLOCK_NEW,
                received_at=now, rucio_status=RUCIO_PENDING))
    except IntegrityError:
        created = False
    return get_block(conn, run, lb), created


def get_block(conn: Connection, run: int, lb: int) -> dict | None:
    row = conn.execute(select(lumi_blocks).where(lumi_blocks.c.run == run, lumi_blocks.c.lb == lb)).first()
    return dict(row._mapping) if row else None


def set_rucio_status(conn: Connection, run: int, lb: int, status: str) -> None:
    conn.execute(update(lumi_blocks).where(lumi_blocks.c.run == run, lumi_blocks.c.lb == lb)
                 .values(rucio_status=status))


def blocks_pending_rucio(conn: Connection, limit: int = 100) -> list[dict]:
    rows = conn.execute(select(lumi_blocks).where(lumi_blocks.c.rucio_status == RUCIO_PENDING)
                        .order_by(lumi_blocks.c.run, lumi_blocks.c.lb).limit(limit))
    return [dict(r._mapping) for r in rows]


# ---------------------------------------------------------------- work queue

def claim_next_block(engine: Engine, worker_id: str) -> dict | None:
    """Atomically take the oldest new block. SKIP LOCKED: concurrent workers never get the same one."""
    with engine.begin() as conn:
        row = conn.execute(
            select(lumi_blocks.c.run, lumi_blocks.c.lb)
            .where(lumi_blocks.c.status == BLOCK_NEW)
            .order_by(lumi_blocks.c.received_at, lumi_blocks.c.run, lumi_blocks.c.lb)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if row is None:
            return None
        conn.execute(update(lumi_blocks).where(lumi_blocks.c.run == row.run, lumi_blocks.c.lb == row.lb)
                     .values(status=BLOCK_PROCESSING, claimed_at=utcnow(), claimed_by=worker_id))
        return get_block(conn, row.run, row.lb)


def complete_block(engine: Engine, run: int, lb: int, *, score: float | None, flagged: bool,
                   features: dict, model_version: int | None, reco_seconds: float) -> None:
    with engine.begin() as conn:
        conn.execute(update(lumi_blocks).where(lumi_blocks.c.run == run, lumi_blocks.c.lb == lb).values(
            status=BLOCK_PROCESSED, processed_at=utcnow(), score=score, flagged=flagged,
            features_json=features, model_version=model_version, reco_seconds=reco_seconds, error=None))


def fail_block(engine: Engine, run: int, lb: int, error: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(lumi_blocks).where(lumi_blocks.c.run == run, lumi_blocks.c.lb == lb)
                     .values(status=BLOCK_FAILED, processed_at=utcnow(), error=error[:2000]))


def requeue_stale_claims(engine: Engine, older_than: timedelta) -> int:
    """Blocks claimed by a worker that died mid-block go back to the queue."""
    with engine.begin() as conn:
        result = conn.execute(update(lumi_blocks).where(
            lumi_blocks.c.status == BLOCK_PROCESSING,
            lumi_blocks.c.claimed_at < utcnow() - older_than,
        ).values(status=BLOCK_NEW, claimed_at=None, claimed_by=None))
        return result.rowcount


# ---------------------------------------------------------------- runs

def get_run(conn: Connection, run: int, for_update: bool = False) -> dict | None:
    query = select(runs).where(runs.c.run == run)
    row = conn.execute(query.with_for_update() if for_update else query).first()
    return dict(row._mapping) if row else None


def runs_with_status(conn: Connection, statuses: tuple[str, ...]) -> list[dict]:
    rows = conn.execute(select(runs).where(runs.c.status.in_(statuses)).order_by(runs.c.run))
    return [dict(r._mapping) for r in rows]


def update_run(conn: Connection, run: int, **values) -> None:
    conn.execute(update(runs).where(runs.c.run == run).values(updated_at=utcnow(), **values))


def run_block_counts(conn: Connection, run: int) -> dict:
    """received / processed / failed / flagged / registered-in-Rucio block counts of one run."""
    return block_counts(conn, run_filter=lumi_blocks.c.run == run).get(run, _empty_counts())


def block_counts(conn: Connection, run_filter=None) -> dict[int, dict]:
    b = lumi_blocks.c
    query = select(
        b.run,
        func.count().label("received"),
        func.sum(case((b.status == BLOCK_PROCESSED, 1), else_=0)).label("processed"),
        func.sum(case((b.status == BLOCK_FAILED, 1), else_=0)).label("failed"),
        func.sum(case((and_(b.status == BLOCK_PROCESSED, b.flagged.is_(True)), 1), else_=0)).label("flagged"),
        func.sum(case((b.rucio_status == RUCIO_REGISTERED, 1), else_=0)).label("registered"),
    ).group_by(b.run)
    if run_filter is not None:
        query = query.where(run_filter)
    return {r.run: {k: int(getattr(r, k) or 0) for k in _empty_counts()} for r in conn.execute(query)}


def _empty_counts() -> dict:
    return {"received": 0, "processed": 0, "failed": 0, "flagged": 0, "registered": 0}


def add_decision(conn: Connection, run: int, user: str, action: str, comment: str) -> None:
    conn.execute(insert(decisions).values(run=run, user=user, action=action, comment=comment, at=utcnow()))


def run_decisions(conn: Connection, run: int) -> list[dict]:
    rows = conn.execute(select(decisions).where(decisions.c.run == run).order_by(decisions.c.at))
    return [dict(r._mapping) for r in rows]


# ---------------------------------------------------------------- monitoring

def pipeline_metrics(conn: Connection, window: timedelta = timedelta(minutes=1)) -> dict:
    """Backlog, ingest and processing rates over the last `window`, Rucio backlog."""
    b = lumi_blocks.c
    since = utcnow() - window
    row = conn.execute(select(
        func.sum(case((b.status == BLOCK_NEW, 1), else_=0)).label("queued"),
        func.sum(case((b.status == BLOCK_PROCESSING, 1), else_=0)).label("in_progress"),
        func.sum(case((b.received_at >= since, 1), else_=0)).label("received_recent"),
        func.sum(case((b.received_at >= since, b.size_bytes), else_=0)).label("bytes_recent"),
        func.sum(case((b.processed_at >= since, 1), else_=0)).label("processed_recent"),
        func.sum(case((b.rucio_status == RUCIO_PENDING, 1), else_=0)).label("rucio_pending"),
        func.count().label("total"),
    )).one()
    seconds = window.total_seconds()
    queued, in_progress = int(row.queued or 0), int(row.in_progress or 0)
    return {
        "backlog": queued + in_progress,
        "queued": queued,
        "in_progress": in_progress,
        "ingest_blocks_per_s": int(row.received_recent or 0) / seconds,
        "ingest_mb_per_s": int(row.bytes_recent or 0) / 1e6 / seconds,
        "processed_blocks_per_s": int(row.processed_recent or 0) / seconds,
        "rucio_pending": int(row.rucio_pending or 0),
        "blocks_total": int(row.total or 0),
    }


# ---------------------------------------------------------------- dashboard

def list_runs(conn: Connection) -> list[dict]:
    counts = block_counts(conn)
    rows = conn.execute(select(runs).order_by(runs.c.run.desc()))
    return [dict(r._mapping) | counts.get(r.run, _empty_counts()) for r in rows]


def run_blocks(conn: Connection, run: int) -> list[dict]:
    rows = conn.execute(select(lumi_blocks).where(lumi_blocks.c.run == run).order_by(lumi_blocks.c.lb))
    return [dict(r._mapping) for r in rows]


def recent_processed_blocks(conn: Connection, limit: int = 200) -> list[dict]:
    b = lumi_blocks.c
    rows = conn.execute(select(b.run, b.lb, b.received_at, b.processed_at, b.reco_seconds, b.size_bytes)
                        .where(b.status == BLOCK_PROCESSED).order_by(b.processed_at.desc()).limit(limit))
    return [dict(r._mapping) for r in rows][::-1]
