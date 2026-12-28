"""Offline results for the README: reconstruction validation, healthy vs faulty blocks and the
model comparison. Runs the C++ emulator on the truth pool; writes PNGs to docs/img/ and the
numbers to docs/results.md.

    python scripts/make_results.py --emulator build/daq_emulator/daq-emulator --pool data/pool/events.npy \
        --training data/t0disk/training
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from services.common.detector import REPO_ROOT, Detector  # noqa: E402
from services.common.features import OCC_ETA_BINS, OCC_PHI_BINS, best_z_candidates, block_features  # noqa: E402
from services.common.formats.raw import read_block  # noqa: E402
from services.common.reco import RECO_DTYPE, reconstruct_block  # noqa: E402

DETECTOR = REPO_ROOT / "formats" / "detector.yaml"


def emulate(emulator: Path, pool: Path, outdir: Path, **options) -> list[Path]:
    args = [str(emulator), "--pool", str(pool), "--detector", str(DETECTOR), "--outdir", str(outdir),
            "--rate", "0", "--quiet"]
    for k, v in options.items():
        args += [f"--{k.replace('_', '-')}", str(v)]
    subprocess.run(args, check=True, capture_output=True)
    return sorted(outdir.glob("*.raw"))


def jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def reco_blocks(paths: list[Path], det: Detector):
    out = []
    for p in paths:
        out.append(reconstruct_block(read_block(p), det))
        p.unlink()  # 40 MB each: keep the disk free
    return out


def validation(emulator, pool, det, img: Path, tmp: Path) -> dict:
    blocks = reco_blocks(emulate(emulator, pool, tmp, events_per_lb=2000, max_blocks=3, truth_sample_every=1,
                                 seed=21), det)
    truth = {(t["lb"], t["index"], lep["label"]): lep
             for t in jsonl(tmp / "truth_events.jsonl") for lep in t["leptons"]}
    n_truth = len(truth)
    pairs = [(truth[(lb, int(r["event"]), int(r["label"]))], r) for lb, b in enumerate(blocks, 1) for r in b.leptons]
    res = {f: np.array([r["pt"] / t["pt"] - 1 for t, r in pairs if t["type"] == f]) for f in (11, 13)}
    eff = len(pairs) / n_truth
    charge = np.mean([t["charge"] == r["charge"] for t, r in pairs])
    ident = np.mean([t["type"] == r["type"] for t, r in pairs])

    # Z peak: the same events, truth leptons vs reconstructed leptons (events numbered across blocks).
    offset = 0
    rows_t, rows_r = [], []
    for lb, b in enumerate(blocks, 1):
        for r in b.leptons:
            t = truth[(lb, int(r["event"]), int(r["label"]))]
            ev = offset + int(r["event"])
            rows_t.append((ev, r["label"], t["type"], t["charge"], 10, t["pt"], t["eta"], t["phi"], t["e"]))
            rows_r.append((ev,) + tuple(r)[1:])
        offset += b.n_events
    truth_arr = np.array(rows_t, RECO_DTYPE)
    reco_arr = np.array(rows_r, RECO_DTYPE)
    m_truth, _ = best_z_candidates(truth_arr, offset)
    m_reco, flav = best_z_candidates(reco_arr, offset)

    fig, axes = plt.subplots(1, 3, figsize=(13, 3.8))
    for ax, (f, name) in zip(axes[:2], ((13, "muons (track pT)"), (11, "electrons (calorimeter E)")), strict=True):
        ax.hist(res[f] * 100, bins=80, range=(-8, 8), color="#2a6fdb")
        ax.set(title=f"{name}: σ = {np.std(res[f]) * 100:.2f} %", xlabel="pT(reco) / pT(truth) − 1 [%]")
    bins = np.linspace(70, 110, 41)
    axes[2].hist(m_truth[np.isfinite(m_truth)], bins, histtype="step", color="k", label="truth leptons")
    axes[2].hist(m_reco[np.isfinite(m_reco)], bins, histtype="step", color="#d9480f", label="reconstructed")
    axes[2].set(title="Z peak, same events", xlabel="m(ll) [GeV]")
    axes[2].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(img / "reco_validation.png", dpi=110)
    plt.close(fig)
    return {"efficiency": eff, "charge": charge, "id": ident, "res_mu": np.std(res[13]), "res_e": np.std(res[11]),
            "bias_mu": np.median(res[13]), "bias_e": np.median(res[11]), "n_leptons": n_truth}


def faults(emulator, pool, det, img: Path, tmp: Path) -> dict:
    def run(name, **opts):
        d = tmp / name
        d.mkdir()
        b = reco_blocks(emulate(emulator, pool, d, events_per_lb=2000, max_blocks=1, seed=31, **opts), det)[0]
        truth = jsonl(d / "truth_faults.jsonl")[0]
        return b, block_features(b), truth

    healthy, f_h, _ = run("healthy")
    scaled, f_s, t_s = run("calo", fault_prob=1, faults="calo_scale")
    dead, f_d, t_d = run("dead", fault_prob=1, faults="dead_region")

    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    bins = np.linspace(75, 105, 31)
    scaled_label = f"calo_scale δ = {t_s['params']['delta']:+.3f}"
    for b, label, colour in ((healthy, "healthy", "k"), (scaled, scaled_label, "#d9480f")):
        m, flav = best_z_candidates(b.leptons, b.n_events)
        axes[0].hist(m[flav == 11], bins, histtype="step", color=colour, label=label)
    axes[0].set(title="Z → ee peak of one lumi block", xlabel="m(ee) [GeV]")
    axes[0].legend(fontsize=8)
    occ_h = np.add(f_h["occ_e"], f_h["occ_mu"]).reshape(OCC_ETA_BINS, OCC_PHI_BINS)
    occ_d = np.add(f_d["occ_e"], f_d["occ_mu"]).reshape(OCC_ETA_BINS, OCC_PHI_BINS)
    ratio = np.divide(occ_d, occ_h, out=np.ones_like(occ_d), where=occ_h > 0)
    im = axes[1].imshow(ratio, origin="lower", cmap="RdBu", vmin=0, vmax=2, extent=(-np.pi, np.pi, -2.5, 2.5),
                        aspect="auto")
    p = t_d["params"]
    axes[1].add_patch(plt.Rectangle((p["phi_min"], p["eta_min"]), p["phi_width"], p["eta_max"] - p["eta_min"],
                                    fill=False, ls="--", color="k"))
    axes[1].set(title="dead_region: lepton occupancy faulty / healthy", xlabel="φ", ylabel="η")
    fig.colorbar(im, ax=axes[1])
    fig.tight_layout()
    fig.savefig(img / "faults.png", dpi=110)
    plt.close(fig)
    return {"delta": t_s["params"]["delta"], "zee_healthy": f_h["zee_mass"], "zee_scaled": f_s["zee_mass"]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--emulator", type=Path, required=True)
    p.add_argument("--pool", type=Path, required=True)
    p.add_argument("--out", type=Path, default=REPO_ROOT / "docs")
    a = p.parse_args()
    img = a.out / "img"
    img.mkdir(parents=True, exist_ok=True)
    det = Detector.load(DETECTOR)
    with tempfile.TemporaryDirectory() as tmp:
        v = validation(a.emulator, a.pool, det, img, Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        f = faults(a.emulator, a.pool, det, img, Path(tmp))
    text = (f"Reconstruction validation ({v['n_leptons']} truth leptons): efficiency {v['efficiency']:.4f}, "
            f"charge {v['charge']:.4f}, identification {v['id']:.4f}; pT resolution muons "
            f"{v['res_mu'] * 100:.2f} % (bias {v['bias_mu'] * 100:+.2f} %), electrons {v['res_e'] * 100:.2f} % "
            f"(bias {v['bias_e'] * 100:+.2f} %).\n\n"
            f"calo_scale δ = {f['delta']:+.3f}: Z→ee peak {f['zee_healthy']:.2f} → {f['zee_scaled']:.2f} GeV "
            f"({(f['zee_scaled'] / f['zee_healthy'] - 1) * 100:+.2f} %).\n")
    (a.out / "results.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
