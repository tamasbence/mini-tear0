"""Every injected fault must leave its expected signature after reconstruction."""

import numpy as np
import pytest

from services.common.features import block_features
from services.common.formats.raw import read_block
from services.common.reco import reconstruct_block

from ..helpers import read_jsonl, run_emulator

pytestmark = pytest.mark.emulator
EVENTS = 1500


def reconstructed(tmp_path, pool, detector, **options):
    run_emulator(pool, tmp_path, events_per_lb=EVENTS, max_blocks=1, seed=5, **options)
    reco = reconstruct_block(read_block(tmp_path / "run000001_lb0001.raw"), detector)
    return reco, block_features(reco), read_jsonl(tmp_path / "truth_faults.jsonl")[0]


@pytest.fixture(scope="module")
def healthy(tmp_path_factory, pool_path, emulator, detector):
    return reconstructed(tmp_path_factory.mktemp("healthy"), pool_path, detector)


def faulty(tmp_path, pool, detector, fault):
    reco, features, truth = reconstructed(tmp_path, pool, detector, fault_prob=1, faults=fault)
    assert truth["fault"] == fault
    return reco, features, truth["params"]


def test_healthy_block_has_no_fault(healthy):
    assert healthy[2]["fault"] == "none"


def test_dead_region_removes_leptons_inside_the_window(healthy, tmp_path, pool_path, detector):
    reco, _, p = faulty(tmp_path, pool_path, detector, "dead_region")
    lep = reco.leptons
    in_window = ((lep["eta"] >= p["eta_min"]) & (lep["eta"] < p["eta_max"])
                 & (np.mod(lep["phi"] - p["phi_min"], 2 * np.pi) < p["phi_width"]))
    assert in_window.sum() == 0
    healthy_lep = healthy[0].leptons
    healthy_in_window = ((healthy_lep["eta"] >= p["eta_min"]) & (healthy_lep["eta"] < p["eta_max"])
                         & (np.mod(healthy_lep["phi"] - p["phi_min"], 2 * np.pi) < p["phi_width"]))
    assert healthy_in_window.sum() > 10  # the window is populated in a good block
    assert len(lep) < len(healthy_lep)


def test_calo_scale_shifts_the_z_peak_by_delta(healthy, tmp_path, pool_path, detector):
    _, features, p = faulty(tmp_path, pool_path, detector, "calo_scale")
    shift = features["zee_mass"] / healthy[1]["zee_mass"] - 1
    assert shift == pytest.approx(p["delta"], abs=0.005)
    # muons do not use the calorimeter energy
    assert features["zmm_mass"] == pytest.approx(healthy[1]["zmm_mass"], abs=0.3)
    noise_shift = features["calo_noise_mean_gev"] / healthy[1]["calo_noise_mean_gev"] - 1
    assert noise_shift == pytest.approx(p["delta"], abs=0.01)


def test_noise_burst_adds_hits_and_cells(healthy, tmp_path, pool_path, detector):
    reco, features, p = faulty(tmp_path, pool_path, detector, "noise_burst")
    expected = 1 + p["fraction"] * (p["multiplier"] - 1)
    ratio = features["noise_tracker_hits_per_event"] / healthy[1]["noise_tracker_hits_per_event"]
    assert ratio == pytest.approx(expected, rel=0.1)
    assert features["calo_cells_per_event"] > 1.3 * healthy[1]["calo_cells_per_event"]
    assert len(reco.leptons) == pytest.approx(len(healthy[0].leptons), rel=0.01)  # labels make reco immune


def test_misalignment_biases_track_curvature(healthy, tmp_path, pool_path, detector):
    # A layer rotated in r-phi shifts q/pT by a constant: mu+ and mu- move in opposite
    # directions, so the charge-averaged curvature leaves zero.
    _, features, p = faulty(tmp_path, pool_path, detector, "misalignment")
    bias = features["mu_mean_q_over_pt"] - healthy[1]["mu_mean_q_over_pt"]
    assert abs(bias) > 3e-4
    assert np.sign(bias) == np.sign(p["shift_m"])
    assert abs(healthy[1]["mu_mean_q_over_pt"]) < 3e-4
