import awkward as ak
import numpy as np
import pytest

from data_fetch import fetch
from data_fetch.convert import mev_scale, select_leptons, to_records
from data_fetch.synthetic import Z_MASS, generate_events
from services.common.formats.truth_pool import decode_pool, encode_pool


def open_data_like(**overrides):
    """A tiny awkward array with the Open Data branch names (GeV)."""
    data = {
        "lep_pt": [[40.0, 30.0], [50.0, 20.0, 10.0, 9.0, 8.0], [25.0], [12.0, 60.0], [30.0, 30.0]],
        "lep_eta": [[0.1, -0.2], [0.5, 1.0, -1.0, 2.0, 0.0], [0.3], [0.2, 0.4], [0.1, 2.7]],
        "lep_phi": [[1.0, -1.0], [0.1, 0.2, 0.3, 0.4, 0.5], [0.0], [2.0, -2.0], [0.0, 1.0]],
        "lep_e": [[41.0, 31.0], [55.0, 31.0, 15.0, 34.0, 8.0], [26.0], [12.5, 65.0], [31.0, 230.0]],
        "lep_type": [[11, 11], [13, 13, 11, 11, 13], [11], [13, 13], [11, 11]],
        "lep_charge": [[1, -1], [1, -1, 1, -1, 1], [1], [-1, 1], [1, -1]],
        "eventNumber": [100, 101, 102, 103, 104],
        "runNumber": [1, 1, 1, 2, 2],
        "met": [10.0, 20.0, 30.0, 40.0, 50.0],
    }
    data.update(overrides)
    return ak.Array(data)


def test_preselection_needs_two_leptons_in_acceptance():
    keep, leptons = select_leptons(open_data_like())
    # event 2 has one lepton; event 4 loses its |eta| = 2.7 lepton
    assert list(keep) == [True, True, False, True, False]
    assert len(leptons) == 3


def test_records_are_capped_at_four_leptons_sorted_by_pt():
    records = to_records(open_data_like())
    assert list(records["event_number"]) == [100, 101, 103]
    assert list(records["n_lep"]) == [2, 4, 2]
    np.testing.assert_allclose(records["leptons"]["pt"][1], [50, 20, 10, 9])
    np.testing.assert_allclose(records["leptons"]["pt"][2], [60, 12, 0, 0])  # re-sorted by pT
    assert list(records["leptons"]["type"][2][:2]) == [13, 13]
    assert list(records["leptons"]["charge"][2][:2]) == [1, -1]
    np.testing.assert_allclose(records["met"], [10, 20, 40])
    assert list(records["run_number"]) == [1, 1, 2]


def test_overlapping_softer_lepton_is_removed():
    arrays = open_data_like(
        lep_pt=[[40.0, 30.0, 10.0]], lep_eta=[[0.5, -1.0, 0.55]], lep_phi=[[3.1, 0.0, -3.13]],
        lep_e=[[45.0, 46.0, 11.0]], lep_type=[[13, 13, 11]], lep_charge=[[1, -1, 1]],
        eventNumber=[1], runNumber=[1], met=[1.0])
    # the 10 GeV "electron" sits on top of the 40 GeV muon (delta R ~ 0.06 across the phi wrap)
    records = to_records(arrays)
    assert records["n_lep"][0] == 2
    assert list(records["leptons"]["type"][0][:2]) == [13, 13]


def test_overlap_removal_needs_both_close_in_eta_and_phi():
    from data_fetch.convert import overlaps_harder_lepton
    leptons = ak.Array([[{"pt": 50.0, "eta": 0.0, "phi": 0.0}, {"pt": 20.0, "eta": 0.0, "phi": 0.5},
                         {"pt": 10.0, "eta": 0.1, "phi": 0.05}, {"pt": 5.0, "eta": 0.0, "phi": 0.55}], []])
    assert overlaps_harder_lepton(leptons).tolist() == [[False, False, True, True], []]


def test_mev_inputs_are_converted_to_gev():
    arrays = open_data_like()
    mev = open_data_like(lep_pt=arrays["lep_pt"] * 1000, lep_e=arrays["lep_e"] * 1000, met=arrays["met"] * 1000)
    assert mev_scale(mev["lep_pt"]) == pytest.approx(1e-3)
    np.testing.assert_allclose(to_records(mev)["leptons"]["pt"], to_records(arrays)["leptons"]["pt"], rtol=1e-6)
    np.testing.assert_allclose(to_records(mev)["met"], to_records(arrays)["met"], rtol=1e-6)


def test_missing_optional_branches_are_tolerated():
    arrays = open_data_like()
    minimal = ak.zip({k: arrays[k] for k in arrays.fields if k.startswith("lep_")}, depth_limit=1)
    records = to_records(minimal)
    assert list(records["event_number"]) == [0, 1, 2]
    assert list(records["run_number"]) == [0, 0, 0]


def test_records_round_trip_through_the_binary_pool():
    records = to_records(open_data_like())
    np.testing.assert_array_equal(decode_pool(encode_pool(records)), records)


def test_synthetic_events_have_a_z_peak_and_are_deterministic():
    events = generate_events(4000, seed=3)
    assert len(events) == 4000
    np.testing.assert_array_equal(events, generate_events(4000, seed=3))
    lep = events["leptons"]
    assert np.all(np.abs(lep["eta"][:, :2]) < 2.5) and np.all(lep["pt"][:, :2] > 7)
    assert np.all(lep["pt"][:, 0] >= lep["pt"][:, 1])
    assert np.all(lep["charge"][:, 0] == -lep["charge"][:, 1])
    assert np.all(lep["type"][:, 0] == lep["type"][:, 1])
    p = [lep[k][:, :2].astype(float) for k in ("pt", "eta", "phi", "e")]
    px = (p[0] * np.cos(p[2])).sum(1)
    py = (p[0] * np.sin(p[2])).sum(1)
    pz = (p[0] * np.sinh(p[1])).sum(1)
    mass = np.sqrt(p[3].sum(1) ** 2 - px**2 - py**2 - pz**2)
    assert np.median(mass) == pytest.approx(Z_MASS, abs=1.0)


def test_select_files_respects_size_cap():
    sizes = {"a": 200e6, "b": 200e6, "c": 50e6}
    assert fetch.select_files(list(sizes), 300, sizes) == ["a"]
    assert fetch.select_files(list(sizes), 420, sizes) == ["a", "b"]
    assert fetch.select_files(list(sizes), 500, sizes) == ["a", "b", "c"]
    assert fetch.select_files(["big"], 10, {"big": 1e9}) == ["big"]  # always at least one


def test_parquet_output_matches_the_pool(tmp_path):
    import pyarrow.parquet as pq
    records = to_records(open_data_like())
    fetch.write_parquet(records, tmp_path / "events.parquet")
    table = pq.read_table(tmp_path / "events.parquet").to_pydict()
    assert table["event_number"] == [100, 101, 103]
    assert table["lep_pt"][1] == pytest.approx([50, 20, 10, 9])
    assert len(table["lep_type"][0]) == 2


def test_synthetic_cli_writes_pool_and_parquet(tmp_path):
    fetch.main(["--synthetic", "500", "--out", str(tmp_path)])
    assert len(decode_pool((tmp_path / "events.npy").read_bytes())) == 500
    assert (tmp_path / "events.parquet").exists()
