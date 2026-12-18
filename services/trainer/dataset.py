"""Labelled feature datasets for training and evaluation.

The emulator is run as a subprocess; every lumi block is reconstructed and turned
into features as soon as it lands, then deleted, so disk use stays at a few blocks
however large the dataset. The truth fault of each block is attached from
truth_faults.jsonl. Output is one JSON line per block:

    {"run": 1, "lb": 3, "fault": "calo_scale", "params": {...}, "features": {...}}

Usage:
    python -m services.trainer.dataset --emulator build/daq_emulator/daq-emulator \
        --pool data/pool/events.bin --out data/training/reference.jsonl --runs 10
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from services.common.detector import DEFAULT_DETECTOR_PATH, Detector
from services.common.features import block_features
from services.common.formats.raw import read_block
from services.common.reco import reconstruct_block


@dataclass
class BlockSample:
    run: int
    lb: int
    fault: str
    params: dict
    features: dict

    @property
    def is_faulty(self) -> bool:
        return self.fault != "none"


@dataclass
class EmulatorRun:
    emulator: Path
    pool: Path
    detector: Path = DEFAULT_DETECTOR_PATH
    runs: int = 5
    first_run: int = 1
    events_per_lb: int = 2000
    lbs_per_run: int = 20
    fault_prob: float = 0.0
    faults: str = "dead_region,calo_scale,noise_burst,misalignment"
    seed: int = 1
    noise_scale: float = 1.0

    def command(self, outdir: Path) -> list[str]:
        return [str(self.emulator), "--pool", str(self.pool), "--detector", str(self.detector),
                "--outdir", str(outdir), "--rate", "0", "--quiet",
                "--seed", str(self.seed), "--first-run", str(self.first_run),
                "--max-runs", str(self.runs), "--events-per-lb", str(self.events_per_lb),
                "--lbs-per-run", str(self.lbs_per_run), "--fault-prob", str(self.fault_prob),
                "--faults", self.faults, "--noise-scale", str(self.noise_scale)]


def read_truth_faults(path: Path) -> dict[tuple[int, int], dict]:
    """(run, lb) -> truth record; later lines win (the file is appended to)."""
    truth = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                truth[(rec["run"], rec["lb"])] = rec
    return truth


def generate(spec: EmulatorRun, out: Path, poll_seconds: float = 0.2) -> list[BlockSample]:
    """Run the emulator and stream its blocks into a features dataset at `out`."""
    detector = Detector.load(spec.detector)
    out.parent.mkdir(parents=True, exist_ok=True)
    samples: list[BlockSample] = []
    with tempfile.TemporaryDirectory(prefix="t0dataset_") as tmp, open(out, "w") as sink:
        outdir = Path(tmp)
        proc = subprocess.Popen(spec.command(outdir))
        pending: list[Path] = []
        while True:
            finished = proc.poll() is not None
            pending.extend(sorted(set(outdir.glob("*.raw")) - set(pending)))
            truth = read_truth_faults(outdir / "truth_faults.jsonl")
            # A block's truth line is written right after the block itself.
            ready = [p for p in pending if _block_id(p) in truth]
            for path in ready:
                sample = _sample(path, detector, truth[_block_id(path)])
                sink.write(json.dumps(sample.__dict__) + "\n")
                samples.append(sample)
                path.unlink()
                pending.remove(path)
            if finished and not ready:
                break
            if not ready:
                time.sleep(poll_seconds)
        if proc.returncode != 0:
            raise RuntimeError(f"emulator exited with status {proc.returncode}")
    return samples


def load(path: str | Path) -> list[BlockSample]:
    with open(path) as f:
        return [BlockSample(**json.loads(line)) for line in f if line.strip()]


def _block_id(path: Path) -> tuple[int, int]:
    run, lb = path.stem.split("_")  # run000001_lb0001
    return int(run[3:]), int(lb[2:])


def _sample(path: Path, detector: Detector, truth: dict) -> BlockSample:
    block = read_block(path)
    features = block_features(reconstruct_block(block, detector))
    return BlockSample(block.header.run, block.header.lb, truth["fault"], truth["params"], features)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--emulator", type=Path, required=True)
    p.add_argument("--pool", type=Path, required=True)
    p.add_argument("--detector", type=Path, default=DEFAULT_DETECTOR_PATH)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--first-run", type=int, default=900001)
    p.add_argument("--events-per-lb", type=int, default=2000)
    p.add_argument("--lbs-per-run", type=int, default=20)
    p.add_argument("--fault-prob", type=float, default=0.0)
    p.add_argument("--faults", default=EmulatorRun.faults)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--noise-scale", type=float, default=1.0)
    a = p.parse_args(argv)
    spec = EmulatorRun(a.emulator, a.pool, a.detector, a.runs, a.first_run, a.events_per_lb,
                       a.lbs_per_run, a.fault_prob, a.faults, a.seed, a.noise_scale)
    samples = generate(spec, a.out)
    n_faulty = sum(s.is_faulty for s in samples)
    print(f"wrote {len(samples)} blocks ({n_faulty} with faults) to {a.out}")


if __name__ == "__main__":
    main()
