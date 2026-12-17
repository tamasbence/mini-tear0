import numpy as np
import pytest

from services.common.formats.raw import RawEvent
from services.common.reco import reconstruct_block
from services.common.reco.reconstruct import RecoConfig

from ..helpers import lepton, lepton_event, make_block

E, MU = 11, 13


def test_ideal_electron_and_muon_are_reconstructed(detector):
    leptons = [lepton(E, 45.0, 0.4, 1.0, -1), lepton(MU, 38.0, -1.3, -2.2, 1)]
    reco = reconstruct_block(make_block(detector, [lepton_event(detector, leptons)]), detector)
    assert len(reco.leptons) == 2
    e, mu = reco.leptons
    assert (e["type"], e["charge"], e["label"], e["event"]) == (E, -1, 1, 0)
    assert (mu["type"], mu["charge"], mu["label"]) == (MU, 1, 2)
    assert e["pt"] == pytest.approx(45.0, rel=1e-4)  # electron pT from the calorimeter energy
    assert mu["pt"] == pytest.approx(38.0, rel=1e-4)  # muon pT from the track
    assert e["eta"] == pytest.approx(0.4, abs=1e-5)
    assert mu["phi"] == pytest.approx(-2.2, abs=1e-5)
    assert mu["e"] == pytest.approx(38.0 * np.cosh(-1.3), rel=1e-4)
    assert e["n_hits"] == 10


def test_events_are_kept_apart(detector):
    events = [lepton_event(detector, [lepton(MU, 20.0 + i, 0.0, 0.1 * i, 1)], i) for i in range(5)]
    reco = reconstruct_block(make_block(detector, events), detector)
    assert list(reco.leptons["event"]) == [0, 1, 2, 3, 4]
    np.testing.assert_allclose(reco.leptons["pt"], [20, 21, 22, 23, 24], rtol=1e-4)
    assert len(reco.per_event()) == 5 and reco.per_event()[3][0]["pt"] == pytest.approx(23, rel=1e-4)


def test_track_without_calorimeter_energy_or_muon_hits_is_dropped(detector):
    ev = lepton_event(detector, [lepton(E, 30.0, 0.0, 0.0, 1)])
    ev.calo = ev.calo[:0]
    assert len(reconstruct_block(make_block(detector, [ev]), detector).leptons) == 0


def test_too_few_hits_means_no_track(detector):
    ev = lepton_event(detector, [lepton(MU, 30.0, 0.0, 0.0, 1)])
    ev.tracker = ev.tracker[:2]
    reco = reconstruct_block(make_block(detector, [ev]), detector)
    assert len(reco.leptons) == 0 and reco.n_tracks == 0


def test_one_muon_station_is_not_enough_for_muon_id(detector):
    ev = lepton_event(detector, [lepton(MU, 30.0, 0.0, 0.0, 1)])
    ev.muon = ev.muon[:1]
    assert len(reconstruct_block(make_block(detector, [ev]), detector).leptons) == 0
    assert len(reconstruct_block(make_block(detector, [ev]), detector,
                                 RecoConfig(min_muon_stations=1)).leptons) == 1


def test_noise_hits_and_cells_are_counted_not_reconstructed(detector):
    ev = lepton_event(detector, [lepton(MU, 30.0, 0.0, 0.0, 1)], calo_extra=[(5, 5, 0.05), (90, 3, 0.15)])
    noise = np.zeros(50, dtype=ev.tracker.dtype)
    noise["x"], noise["y"], noise["z"] = 0.5, 0.0, 0.1
    ev.tracker = np.concatenate([ev.tracker, noise])
    reco = reconstruct_block(make_block(detector, [ev]), detector)
    assert len(reco.leptons) == 1
    assert reco.noise_tracker_hits == 50
    assert reco.calo_cells == 3  # MIP + 2 noise cells
    assert reco.calo_noise_mean_gev == pytest.approx((0.05 + 0.15 + detector.calo_mip_gev) / 3)


def test_cluster_window_collects_neighbour_cells(detector):
    ev = lepton_event(detector, [lepton(E, 40.0, 0.0, 0.5, 1)])
    centre = ev.calo[0]
    neighbours = [(centre["ieta"] + 1, centre["iphi"], 2.0), (centre["ieta"], (centre["iphi"] - 1) % 128, 3.0),
                  (centre["ieta"] + 3, centre["iphi"], 100.0)]  # last one is outside the 3x3 window
    ev = lepton_event(detector, [lepton(E, 40.0, 0.0, 0.5, 1)], calo_extra=neighbours)
    e = reconstruct_block(make_block(detector, [ev]), detector).leptons[0]
    assert e["e"] == pytest.approx(40.0 + 5.0, rel=1e-4)


def test_empty_block(detector):
    reco = reconstruct_block(make_block(detector, [RawEvent.empty(), RawEvent.empty()]), detector)
    assert len(reco.leptons) == 0 and reco.n_events == 2 and reco.calo_noise_mean_gev == 0.0
