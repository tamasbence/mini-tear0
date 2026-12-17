"""Synthetic Z -> ee / mumu truth events for tests and offline use (no download needed).

Not physics-grade: Breit-Wigner Z mass, exponential Z pT, flat rapidity, isotropic decay,
plus a fraction of non-resonant dilepton events for a continuum under the peak.
"""

from __future__ import annotations

import numpy as np

from services.common.formats.truth_pool import ELECTRON, MUON, empty_records

Z_MASS, Z_WIDTH = 91.1876, 2.4952
ETA_MAX, PT_MIN = 2.5, 7.0


def generate_events(n: int, seed: int = 1, continuum_fraction: float = 0.2) -> np.ndarray:
    rng = np.random.default_rng(seed)
    chunks, total = [], 0
    while total < n:
        batch = _generate_batch(rng, 2 * (n - total) + 100, continuum_fraction)
        chunks.append(batch)
        total += len(batch)
    records = np.concatenate(chunks)[:n]
    records["event_number"] = np.arange(1, n + 1)
    records["run_number"] = 1
    return records


def _generate_batch(rng: np.random.Generator, n: int, continuum_fraction: float) -> np.ndarray:
    resonant = rng.random(n) >= continuum_fraction
    mass = np.where(resonant, Z_MASS + 0.5 * Z_WIDTH * np.tan(np.pi * (rng.random(n) - 0.5)),
                    rng.uniform(20.0, 200.0, n))
    mass = np.clip(mass, 15.0, 300.0)
    z_pt = rng.exponential(10.0, n)
    z_phi = rng.uniform(-np.pi, np.pi, n)
    z_y = rng.uniform(-2.0, 2.0, n)
    mt = np.sqrt(mass**2 + z_pt**2)
    z_p4 = np.stack([mt * np.cosh(z_y), z_pt * np.cos(z_phi), z_pt * np.sin(z_phi), mt * np.sinh(z_y)], 1)

    # Isotropic decay in the Z rest frame, then boost to the lab.
    cos_t = rng.uniform(-1, 1, n)
    phi = rng.uniform(-np.pi, np.pi, n)
    sin_t = np.sqrt(1 - cos_t**2)
    p = mass / 2
    rest = np.stack([p, p * sin_t * np.cos(phi), p * sin_t * np.sin(phi), p * cos_t], 1)
    l1, l2 = _boost(rest, z_p4), _boost(rest * np.array([1, -1, -1, -1]), z_p4)

    flavour = np.where(rng.random(n) < 0.5, ELECTRON, MUON)
    charge = np.where(rng.random(n) < 0.5, 1, -1)
    a = (*_kinematics(l1), charge)  # (pt, eta, phi, e, charge)
    b = (*_kinematics(l2), -charge)
    accepted = (np.abs(a[1]) < ETA_MAX) & (np.abs(b[1]) < ETA_MAX) & (a[0] > PT_MIN) & (b[0] > PT_MIN)

    swap = a[0] < b[0]  # leading lepton goes into slot 0
    lead = [np.where(swap, y, x)[accepted] for x, y in zip(a, b, strict=True)]
    sub = [np.where(swap, x, y)[accepted] for x, y in zip(a, b, strict=True)]

    records = empty_records(int(accepted.sum()))
    records["n_lep"] = 2
    lep = records["leptons"]
    for slot, values in enumerate((lead, sub)):
        for name, v in zip(("pt", "eta", "phi", "e", "charge"), values, strict=True):
            lep[name][:, slot] = v
        lep["type"][:, slot] = flavour[accepted]
    return records


def _boost(p4: np.ndarray, frame: np.ndarray) -> np.ndarray:
    """Boost four-vectors p4 from the rest frame of `frame` to the lab."""
    m = np.sqrt(np.maximum(frame[:, 0] ** 2 - np.sum(frame[:, 1:] ** 2, 1), 1e-12))
    beta = frame[:, 1:] / frame[:, :1]
    gamma = frame[:, 0] / m
    bp = np.sum(beta * p4[:, 1:], 1)
    b2 = np.sum(beta**2, 1)
    coef = np.where(b2 > 0, (gamma - 1) * bp / np.maximum(b2, 1e-300), 0.0)
    e = gamma * (p4[:, 0] + bp)
    vec = p4[:, 1:] + (coef + gamma * p4[:, 0])[:, None] * beta
    return np.concatenate([e[:, None], vec], 1)


def _kinematics(p4: np.ndarray):
    pt = np.hypot(p4[:, 1], p4[:, 2])
    eta = np.arcsinh(p4[:, 3] / np.maximum(pt, 1e-9))
    phi = np.arctan2(p4[:, 2], p4[:, 1])
    return pt, eta, phi, p4[:, 0]
