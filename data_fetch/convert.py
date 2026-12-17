"""Convert Open Data lepton arrays (awkward) into truth-pool records."""

from __future__ import annotations

import awkward as ak
import numpy as np

from services.common.formats.truth_pool import ELECTRON, MAX_LEPTONS, MUON, empty_records

LEPTON_BRANCHES = ("lep_pt", "lep_eta", "lep_phi", "lep_e", "lep_type", "lep_charge")
OPTIONAL_BRANCHES = ("runNumber", "eventNumber", "met")
LEPTON_FIELDS = ("pt", "eta", "phi", "e", "type", "charge")
ETA_MAX = 2.5
MIN_LEPTONS = 2
OVERLAP_DR = 0.2  # the education release has no overlap removal: one object can be both e and mu
MEV_THRESHOLD = 1000.0  # a median lepton pT above this means the file is in MeV


def mev_scale(lep_pt: ak.Array) -> float:
    """1/1000 for MeV files (older releases), 1 for GeV (2025 education release)."""
    flat = ak.to_numpy(ak.flatten(lep_pt))
    return 1e-3 if len(flat) and np.median(flat) > MEV_THRESHOLD else 1.0


def select_leptons(arrays: ak.Array, scale: float = 1.0) -> tuple[np.ndarray, ak.Array]:
    """Electrons/muons with |eta| < 2.5, leading 4 by pT.

    Returns (event mask: >= 2 selected leptons, selected leptons of those events).
    """
    leptons = ak.zip({
        "pt": arrays["lep_pt"] * scale,
        "eta": arrays["lep_eta"],
        "phi": arrays["lep_phi"],
        "e": arrays["lep_e"] * scale,
        "type": arrays["lep_type"],
        "charge": arrays["lep_charge"],
    })
    # Field access by key: `leptons.type` would be awkward's array-type property.
    good = (np.abs(leptons["eta"]) < ETA_MAX) & ((leptons["type"] == ELECTRON) | (leptons["type"] == MUON))
    leptons = leptons[good]
    leptons = leptons[ak.argsort(leptons["pt"], ascending=False)]
    leptons = leptons[~overlaps_harder_lepton(leptons)][:, :MAX_LEPTONS]
    keep = ak.to_numpy(ak.num(leptons) >= MIN_LEPTONS)
    return keep, leptons[keep]


def overlaps_harder_lepton(leptons: ak.Array, max_dr: float = OVERLAP_DR) -> ak.Array:
    """Per lepton (sorted by decreasing pT): True if a harder lepton lies within delta R < max_dr."""
    first, second = ak.unzip(ak.argcombinations(leptons, 2))  # first is the harder one
    d_eta = leptons["eta"][first] - leptons["eta"][second]
    d_phi = (leptons["phi"][first] - leptons["phi"][second] + np.pi) % (2 * np.pi) - np.pi
    close_partner = second[np.hypot(d_eta, d_phi) < max_dr]
    index = ak.local_index(leptons)
    n_max = int(ak.max(ak.num(leptons))) if len(leptons) else 0
    overlapped = index < 0  # all False, same jagged structure
    for k in range(n_max):
        overlapped = overlapped | ((index == k) & ak.any(close_partner == k, axis=1))
    return overlapped


def to_records(arrays: ak.Array) -> np.ndarray:
    """Awkward arrays with the Open Data branch names -> truth-pool records."""
    scale = mev_scale(arrays["lep_pt"])
    keep, leptons = select_leptons(arrays, scale)
    n = len(leptons)
    records = empty_records(n)
    fields = arrays.fields
    records["event_number"] = ak.to_numpy(arrays["eventNumber"])[keep] if "eventNumber" in fields else np.arange(n)
    if "runNumber" in fields:
        records["run_number"] = ak.to_numpy(arrays["runNumber"])[keep]
    if "met" in fields:
        records["met"] = ak.to_numpy(arrays["met"])[keep] * scale
    records["n_lep"] = ak.to_numpy(ak.num(leptons))
    for name in LEPTON_FIELDS:
        padded = ak.fill_none(ak.pad_none(leptons[name], MAX_LEPTONS, clip=True), 0)
        records["leptons"][name] = ak.to_numpy(padded)
    return records
