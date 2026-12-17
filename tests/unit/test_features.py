import json

import numpy as np
import pytest

from services.common import features as F
from services.common.reco import RECO_DTYPE
from services.common.reco.reconstruct import RecoResult


def leptons(rows):
    """rows: (event, type, charge, pt, eta, phi); E = pT cosh(eta)."""
    arr = np.zeros(len(rows), RECO_DTYPE)
    for i, (ev, typ, q, pt, eta, phi) in enumerate(rows):
        arr[i] = (ev, i + 1, typ, q, 10, pt, eta, phi, pt * np.cosh(eta))
    return arr


def back_to_back(event, typ, pt, eta=0.0):
    """Two opposite-charge leptons with mass 2 pT at eta = 0."""
    return [(event, typ, 1, pt, eta, 0.5), (event, typ, -1, pt, -eta, 0.5 - np.pi)]


def reco_result(rows, n_events, **kwargs):
    defaults = dict(n_tracks=len(rows), noise_tracker_hits=700 * n_events, calo_cells=1000 * n_events,
                    calo_noise_mean_gev=0.05, reco_seconds=0.1)
    return RecoResult(leptons(rows), n_events, **(defaults | kwargs))


def test_pair_mass_of_back_to_back_leptons():
    masses, flavour = F.best_z_candidates(leptons(back_to_back(0, 11, 45.0)), 1)
    assert masses[0] == pytest.approx(90.0, rel=1e-5)
    assert flavour[0] == 11


def test_best_pair_is_sfos_closest_to_the_z():
    rows = [(0, 13, 1, 45.6, 0.0, 0.0), (0, 13, -1, 45.6, 0.0, np.pi),   # mumu at 91.2
            (0, 11, 1, 30.0, 0.0, 1.0), (0, 11, 1, 30.0, 0.0, 1.0 + np.pi)]  # same-sign ee: ignored
    masses, flavour = F.best_z_candidates(leptons(rows), 2)
    assert masses[0] == pytest.approx(91.2, rel=1e-4) and flavour[0] == 13
    assert np.isnan(masses[1]) and flavour[1] == 0  # event without leptons


def test_events_without_sfos_pair_have_no_mass():
    rows = [(0, 11, 1, 40.0, 0.0, 0.0), (0, 13, -1, 40.0, 0.0, np.pi)]  # e mu
    masses, _ = F.best_z_candidates(leptons(rows), 1)
    assert np.isnan(masses[0])


def test_z_peak_follows_a_shifted_peak_and_needs_entries():
    rng = np.random.default_rng(0)
    base = rng.normal(91.19, 2.5, 3000)
    background = rng.uniform(70, 110, 600)
    mass, width = F.z_peak(np.concatenate([base, background]))
    shifted, _ = F.z_peak(np.concatenate([base * 1.02, background]))
    assert mass == pytest.approx(91.19, abs=0.2)
    assert 1.5 < width < 3.5
    assert shifted / mass - 1 == pytest.approx(0.02, abs=0.004)
    assert np.isnan(F.z_peak(np.array([91.0] * 5))[0])


def test_block_features_are_normalised_per_event():
    rows = back_to_back(0, 11, 45.6) + back_to_back(1, 13, 45.6) + back_to_back(2, 13, 20.0)
    feats = F.block_features(reco_result(rows, n_events=4))
    assert feats["electrons_per_event"] == pytest.approx(0.5)
    assert feats["muons_per_event"] == pytest.approx(1.0)
    assert sum(feats["occ_e"]) == pytest.approx(0.5)
    assert sum(feats["occ_mu"]) == pytest.approx(1.0)
    assert sum(feats["multiplicity"]) == pytest.approx(1.0)
    assert feats["multiplicity"][0] == pytest.approx(0.25) and feats["multiplicity"][2] == pytest.approx(0.75)
    assert sum(feats["mll"]) == pytest.approx(0.5)  # the 40 GeV pair is outside 70-110
    assert feats["noise_tracker_hits_per_event"] == 700
    assert feats["calo_cells_per_event"] == 1000
    assert feats["hits_per_track"] == 10
    assert feats["mu_mean_q_over_pt"] == pytest.approx(0.0)


def test_pt_histogram_folds_overflow_into_the_edges():
    rows = [(0, 11, 1, 1.0, 0.0, 0.0), (0, 11, -1, 1000.0, 0.0, 1.0)]
    feats = F.block_features(reco_result(rows, n_events=1))
    assert feats["pt_e"][0] == 1.0 and feats["pt_e"][-1] == 1.0


def test_too_few_z_candidates_give_none_and_valid_json():
    feats = F.block_features(reco_result(back_to_back(0, 11, 45.0), n_events=1))
    assert feats["zee_mass"] is None and feats["zmm_mass"] is None
    json.dumps(feats, allow_nan=False)


def test_empty_block_features():
    feats = F.block_features(reco_result([], n_events=0))
    assert feats["electrons_per_event"] == 0.0 and feats["mu_mean_q_over_pt"] is None


def test_feature_vector_layout_matches_names_and_groups():
    feats = F.block_features(reco_result(back_to_back(0, 13, 45.6), n_events=1))
    vec = F.feature_vector(feats)
    names = F.feature_names()
    assert len(vec) == len(names) == sum(F.HISTOGRAMS.values()) + len(F.SCALARS)
    groups = F.feature_groups()
    assert names[groups["mll"]][0] == "mll[0]"
    assert vec[groups["muons_per_event"]][0] == 2.0
    assert np.isnan(vec[groups["zee_mass"]][0])


def test_features_from_vector_inverts_feature_vector():
    feats = F.block_features(reco_result(back_to_back(0, 13, 45.6) + back_to_back(1, 11, 30), n_events=2))
    assert F.features_from_vector(F.feature_vector(feats)) == feats


def test_mean_features_is_bin_by_bin_mean():
    a = F.block_features(reco_result(back_to_back(0, 13, 45.6), n_events=1))
    b = F.block_features(reco_result(back_to_back(0, 13, 45.6) + back_to_back(1, 13, 45.6), n_events=4))
    mean = F.mean_features([a, b])
    assert mean["muons_per_event"] == pytest.approx((2.0 + 1.0) / 2)
    assert len(mean["occ_mu"]) == len(a["occ_mu"])
