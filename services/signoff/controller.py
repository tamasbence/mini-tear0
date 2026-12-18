"""Sign-off controller: moves runs through the sign-off state machine and closes
their Rucio datasets once a decision (automatic or manual) has been made.

    python -m services.signoff.controller
"""

from __future__ import annotations

import logging
import time

from sqlalchemy.engine import Engine

from services.common import db
from services.common.catalog import CatalogError, CatalogSettings, RucioCatalog, close_run_dataset
from services.common.settings import Settings, configure_logging
from services.common.signoff import (
    FINAL,
    RunProgress,
    RunStatus,
    dq_status,
    manual_transition,
    next_status,
    signoff_mode,
)

log = logging.getLogger("signoff")


def progress_of(conn, run_row: dict) -> RunProgress:
    return RunProgress(expected=run_row["expected_lbs"], **db.run_block_counts(conn, run_row["run"]))


class SignoffController:
    def __init__(self, engine: Engine, catalog: RucioCatalog, catalog_settings: CatalogSettings) -> None:
        self.engine = engine
        self.catalog = catalog
        self.catalog_settings = catalog_settings

    def step(self) -> None:
        self.advance_runs()
        self.close_decided_datasets()

    def advance_runs(self) -> list[tuple[int, RunStatus]]:
        """Automatic transitions; returns the runs that changed status."""
        changed = []
        with self.engine.begin() as conn:
            for run in db.runs_with_status(conn, (RunStatus.OPEN, RunStatus.PROCESSING)):
                status = next_status(run["status"], progress_of(conn, run))
                if status == run["status"]:
                    continue
                values = {"status": status}
                if status == RunStatus.AUTO_SIGNED_OFF:
                    values |= {"signed_off_at": db.utcnow(), "signoff_mode": "auto"}
                db.update_run(conn, run["run"], **values)
                log.info("run %d: %s -> %s", run["run"], run["status"], status)
                changed.append((run["run"], status))
        return changed

    def close_decided_datasets(self) -> list[int]:
        """Close the dataset of every decided run once all its files are registered."""
        closed = []
        with self.engine.connect() as conn:
            todo = [r for r in db.runs_with_status(conn, tuple(FINAL)) if not r["dataset_closed"]]
            todo = [r for r in todo if progress_of(conn, r).fully_registered]
        for run in todo:
            try:
                close_run_dataset(self.catalog, self.catalog_settings, run["run"],
                                  dq_status(run["status"]), signoff_mode(run["status"]))
            except CatalogError as exc:
                log.warning("run %d: cannot close dataset yet: %s", run["run"], exc)
                continue
            with self.engine.begin() as conn:
                db.update_run(conn, run["run"], dataset_closed=True)
            log.info("run %d: dataset closed (%s, %s)", run["run"], dq_status(run["status"]),
                     signoff_mode(run["status"]))
            closed.append(run["run"])
        return closed

    def decide(self, run: int, action: str, user: str, comment: str = "") -> RunStatus:
        """Manual approve / reject of a pending run (audit-logged), then try to close the dataset."""
        with self.engine.begin() as conn:
            row = db.get_run(conn, run, for_update=True)  # serialise concurrent decisions
            if row is None:
                raise KeyError(f"unknown run {run}")
            status = manual_transition(row["status"], action)
            db.update_run(conn, run, status=status, signed_off_at=db.utcnow(), signoff_mode="manual")
            db.add_decision(conn, run, user, action, comment)
        log.info("run %d: %s by %s", run, status, user)
        self.close_decided_datasets()
        return status


def main() -> None:
    configure_logging()
    settings = Settings()
    engine = db.make_engine(settings.database_url)
    db.create_schema(engine)
    controller = SignoffController(engine, settings.make_catalog(), settings.catalog_settings)
    log.info("sign-off controller started")
    while True:
        try:
            controller.step()
        except Exception:  # noqa: BLE001 - keep the loop alive, e.g. across DB restarts
            log.exception("sign-off step failed")
        time.sleep(settings.poll_seconds)


if __name__ == "__main__":
    main()
