"""Toy detector model loaded from formats/detector.yaml (shared with the C++ emulator)."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DETECTOR_PATH = REPO_ROOT / "formats" / "detector.yaml"


def fnv1a64(data: bytes) -> int:
    """FNV-1a 64-bit hash; same algorithm as daq_emulator/src/config.cpp."""
    h = 0xCBF29CE484222325
    for byte in data:
        h ^= byte
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


@dataclass(frozen=True)
class Detector:
    b_field_t: float
    tracker_radii_m: tuple[float, ...]
    tracker_eta_max: float
    tracker_sigma_rphi_m: float
    tracker_sigma_z_m: float
    calo_radius_m: float
    calo_eta_max: float
    calo_n_eta: int
    calo_n_phi: int
    calo_lateral_sigma: float
    calo_stochastic: float
    calo_constant: float
    calo_mip_gev: float
    muon_station_radii_m: tuple[float, ...]
    muon_sigma_m: float
    noise_tracker_hits: int
    noise_calo_cells: int
    noise_calo_mean_gev: float
    hash: int

    @classmethod
    def from_bytes(cls, raw: bytes) -> Detector:
        cfg = yaml.safe_load(raw.decode())
        fields = {name: cfg[name] for name in cls.__dataclass_fields__ if name != "hash"}
        fields["tracker_radii_m"] = tuple(float(r) for r in fields["tracker_radii_m"])
        fields["muon_station_radii_m"] = tuple(float(r) for r in fields["muon_station_radii_m"])
        return cls(**fields, hash=fnv1a64(raw))

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> Detector:
        path = path or os.environ.get("DETECTOR_CONFIG") or DEFAULT_DETECTOR_PATH
        return cls.from_bytes(Path(path).read_bytes())

    @property
    def calo_deta(self) -> float:
        return 2.0 * self.calo_eta_max / self.calo_n_eta

    @property
    def calo_dphi(self) -> float:
        return 2.0 * math.pi / self.calo_n_phi

    def calo_cell_eta(self, ieta):
        return -self.calo_eta_max + (np.asarray(ieta) + 0.5) * self.calo_deta

    def calo_cell_phi(self, iphi):
        return (np.asarray(iphi) + 0.5) * self.calo_dphi

    def calo_index(self, eta, phi) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Vectorised cell index; returns (ieta, iphi, inside_acceptance)."""
        eta = np.asarray(eta, dtype=float)
        phi = np.mod(np.asarray(phi, dtype=float), 2.0 * math.pi)
        inside = np.abs(eta) < self.calo_eta_max  # False for NaN too
        eta = np.where(inside, eta, 0.0)
        phi = np.where(np.isfinite(phi), phi, 0.0)
        ieta = np.clip(np.floor((eta + self.calo_eta_max) / self.calo_deta), 0, self.calo_n_eta - 1)
        iphi = np.clip(np.floor(phi / self.calo_dphi), 0, self.calo_n_phi - 1)
        return ieta.astype(np.int64), iphi.astype(np.int64), inside
