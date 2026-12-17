"""Per-lumi-block monitoring features from reconstructed leptons.

Histograms are normalised by the number of events so blocks of different sizes
are comparable. Features are kept as a named dict (stored as JSON, shown on the
dashboard) and flattened to a fixed-order vector for the models.
"""

from __future__ import annotations

import warnings
from itertools import combinations

import numpy as np

from .formats.truth_pool import ELECTRON, MUON
from .reco.reconstruct import RecoResult

Z_MASS = 91.1876
OCC_ETA_BINS, OCC_PHI_BINS = 10, 16
OCC_ETA_RANGE = (-2.5, 2.5)
OCC_PHI_RANGE = (-np.pi, np.pi)
PT_EDGES = np.geomspace(5.0, 300.0, 13)
MLL_EDGES = np.linspace(70.0, 110.0, 21)
MAX_MULTIPLICITY = 4

HISTOGRAMS: dict[str, int] = {
    "occ_e": OCC_ETA_BINS * OCC_PHI_BINS,
    "occ_mu": OCC_ETA_BINS * OCC_PHI_BINS,
    "pt_e": len(PT_EDGES) - 1,
    "pt_mu": len(PT_EDGES) - 1,
    "mll": len(MLL_EDGES) - 1,
    "multiplicity": MAX_MULTIPLICITY + 1,
}
SCALARS: tuple[str, ...] = (
    "electrons_per_event", "muons_per_event",
    "zee_mass", "zee_width", "zmm_mass", "zmm_width",
    "mu_mean_q_over_pt", "hits_per_track", "noise_tracker_hits_per_event",
    "calo_cells_per_event", "calo_noise_mean_gev",
)


def feature_names() -> list[str]:
    names = [f"{group}[{i}]" for group, size in HISTOGRAMS.items() for i in range(size)]
    return names + list(SCALARS)


def feature_groups() -> dict[str, slice]:
    """Slice of the flat feature vector belonging to each histogram / scalar."""
    out, start = {}, 0
    for group, size in HISTOGRAMS.items():
        out[group] = slice(start, start + size)
        start += size
    for name in SCALARS:
        out[name] = slice(start, start + 1)
        start += 1
    return out


def feature_vector(features: dict) -> np.ndarray:
    parts = [np.asarray(features[g], dtype=float).ravel() for g in HISTOGRAMS]
    parts.append(np.array([features[s] if features[s] is not None else np.nan for s in SCALARS], dtype=float))
    return np.concatenate(parts)


def features_from_vector(vector: np.ndarray) -> dict:
    """Inverse of feature_vector (histograms become lists again)."""
    out = {}
    for name, sl in feature_groups().items():
        out[name] = vector[sl] if name in HISTOGRAMS else vector[sl][0]
    return to_json_ready(out)


def mean_features(features: list[dict]) -> dict:
    """Bin-by-bin mean of several blocks' features (the "reference" block)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-missing feature -> NaN -> None
        mean = np.nanmean(np.stack([feature_vector(f) for f in features]), axis=0)
    return features_from_vector(mean)


def block_features(reco: RecoResult) -> dict:
    lep = reco.leptons
    n_events = max(reco.n_events, 1)
    electrons = lep[lep["type"] == ELECTRON]
    muons = lep[lep["type"] == MUON]
    masses, flavour = best_z_candidates(lep, reco.n_events)
    zee = z_peak(masses[flavour == ELECTRON])
    zmm = z_peak(masses[flavour == MUON])
    multiplicity = np.bincount(np.minimum(np.bincount(lep["event"], minlength=reco.n_events),
                                          MAX_MULTIPLICITY), minlength=MAX_MULTIPLICITY + 1)

    features = {
        "occ_e": _occupancy(electrons) / n_events,
        "occ_mu": _occupancy(muons) / n_events,
        "pt_e": _histogram(electrons["pt"], PT_EDGES) / n_events,
        "pt_mu": _histogram(muons["pt"], PT_EDGES) / n_events,
        "mll": np.histogram(masses[np.isfinite(masses)], MLL_EDGES)[0] / n_events,
        "multiplicity": multiplicity / n_events,
        "electrons_per_event": len(electrons) / n_events,
        "muons_per_event": len(muons) / n_events,
        "zee_mass": zee[0], "zee_width": zee[1],
        "zmm_mass": zmm[0], "zmm_width": zmm[1],
        # Sagitta-bias monitor: ~0 for a charge-symmetric sample, shifts with misalignment.
        "mu_mean_q_over_pt": float(np.mean(muons["charge"] / muons["pt"])) if len(muons) else None,
        "hits_per_track": float(lep["n_hits"].mean()) if len(lep) else 0.0,
        "noise_tracker_hits_per_event": reco.noise_tracker_hits / n_events,
        "calo_cells_per_event": reco.calo_cells / n_events,
        "calo_noise_mean_gev": reco.calo_noise_mean_gev,
    }
    return to_json_ready(features)


def to_json_ready(features: dict) -> dict:
    """numpy -> plain lists / floats; NaN -> None (valid JSON)."""
    def clean(v):
        if isinstance(v, np.ndarray):
            return [clean(x) for x in v.ravel().tolist()]
        if v is None:
            return None
        v = float(v)
        return None if not np.isfinite(v) else v
    return {k: clean(v) for k, v in features.items()}


def best_z_candidates(leptons: np.ndarray, n_events: int) -> tuple[np.ndarray, np.ndarray]:
    """Per event, the same-flavour opposite-charge pair with mass closest to the Z.

    Returns (mass, flavour) per event; NaN / 0 where an event has no such pair.
    """
    slots = np.full((n_events, MAX_MULTIPLICITY), -1, dtype=np.int64)
    if len(leptons):
        events = leptons["event"].astype(np.int64)
        first = np.searchsorted(events, events, side="left")  # leptons are sorted by event
        rank = np.arange(len(leptons)) - first
        ok = rank < MAX_MULTIPLICITY
        slots[events[ok], rank[ok]] = np.nonzero(ok)[0]

    best_mass = np.full(n_events, np.nan)
    best_flavour = np.zeros(n_events, dtype=np.int64)
    for i, j in combinations(range(MAX_MULTIPLICITY), 2):
        a, b = slots[:, i], slots[:, j]
        present = (a >= 0) & (b >= 0)
        if not present.any():
            continue
        la, lb = leptons[np.where(present, a, 0)], leptons[np.where(present, b, 0)]
        sfos = present & (la["type"] == lb["type"]) & (la["charge"] != lb["charge"])
        mass = _pair_mass(la, lb)
        better = sfos & (np.isnan(best_mass) | (np.abs(mass - Z_MASS) < np.abs(best_mass - Z_MASS)))
        best_mass = np.where(better, mass, best_mass)
        best_flavour = np.where(better, la["type"], best_flavour)
    return best_mass, best_flavour


def z_peak(masses: np.ndarray, half_window: float = 5.0, iterations: int = 5,
           min_entries: int = 10) -> tuple[float, float]:
    """Robust Z-peak position and width: iterated mean / std in a window around the peak."""
    masses = masses[np.isfinite(masses)]
    centre = Z_MASS
    window = masses
    for _ in range(max(iterations, 1)):
        window = masses[np.abs(masses - centre) < half_window]
        if len(window) < min_entries:
            return float("nan"), float("nan")
        centre = float(window.mean())
    return centre, float(window.std())


def _pair_mass(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    pt_a, pt_b = a["pt"].astype(float), b["pt"].astype(float)
    px = pt_a * np.cos(a["phi"]) + pt_b * np.cos(b["phi"])
    py = pt_a * np.sin(a["phi"]) + pt_b * np.sin(b["phi"])
    pz = pt_a * np.sinh(a["eta"]) + pt_b * np.sinh(b["eta"])
    e = a["e"].astype(float) + b["e"].astype(float)
    return np.sqrt(np.maximum(e * e - px * px - py * py - pz * pz, 0.0))


def _occupancy(leptons: np.ndarray) -> np.ndarray:
    hist, _, _ = np.histogram2d(leptons["eta"], leptons["phi"], bins=(OCC_ETA_BINS, OCC_PHI_BINS),
                                range=(OCC_ETA_RANGE, OCC_PHI_RANGE))
    return hist


def _histogram(values: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Histogram with under/overflow folded into the first/last bin."""
    return np.histogram(np.clip(values, edges[0], edges[-1] * 0.999999), edges)[0]
