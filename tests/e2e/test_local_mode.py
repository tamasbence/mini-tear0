"""End-to-end against the running local mode (`make local`): real services in docker compose,
real Postgres and the minimal Rucio. Skipped unless E2E_INGEST_URL / E2E_DASHBOARD_URL are set
(`make e2e-local` sets them).

The scenario's model is trained here (same block size and noise as the scenario) and
published through the compose trainer, then the emulator output is posted over HTTP and
the dashboard API is polled until every run has been decided.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from services.common.detector import REPO_ROOT
from services.trainer import dataset

from ..helpers import read_jsonl, run_emulator
from . import scenario

INGEST = os.environ.get("E2E_INGEST_URL")
DASHBOARD = os.environ.get("E2E_DASHBOARD_URL")
OFFSET = int(os.environ.get("E2E_RUN_OFFSET", "500000"))
T0_DISK_HOST = Path(os.environ.get("T0_DISK_HOST", REPO_ROOT / "data" / "t0disk"))
TIMEOUT_S = float(os.environ.get("E2E_TIMEOUT_S", "600"))

pytestmark = [pytest.mark.e2e, pytest.mark.emulator,
              pytest.mark.skipif(not (INGEST and DASHBOARD), reason="local mode not running (make local)")]


def train_in_compose(emulator: Path, pool: Path) -> None:
    training = T0_DISK_HOST / "training"
    dataset.generate(scenario.reference_spec(emulator, pool), training / "e2e_reference.jsonl")
    subprocess.run(["docker", "compose", "--profile", "train", "run", "--rm", "trainer",
                    "python", "-m", "services.trainer.train",
                    "--reference", "/srv/t0disk/training/e2e_reference.jsonl",
                    "--target-fpr", "0", "--threshold-margin", str(scenario.THRESHOLD_MARGIN),
                    "--compare", "isolation_forest"], cwd=REPO_ROOT, check=True)


def wait_for_decisions(client: httpx.Client, run_numbers: list[int]) -> dict[int, dict]:
    deadline = time.monotonic() + TIMEOUT_S
    decided = {"auto_signed_off", "pending_manual"}
    while time.monotonic() < deadline:
        views = {}
        for run in run_numbers:
            resp = client.get(f"{DASHBOARD}/api/runs/{run}")
            if resp.status_code == 200:
                views[run] = resp.json()
        done = len(views) == len(run_numbers) and all(
            v["run"]["status"] in decided and all(b["rucio_status"] == "registered" for b in v["blocks"])
            for v in views.values())
        closed = done and all(not v["dataset"]["is_open"] for v in views.values()
                              if v["run"]["status"] == "auto_signed_off")
        if closed:
            return views
        time.sleep(3)
    pytest.fail(f"runs not decided within {TIMEOUT_S:.0f} s")


def test_local_mode_end_to_end(emulator, pool_path, tmp_path):
    train_in_compose(emulator, pool_path)
    specs = scenario.runs(OFFSET)
    with httpx.Client(timeout=120) as client:
        for spec in specs:
            outbox = tmp_path / f"outbox{spec.run}"
            run_emulator(pool_path, outbox, truth_dir=tmp_path, **scenario.emulator_args(spec))
            for path in sorted(outbox.glob("*.raw")):
                with open(path, "rb") as f:
                    resp = client.post(f"{INGEST}/blocks", files={"file": (path.name, f, "application/octet-stream")})
                assert resp.status_code in (200, 201), resp.text
                path.unlink()
        views = wait_for_decisions(client, [s.run for s in specs])
    truth = {(t["run"], t["lb"]): t["fault"] for t in read_jsonl(tmp_path / "truth_faults.jsonl")}
    metrics = scenario.check_outcome(views, truth, OFFSET)
    for view in views.values():
        assert view["dataset"]["rules"][0]["state"] in ("OK", "REPLICATING")
    print(f"\nlocal-mode e2e: recall {metrics['recall']:.2f}, FPR {metrics['fpr']:.2f}")
