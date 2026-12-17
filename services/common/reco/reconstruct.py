"""Hits -> leptons for a whole lumi block at once (vectorised numpy).

1. Tracker hits are grouped by (event, label) into tracks (label 0 = noise is skipped).
2. Circle fit in the transverse plane -> radius -> pT, phi0 and charge; line fit z(r) -> eta.
3. Muon ID: the track's label has hits in >= `min_muon_stations` muon stations.
4. Electron ID: the calorimeter energy in a small window around the track's extrapolated
   impact point is at least `electron_min_e_over_p` times the track momentum; the electron
   energy is that cluster sum.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from ..detector import Detector
from ..formats.raw import RawBlock
from ..formats.truth_pool import ELECTRON, MUON
from .fit import fit_circles, fit_lines

RECO_DTYPE = np.dtype(
    [("event", "<i4"), ("label", "u1"), ("type", "i1"), ("charge", "i1"), ("n_hits", "u1"),
     ("pt", "<f4"), ("eta", "<f4"), ("phi", "<f4"), ("e", "<f4")]
)
_LABELS = 256  # labels are u8


@dataclass(frozen=True)
class RecoConfig:
    min_hits: int = 3
    origin_constrained: bool = True
    calo_window: int = 1  # half-width in cells: 1 -> 3x3
    min_muon_stations: int = 2
    electron_min_e_over_p: float = 0.5
    noise_cell_max_gev: float = 1.0


@dataclass
class RecoResult:
    leptons: np.ndarray  # RECO_DTYPE, sorted by (event, label)
    n_events: int
    n_tracks: int
    noise_tracker_hits: int
    calo_cells: int
    calo_noise_mean_gev: float
    reco_seconds: float

    def per_event(self) -> list[list[dict]]:
        out: list[list[dict]] = [[] for _ in range(self.n_events)]
        for lep in self.leptons:
            out[int(lep["event"])].append({name: lep[name].item() for name in RECO_DTYPE.names})
        return out


def reconstruct_block(block: RawBlock, detector: Detector, config: RecoConfig = RecoConfig()) -> RecoResult:
    start = time.process_time()
    trk = block.tracker
    signal = trk["label"] > 0
    keys = block.tracker_event[signal].astype(np.int64) * _LABELS + trk["label"][signal]
    track_keys, group, n_hits = np.unique(keys, return_inverse=True, return_counts=True)
    hits = trk[signal]

    circle = fit_circles(hits["x"], hits["y"], group, len(track_keys), config.origin_constrained)
    r = np.hypot(hits["x"].astype(np.float64), hits["y"].astype(np.float64))
    slope, _ = fit_lines(r, hits["z"], group, len(track_keys))

    pt = 0.3 * detector.b_field_t * circle.radius
    eta = np.arcsinh(slope)
    good = (n_hits >= config.min_hits) & np.isfinite(pt) & np.isfinite(eta)

    is_muon = _muon_station_count(block, track_keys) >= config.min_muon_stations
    cluster_e = _cluster_energy(block, detector, track_keys, circle, eta, config.calo_window)
    p = pt * np.cosh(eta)
    is_electron = ~is_muon & (cluster_e >= config.electron_min_e_over_p * p)
    keep = good & (is_muon | is_electron)

    leptons = np.zeros(int(keep.sum()), dtype=RECO_DTYPE)
    leptons["event"] = track_keys[keep] // _LABELS
    leptons["label"] = track_keys[keep] % _LABELS
    leptons["type"] = np.where(is_muon[keep], MUON, ELECTRON)
    leptons["charge"] = circle.charge[keep]
    leptons["n_hits"] = n_hits[keep]
    leptons["eta"] = eta[keep]
    leptons["phi"] = circle.phi0[keep]
    cosh_eta = np.cosh(eta[keep])
    leptons["pt"] = np.where(is_muon[keep], pt[keep], cluster_e[keep] / cosh_eta)
    leptons["e"] = np.where(is_muon[keep], pt[keep] * cosh_eta, cluster_e[keep])

    energy = block.calo["energy"]
    noise_cells = energy[energy < config.noise_cell_max_gev]
    return RecoResult(
        leptons=leptons,
        n_events=block.n_events,
        n_tracks=int(good.sum()),
        noise_tracker_hits=int((~signal).sum()),
        calo_cells=len(block.calo),
        calo_noise_mean_gev=float(noise_cells.mean()) if len(noise_cells) else 0.0,
        reco_seconds=time.process_time() - start,
    )


def _muon_station_count(block: RawBlock, track_keys: np.ndarray) -> np.ndarray:
    """Number of distinct muon stations hit by each track's particle label."""
    mu = block.muon
    signal = mu["label"] > 0
    keys = block.muon_event[signal].astype(np.int64) * _LABELS + mu["label"][signal]
    station_keys = np.unique(keys * 256 + mu["station"][signal]) // 256
    mu_keys, counts = np.unique(station_keys, return_counts=True)
    return _lookup(mu_keys, counts, track_keys, default=0)


def _cluster_energy(block: RawBlock, det: Detector, track_keys, circle, eta, window: int) -> np.ndarray:
    """Calorimeter energy in a (2w+1)^2 cell window around each track's impact point."""
    n_cells = det.calo_n_eta * det.calo_n_phi
    calo = block.calo
    cell_keys = (block.calo_event.astype(np.int64) * n_cells
                 + calo["ieta"].astype(np.int64) * det.calo_n_phi + calo["iphi"])
    order = np.argsort(cell_keys, kind="stable")
    cell_keys, cell_energy = cell_keys[order], calo["energy"][order].astype(np.float64)

    with np.errstate(invalid="ignore"):
        bend = np.arcsin(det.calo_radius_m / (2.0 * circle.radius))
    phi_calo = circle.phi0 - circle.charge * bend
    reaches = np.isfinite(phi_calo)
    ieta0, iphi0, inside = det.calo_index(eta, np.where(reaches, phi_calo, 0.0))
    events = track_keys // _LABELS

    total = np.zeros(len(track_keys))
    for di in range(-window, window + 1):
        ieta = ieta0 + di
        valid = reaches & inside & (ieta >= 0) & (ieta < det.calo_n_eta)
        for dj in range(-window, window + 1):
            iphi = np.mod(iphi0 + dj, det.calo_n_phi)
            query = events * n_cells + ieta * det.calo_n_phi + iphi
            total += np.where(valid, _lookup(cell_keys, cell_energy, query, default=0.0), 0.0)
    return total


def _lookup(sorted_keys: np.ndarray, values: np.ndarray, query: np.ndarray, default):
    """values[i] where sorted_keys[i] == query, else default (vectorised)."""
    if len(sorted_keys) == 0:
        return np.full(len(query), default, dtype=np.asarray(values).dtype)
    idx = np.clip(np.searchsorted(sorted_keys, query), 0, len(sorted_keys) - 1)
    return np.where(sorted_keys[idx] == query, values[idx], default)
