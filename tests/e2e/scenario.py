"""The end-to-end scenario shared by the in-process and the docker-compose e2e tests.

3 runs x 20 lumi blocks from the emulator (rate 0, fixed seeds, small blocks for speed):
run 1 is fault-free, runs 2 and 3 have faults injected at hit level. The model is trained
on separate fault-free reference runs with the same block size and noise level.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from services.trainer.dataset import EmulatorRun

EVENTS_PER_LB = 1000
LBS_PER_RUN = 20
NOISE_SCALE = 0.25  # ~5 kB/event keeps the test light on disk
THRESHOLD_MARGIN = 0.5
MIN_RECALL = 0.6
MAX_FPR = 0.05


@dataclass(frozen=True)
class RunSpec:
    run: int
    fault_prob: float
    faults: str
    seed: int


_RUNS = (
    RunSpec(1, 0.0, "calo_scale", 101),
    RunSpec(2, 0.4, "calo_scale,noise_burst,dead_region", 102),
    RunSpec(3, 0.4, "dead_region,calo_scale,noise_burst,misalignment", 103),
)


def runs(offset: int = 0) -> tuple[RunSpec, ...]:
    """The scenario's runs; `offset` keeps them apart from other runs in a live system."""
    return tuple(RunSpec(r.run + offset, r.fault_prob, r.faults, r.seed) for r in _RUNS)



def reference_spec(emulator: Path, pool: Path, runs: int = 8) -> EmulatorRun:
    return EmulatorRun(emulator, pool, runs=runs, first_run=900001, events_per_lb=EVENTS_PER_LB,
                       lbs_per_run=LBS_PER_RUN, fault_prob=0.0, seed=42, noise_scale=NOISE_SCALE)


def emulator_args(spec: RunSpec) -> dict:
    return dict(first_run=spec.run, max_runs=1, events_per_lb=EVENTS_PER_LB, lbs_per_run=LBS_PER_RUN,
                fault_prob=spec.fault_prob, faults=spec.faults, seed=spec.seed, noise_scale=NOISE_SCALE)


def check_outcome(views: dict[int, dict], truth: dict[tuple[int, int], str], offset: int = 0) -> dict:
    """Assertions on the final state; `views[run]` is the dashboard's /api/runs/{run} payload."""
    specs = runs(offset)
    flagged_faulty = flagged_good = n_faulty = n_good = 0
    for spec in specs:
        view = views[spec.run]
        blocks = view["blocks"]
        assert len(blocks) == LBS_PER_RUN, f"run {spec.run}: {len(blocks)} blocks"
        assert all(b["status"] == "processed" for b in blocks), f"run {spec.run}: unprocessed blocks"
        assert all(b["rucio_status"] == "registered" for b in blocks)
        assert view["dataset"]["n_files"] == LBS_PER_RUN, "every block must be in its run dataset"
        for b in blocks:
            faulty = truth[(spec.run, b["lb"])] != "none"
            n_faulty += faulty
            n_good += not faulty
            flagged_faulty += faulty and b["flagged"]
            flagged_good += (not faulty) and b["flagged"]

    clean = views[specs[0].run]
    assert clean["run"]["status"] == "auto_signed_off"
    assert clean["dataset"]["is_open"] is False, "signed-off runs have closed datasets"
    assert clean["dataset"]["metadata"].get("dq_status") == "good"
    for spec in specs[1:]:
        assert any(truth[(spec.run, lb)] != "none" for lb in range(1, LBS_PER_RUN + 1))
        assert views[spec.run]["run"]["status"] == "pending_manual"
        assert views[spec.run]["dataset"]["is_open"] is True

    recall = flagged_faulty / n_faulty
    fpr = flagged_good / n_good
    assert recall >= MIN_RECALL, f"recall {recall:.2f}"
    assert fpr <= MAX_FPR, f"FPR {fpr:.2f}"
    return {"recall": recall, "fpr": fpr, "n_faulty": n_faulty, "n_good": n_good}
