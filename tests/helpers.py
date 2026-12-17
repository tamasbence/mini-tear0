"""Test helpers: ideal hits from known leptons (pure Python), raw blocks, emulator runs."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np

from services.common.detector import REPO_ROOT, Detector
from services.common.features import feature_names, features_from_vector
from services.common.formats.raw import (
    CALO_DTYPE,
    MUON_DTYPE,
    TRACKER_DTYPE,
    BlockHeader,
    RawEvent,
    decode_block,
    encode_block,
)
from services.common.formats.truth_pool import ELECTRON, MUON

EMULATOR = REPO_ROOT / "build" / "daq_emulator" / "daq-emulator"


def helix_point(pt, eta, phi0, charge, r, b_field):
    """Position where the toy helix crosses transverse radius r (same model as the C++)."""
    radius = pt / (0.3 * b_field)
    phi = phi0 - charge * np.arcsin(r / (2 * radius))
    return r * np.cos(phi), r * np.sin(phi), r * np.sinh(eta)


def lepton_event(det: Detector, leptons: list[dict], event_number: int = 1, calo_extra=()) -> RawEvent:
    """Ideal (no smearing, no noise) hits for the given leptons; labels are 1-based positions."""
    trk, calo, mu = [], [], []
    for label, lep in enumerate(leptons, start=1):
        args = (lep["pt"], lep["eta"], lep["phi"], lep["charge"])
        for layer, r in enumerate(det.tracker_radii_m):
            x, y, z = helix_point(*args, r, det.b_field_t)
            trk.append((layer, label, 0, x, y, z))
        if lep["type"] == MUON:
            for station, r in enumerate(det.muon_station_radii_m):
                x, y, z = helix_point(*args, r, det.b_field_t)
                mu.append((station, label, 0, x, y, z))
        x, y, _ = helix_point(*args, det.calo_radius_m, det.b_field_t)
        ieta, iphi, inside = det.calo_index(lep["eta"], np.arctan2(y, x))
        if inside:
            energy = lep["pt"] * np.cosh(lep["eta"]) if lep["type"] == ELECTRON else det.calo_mip_gev
            calo.append((int(ieta), int(iphi), energy))
    calo.extend(calo_extra)
    calo = sorted(calo)
    return RawEvent(event_number, np.array(trk, TRACKER_DTYPE), np.array(calo, CALO_DTYPE), np.array(mu, MUON_DTYPE))


def lepton(type_, pt, eta, phi, charge) -> dict:
    return {"type": type_, "pt": pt, "eta": eta, "phi": phi, "charge": charge}


def block_bytes(det: Detector, events: list[RawEvent], run: int = 1, lb: int = 1, lbs_in_run: int = 3,
                detector_hash: int | None = None) -> bytes:
    header = BlockHeader(run, lb, len(events), lbs_in_run,
                         det.hash if detector_hash is None else detector_hash, "test")
    return encode_block(header, events)


def make_block(det: Detector, events: list[RawEvent], **kwargs):
    return decode_block(block_bytes(det, events, **kwargs))


def run_emulator(pool: Path, outdir: Path, **options) -> subprocess.CompletedProcess:
    """Runs the C++ emulator; options use the long names with '_' for '-'."""
    outdir.mkdir(parents=True, exist_ok=True)
    args = [str(EMULATOR), "--pool", str(pool), "--detector", str(REPO_ROOT / "formats" / "detector.yaml"),
            "--outdir", str(outdir), "--rate", "0", "--quiet"]
    for key, value in options.items():
        args += [f"--{key.replace('_', '-')}", str(value)]
    return subprocess.run(args, check=True, capture_output=True, text=True)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def synthetic_features(n: int, seed: int = 0, shift: dict[str, float] | None = None) -> list[dict]:
    """Feature dicts of fake 'good' blocks: a fixed base vector plus small noise.

    `shift` adds a constant to every bin of the named feature groups/scalars (a fake fault).
    """
    rng = np.random.default_rng(seed)
    base = np.random.default_rng(12345).uniform(0.5, 2.0, len(feature_names()))
    out = []
    for _ in range(n):
        vec = base * (1 + 0.05 * rng.standard_normal(len(base)))
        feats = features_from_vector(vec)
        for name, delta in (shift or {}).items():
            feats[name] = [v + delta for v in feats[name]] if isinstance(feats[name], list) else feats[name] + delta
        out.append(feats)
    return out
