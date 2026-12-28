"""Load test (`make load`): ramp the input rate (1x, 3x, 10x) for 1 and N DQ workers against a
running deployment (local compose or kind), record backlog / rates / latency / reco CPU,
then save a CSV, a summary and plots.

    python scripts/load_test.py --mode local --emulator build/daq_emulator/daq-emulator \
        --pool data/pool/events.npy --out results/load
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
UPLOADER = REPO / "provisioning" / "modules" / "tier0daq" / "files" / "daq-uploader.sh"


@dataclass
class Sample:
    workers: int
    multiplier: float
    phase: str          # "load" while the emulator runs, "drain" afterwards
    t: float            # seconds since the start of this step
    backlog: int
    ingest_mb_per_s: float
    processed_blocks_per_s: float
    latency_s: float | None
    reco_seconds: float | None


def scale_workers(mode: str, n: int) -> None:
    if mode == "kind":
        subprocess.run(["kubectl", "--context", "kind-tier0", "-n", "tier0", "scale", "deploy/dq-worker",
                        f"--replicas={n}"], check=True)
        subprocess.run(["kubectl", "--context", "kind-tier0", "-n", "tier0", "rollout", "status",
                        "deploy/dq-worker", "--timeout=120s"], check=True)
    else:
        subprocess.run(["docker", "compose", "up", "-d", "--no-recreate", "--scale", f"dq-worker={n}", "dq-worker"],
                       cwd=REPO, check=True)


def sample(client: httpx.Client, args, workers: int, multiplier: float, phase: str, t: float) -> Sample:
    m = client.get(f"{args.dashboard_url}/api/metrics").json()
    recent = m.get("recent_blocks", [])[-10:]
    lat = [b["latency_s"] for b in recent if b.get("latency_s") is not None]
    reco = [b["reco_seconds"] for b in recent if b.get("reco_seconds") is not None]
    return Sample(workers, multiplier, phase, round(t, 1), m["backlog"], m["ingest_mb_per_s"],
                  m["processed_blocks_per_s"], sum(lat) / len(lat) if lat else None,
                  sum(reco) / len(reco) if reco else None)


def run_step(client, args, workers: int, multiplier: float, first_run: int) -> list[Sample]:
    samples = []
    with tempfile.TemporaryDirectory() as tmp:
        outbox, sent = Path(tmp) / "outbox", Path(tmp) / "sent"
        outbox.mkdir()
        emulator = subprocess.Popen([
            str(args.emulator), "--pool", str(args.pool), "--detector", str(REPO / "formats" / "detector.yaml"),
            "--outdir", str(outbox), "--rate", str(args.base_rate * multiplier), "--first-run", str(first_run),
            "--fault-prob", "0.1", "--quiet"])
        uploader = subprocess.Popen(["bash", str(UPLOADER)], env={"INGEST_URL": args.ingest_url, "OUTBOX": str(outbox),
                                                                 "SENT": str(sent), "PATH": "/usr/bin:/bin"},
                                    stdout=subprocess.DEVNULL)
        start = time.monotonic()
        try:
            while (t := time.monotonic() - start) < args.duration:
                samples.append(sample(client, args, workers, multiplier, "load", t))
                time.sleep(args.interval)
            emulator.terminate()
            emulator.wait()
            while (t := time.monotonic() - start) < args.duration + args.drain_timeout:
                s = sample(client, args, workers, multiplier, "drain", t)
                samples.append(s)
                if s.backlog == 0 and not list(outbox.glob("*.raw")):
                    break
                time.sleep(args.interval)
        finally:
            emulator.kill()
            uploader.terminate()
            for f in sent.glob("*.raw"):
                f.unlink()
    return samples


def summarize(samples: list[Sample]) -> list[dict]:
    """Per (workers, multiplier): peak backlog, mean latency / reco CPU, drain time."""
    steps: dict[tuple[int, float], list[Sample]] = {}
    for s in samples:
        steps.setdefault((s.workers, s.multiplier), []).append(s)
    out = []
    for (workers, mult), ss in sorted(steps.items()):
        lat = [s.latency_s for s in ss if s.latency_s is not None]
        reco = [s.reco_seconds for s in ss if s.reco_seconds is not None]
        load_end = max((s.t for s in ss if s.phase == "load"), default=0.0)
        out.append({
            "workers": workers, "multiplier": mult, "peak_backlog": max(s.backlog for s in ss),
            "mean_latency_s": sum(lat) / len(lat) if lat else None,
            "mean_reco_s": sum(reco) / len(reco) if reco else None,
            "drain_s": max(s.t for s in ss) - load_end,
            "keeps_up": ss[-1].backlog == 0,
        })
    return out


def plot(samples: list[Sample], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4))
    for key in sorted({(s.workers, s.multiplier) for s in samples}):
        ss = [s for s in samples if (s.workers, s.multiplier) == key]
        label = f"{key[0]} worker(s), {key[1]:g}x"
        ax1.plot([s.t for s in ss], [s.backlog for s in ss], label=label)
        ax2.plot([s.t for s in ss if s.latency_s is not None], [s.latency_s for s in ss if s.latency_s is not None],
                 label=label)
    ax1.set(xlabel="time [s]", ylabel="backlog [blocks]", title="Backlog")
    ax2.set(xlabel="time [s]", ylabel="latency received -> processed [s]", title="Latency")
    ax1.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)


def docker_stats() -> str:
    result = subprocess.run(["docker", "stats", "--no-stream", "--format",
                             "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"], capture_output=True, text=True)
    return result.stdout


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--mode", choices=["local", "kind"], default="local")
    p.add_argument("--emulator", type=Path, required=True)
    p.add_argument("--pool", type=Path, required=True)
    p.add_argument("--ingest-url", default="http://localhost:8000")
    p.add_argument("--dashboard-url", default="http://localhost:8080")
    p.add_argument("--base-rate", type=float, default=50.0, help="events/s at 1x")
    p.add_argument("--multipliers", default="1,3,10")
    p.add_argument("--workers", default="1,3")
    p.add_argument("--duration", type=float, default=180.0, help="seconds of input per step")
    p.add_argument("--drain-timeout", type=float, default=300.0)
    p.add_argument("--interval", type=float, default=2.0)
    p.add_argument("--out", type=Path, default=Path("results/load"))
    a = p.parse_args(argv)

    a.out.mkdir(parents=True, exist_ok=True)
    samples: list[Sample] = []
    stats = []
    with httpx.Client(timeout=30) as client:
        first_run = 600000
        for workers in map(int, a.workers.split(",")):
            scale_workers(a.mode, workers)
            for mult in map(float, a.multipliers.split(",")):
                print(f"step: {workers} worker(s), {mult:g}x = {a.base_rate * mult:g} events/s")
                samples += run_step(client, a, workers, mult, first_run)
                stats.append(f"## {workers} worker(s), {mult:g}x\n{docker_stats()}")
                first_run += 100
    with open(a.out / "samples.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(asdict(samples[0])))
        writer.writeheader()
        writer.writerows(asdict(s) for s in samples)
    summary = summarize(samples)
    (a.out / "summary.json").write_text(json.dumps(summary, indent=2))
    (a.out / "docker_stats.txt").write_text("\n".join(stats))
    plot(samples, a.out / "load.png")
    for row in summary:
        print(row)


if __name__ == "__main__":
    main()
