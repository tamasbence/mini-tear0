"""Work-queue and state queries against a real Postgres."""

import threading
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from services.common import db

pytestmark = pytest.mark.postgres


def add_blocks(engine, run, n, lbs_in_run=None):
    with engine.begin() as conn:
        for lb in range(1, n + 1):
            db.record_block(conn, run, lb, lbs_in_run or n, f"/t0/{run}/{lb}", 1000 + lb, f"{lb:08x}")


def test_record_block_creates_run_and_is_idempotent(engine):
    with engine.begin() as conn:
        row, created = db.record_block(conn, 7, 1, 20, "/p", 123, "0000abcd")
        again, created_again = db.record_block(conn, 7, 1, 20, "/p", 123, "0000abcd")
    assert created and not created_again
    assert row == again
    assert row["status"] == db.BLOCK_NEW and row["rucio_status"] == db.RUCIO_PENDING
    with engine.connect() as conn:
        run = db.get_run(conn, 7)
    assert run["status"] == "open" and run["expected_lbs"] == 20 and not run["dataset_closed"]


def test_claims_follow_arrival_order(engine):
    add_blocks(engine, 1, 3)
    claimed = [db.claim_next_block(engine, "w")["lb"] for _ in range(3)]
    assert claimed == [1, 2, 3]
    assert db.claim_next_block(engine, "w") is None


def test_two_workers_never_take_the_same_block(engine):
    add_blocks(engine, 1, 60, lbs_in_run=60)
    taken: dict[str, list] = {"a": [], "b": [], "c": []}
    barrier = threading.Barrier(len(taken))

    def worker(name):
        barrier.wait()
        while (block := db.claim_next_block(engine, name)) is not None:
            taken[name].append((block["run"], block["lb"]))

    threads = [threading.Thread(target=worker, args=(n,)) for n in taken]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    all_taken = [b for blocks in taken.values() for b in blocks]
    assert len(all_taken) == 60 and len(set(all_taken)) == 60
    assert sum(1 for blocks in taken.values() if blocks) >= 2  # the work was actually shared


def test_locked_row_is_skipped_not_waited_for(engine):
    add_blocks(engine, 1, 2)
    with engine.connect() as conn, conn.begin():
        conn.execute(select(db.lumi_blocks).where(db.lumi_blocks.c.lb == 1).with_for_update())
        other = db.claim_next_block(engine, "w2")  # must not block on lb 1
    assert other["lb"] == 2


def test_complete_and_fail(engine):
    add_blocks(engine, 1, 2)
    first = db.claim_next_block(engine, "w")
    db.complete_block(engine, 1, first["lb"], score=0.7, flagged=True, features={"a": [1, 2]},
                      model_version=3, reco_seconds=0.25)
    second = db.claim_next_block(engine, "w")
    db.fail_block(engine, 1, second["lb"], "boom" * 1000)
    with engine.connect() as conn:
        done = db.get_block(conn, 1, first["lb"])
        failed = db.get_block(conn, 1, second["lb"])
        counts = db.run_block_counts(conn, 1)
    assert done["status"] == "processed" and done["flagged"] and done["features_json"] == {"a": [1, 2]}
    assert done["claimed_by"] == "w" and done["processed_at"] is not None
    assert failed["status"] == "failed" and len(failed["error"]) == 2000
    assert counts == {"received": 2, "processed": 1, "failed": 1, "flagged": 1, "registered": 0}


def test_stale_claims_are_requeued(engine):
    add_blocks(engine, 1, 2)
    db.claim_next_block(engine, "dead-worker")
    db.claim_next_block(engine, "live-worker")
    with engine.begin() as conn:
        conn.execute(update(db.lumi_blocks).where(db.lumi_blocks.c.claimed_by == "dead-worker")
                     .values(claimed_at=db.utcnow() - timedelta(hours=1)))
    assert db.requeue_stale_claims(engine, timedelta(minutes=10)) == 1
    assert db.claim_next_block(engine, "w")["lb"] == 1


def test_rucio_pending_listing(engine):
    add_blocks(engine, 1, 3)
    with engine.begin() as conn:
        db.set_rucio_status(conn, 1, 2, db.RUCIO_REGISTERED)
        assert [b["lb"] for b in db.blocks_pending_rucio(conn)] == [1, 3]
        assert db.run_block_counts(conn, 1)["registered"] == 1


def test_runs_and_decisions(engine):
    add_blocks(engine, 1, 2)
    add_blocks(engine, 2, 1)
    with engine.begin() as conn:
        db.update_run(conn, 2, status="pending_manual")
        db.add_decision(conn, 2, "alice", "approve", "looks fine")
    with engine.connect() as conn:
        assert [r["run"] for r in db.runs_with_status(conn, ("open",))] == [1]
        listed = db.list_runs(conn)
        assert [r["run"] for r in listed] == [2, 1] and listed[1]["received"] == 2
        assert db.run_decisions(conn, 2)[0]["user"] == "alice"
        assert db.run_block_counts(conn, 99)["received"] == 0


def test_pipeline_metrics(engine):
    add_blocks(engine, 1, 4)
    block = db.claim_next_block(engine, "w")
    db.complete_block(engine, 1, block["lb"], score=0.1, flagged=False, features={}, model_version=1,
                      reco_seconds=0.1)
    db.claim_next_block(engine, "w")
    with engine.connect() as conn:
        m = db.pipeline_metrics(conn)
        recent = db.recent_processed_blocks(conn)
    assert m["backlog"] == 3 and m["queued"] == 2 and m["in_progress"] == 1
    assert m["blocks_total"] == 4 and m["rucio_pending"] == 4
    assert m["ingest_mb_per_s"] == pytest.approx(sum(1000 + lb for lb in range(1, 5)) / 1e6 / 60)
    assert len(recent) == 1 and recent[0]["reco_seconds"] == 0.1
