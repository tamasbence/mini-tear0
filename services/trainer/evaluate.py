"""Detection performance against the emulator's truth: recall per fault type and size, FPR, ROC."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from sklearn.metrics import roc_auc_score, roc_curve

FAULT_TYPES = ("dead_region", "calo_scale", "noise_burst", "misalignment")

# One number per fault describing how large it is, and its unit for the report.
FAULT_SIZE = {
    "dead_region": (lambda p: (p["eta_max"] - p["eta_min"]) * p["phi_width"], "eta x phi area"),
    "calo_scale": (lambda p: abs(p["delta"]) * 100, "|delta| %"),
    "noise_burst": (lambda p: p["fraction"] * (p["multiplier"] - 1), "extra noise / nominal"),
    "misalignment": (lambda p: abs(p["shift_m"]) * 1e6, "|shift| um"),
}


def fault_size(fault: str, params: dict) -> float:
    return float(FAULT_SIZE[fault][0](params)) if fault in FAULT_SIZE else 0.0


def evaluate(scores: np.ndarray, threshold: float, faults: list[str], params: list[dict],
             n_size_bins: int = 3) -> dict:
    """Metrics for blocks with known truth (`faults[i] == "none"` for good blocks)."""
    scores = np.asarray(scores, dtype=float)
    faulty = np.array([f != "none" for f in faults])
    flagged = scores > threshold
    result = {
        "threshold": float(threshold),
        "n_good": int((~faulty).sum()),
        "n_faulty": int(faulty.sum()),
        "fpr": _rate(flagged[~faulty]),
        "recall": _rate(flagged[faulty]),
        "per_fault": {},
    }
    if faulty.any() and (~faulty).any():
        fpr, tpr, _ = roc_curve(faulty, scores)
        result["auc"] = float(roc_auc_score(faulty, scores))
        result["roc"] = {"fpr": fpr.tolist(), "tpr": tpr.tolist()}
    for fault in FAULT_TYPES:
        idx = [i for i, f in enumerate(faults) if f == fault]
        if not idx:
            continue
        sizes = np.array([fault_size(fault, params[i]) for i in idx])
        hits = flagged[idx]
        edges = np.quantile(sizes, np.linspace(0, 1, n_size_bins + 1))
        bins = []
        for lo, hi in zip(edges[:-1], edges[1:], strict=True):
            sel = (sizes >= lo) & (sizes <= hi)
            bins.append({"lo": float(lo), "hi": float(hi), "n": int(sel.sum()), "recall": _rate(hits[sel])})
        result["per_fault"][fault] = {"n": len(idx), "recall": _rate(hits), "unit": FAULT_SIZE[fault][1],
                                      "by_size": bins}
    return result


def markdown_report(results: dict[str, dict], default_kind: str) -> str:
    """Comparison table of all models (rows) by fault type (columns)."""
    lines = [f"Default model: **{default_kind}**", "",
             "| model | FPR | recall | AUC | " + " | ".join(FAULT_TYPES) + " |",
             "|---|---|---|---|" + "---|" * len(FAULT_TYPES)]
    for kind, r in results.items():
        per = [_fmt(r["per_fault"].get(f, {}).get("recall")) for f in FAULT_TYPES]
        lines.append(f"| {kind} | {_fmt(r['fpr'])} | {_fmt(r['recall'])} | {_fmt(r.get('auc'))} | "
                     + " | ".join(per) + " |")
    lines += ["", "Recall by fault size (default model):", ""]
    for fault, info in results[default_kind]["per_fault"].items():
        bins = ", ".join(f"[{b['lo']:.3g}, {b['hi']:.3g}]: {_fmt(b['recall'])} (n={b['n']})"
                         for b in info["by_size"])
        lines.append(f"- {fault} ({info['unit']}): {bins}")
    return "\n".join(lines) + "\n"


def plot_roc(results: dict[str, dict], path: Path) -> bool:
    """ROC curves of all models; returns False if matplotlib is not installed."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fig, ax = plt.subplots(figsize=(5, 4.5))
    for kind, r in results.items():
        if "roc" in r:
            ax.plot(r["roc"]["fpr"], r["roc"]["tpr"], label=f"{kind} (AUC {r['auc']:.3f})")
    ax.plot([0, 1], [0, 1], color="grey", lw=0.8, ls="--")
    ax.set_xlabel("false-positive rate (good blocks flagged)")
    ax.set_ylabel("recall (faulty blocks flagged)")
    ax.set_title("Lumi-block anomaly detection")
    ax.legend(loc="lower right", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return True


def _rate(mask: np.ndarray) -> float | None:
    return float(np.mean(mask)) if len(mask) else None


def _fmt(v) -> str:
    return "–" if v is None else f"{v:.3f}"
