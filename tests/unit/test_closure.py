"""Simulation <-> reconstruction closure: C++ toy detector hits, Python reconstruction,
compared lepton by lepton with the truth the emulator started from."""

import numpy as np
import pytest

from services.common.formats.raw import read_block
from services.common.reco import reconstruct_block

from ..helpers import read_jsonl, run_emulator

pytestmark = pytest.mark.emulator


def matched(tmp_path, pool, detector, **options):
    run_emulator(pool, tmp_path, events_per_lb=1000, max_blocks=1, truth_sample_every=1, **options)
    reco = reconstruct_block(read_block(tmp_path / "run000001_lb0001.raw"), detector)
    truth = {(t["index"], lep["label"]): lep
             for t in read_jsonl(tmp_path / "truth_events.jsonl") for lep in t["leptons"]}
    pairs = [(truth[(int(r["event"]), int(r["label"]))], r) for r in reco.leptons]
    return truth, pairs


@pytest.fixture(scope="module", params=[1.0, 3.0], ids=["nominal-noise", "3x-noise"])
def closure(request, tmp_path_factory, pool_path, emulator, detector):
    return matched(tmp_path_factory.mktemp("closure"), pool_path, detector, noise_scale=request.param)


def test_reconstruction_efficiency(closure):
    truth, pairs = closure
    assert len(pairs) / len(truth) > 0.99


def test_charge_and_identification_efficiency(closure):
    _, pairs = closure
    assert np.mean([t["charge"] == r["charge"] for t, r in pairs]) > 0.999
    assert np.mean([t["type"] == r["type"] for t, r in pairs]) > 0.999


@pytest.mark.parametrize("flavour, max_bias, max_resolution", [(13, 0.002, 0.012), (11, 0.005, 0.03)])
def test_pt_resolution_and_bias(closure, flavour, max_bias, max_resolution):
    _, pairs = closure
    rel = np.array([r["pt"] / t["pt"] - 1 for t, r in pairs if t["type"] == flavour])
    assert len(rel) > 300
    assert abs(np.median(rel)) < max_bias
    assert np.std(rel) < max_resolution


def test_direction_bias_and_resolution(closure):
    _, pairs = closure
    d_eta = np.array([r["eta"] - t["eta"] for t, r in pairs])
    d_phi = np.array([np.angle(np.exp(1j * (r["phi"] - t["phi"]))) for t, r in pairs])
    assert abs(d_eta.mean()) < 1e-4 and d_eta.std() < 5e-4
    assert abs(d_phi.mean()) < 1e-4 and d_phi.std() < 2e-4


def test_z_peak_from_reconstructed_leptons(closure):
    from services.common.features import best_z_candidates, z_peak
    _, pairs = closure
    reco = np.array([r for _, r in pairs], dtype=pairs[0][1].dtype)
    masses, _ = best_z_candidates(reco, int(reco["event"].max()) + 1)
    mass, width = z_peak(masses)
    assert mass == pytest.approx(91.19, abs=0.6)
    assert 1.0 < width < 3.5
