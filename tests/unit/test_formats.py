import numpy as np
import pytest

from services.common.detector import DEFAULT_DETECTOR_PATH, Detector, fnv1a64
from services.common.formats import raw, truth_pool
from services.common.formats.raw import RawEvent, RawFormatError

from ..helpers import block_bytes, lepton, lepton_event

# ---------------------------------------------------------------- detector

def test_fnv1a64_reference_vectors_match_the_cpp_implementation():
    assert fnv1a64(b"") == 0xCBF29CE484222325
    assert fnv1a64(b"a") == 0xAF63DC4C8601EC8C
    assert fnv1a64(b"foobar") == 0x85944171F73967E8


def test_detector_loads_repository_config(detector):
    assert detector.b_field_t == 2.0
    assert len(detector.tracker_radii_m) == 10
    assert detector.hash == fnv1a64(DEFAULT_DETECTOR_PATH.read_bytes())
    assert detector.calo_deta == pytest.approx(0.05)


def test_detector_hash_changes_with_any_byte():
    text = DEFAULT_DETECTOR_PATH.read_bytes()
    assert Detector.from_bytes(text).hash != Detector.from_bytes(text + b"\n").hash


def test_detector_from_env(monkeypatch, tmp_path):
    custom = tmp_path / "det.yaml"
    custom.write_bytes(DEFAULT_DETECTOR_PATH.read_bytes().replace(b"b_field_t: 2.0", b"b_field_t: 4.0"))
    monkeypatch.setenv("DETECTOR_CONFIG", str(custom))
    assert Detector.load().b_field_t == 4.0


def test_calo_index_round_trips_cell_centres(detector):
    ieta = np.array([0, 37, 99])
    iphi = np.array([0, 64, 127])
    got_eta, got_phi, inside = detector.calo_index(detector.calo_cell_eta(ieta), detector.calo_cell_phi(iphi))
    assert list(got_eta) == list(ieta) and list(got_phi) == list(iphi) and inside.all()
    _, phi_wrapped, _ = detector.calo_index(0.0, -0.01)
    assert phi_wrapped == detector.calo_n_phi - 1
    assert not detector.calo_index(2.6, 0.0)[2]


# ---------------------------------------------------------------- truth pool

def _records():
    r = truth_pool.empty_records(3)
    r["event_number"] = [10, 11, 12]
    r["run_number"] = 284500
    r["n_lep"] = [2, 3, 4]
    r["met"] = [1.5, 2.5, 3.5]
    r["leptons"]["pt"] = [[40, 30, 0, 0], [50, 20, 10, 0], [60, 50, 40, 30]]
    r["leptons"]["type"] = [[11, 11, 0, 0], [13, 13, 11, 0], [11, 13, 11, 13]]
    r["leptons"]["charge"] = [[1, -1, 0, 0], [1, -1, 1, 0], [1, -1, 1, -1]]
    return r


def test_truth_pool_layout_and_round_trip(tmp_path):
    records = _records()
    data = truth_pool.encode_pool(records)
    assert len(data) == 384 + 3 * 100
    assert data[:8] == b"\x93NUMPY\x01\x00"
    path = tmp_path / "events.npy"
    truth_pool.write_pool(path, records)
    back = truth_pool.read_pool(path)
    np.testing.assert_array_equal(np.load(path), back)  # a plain .npy file
    np.testing.assert_array_equal(back["leptons"]["pt"], records["leptons"]["pt"])
    np.testing.assert_array_equal(back["event_number"], records["event_number"])
    assert not (tmp_path / "events.npy.tmp").exists()


@pytest.mark.parametrize("mutate", [
    lambda d: b"XXXXXXXX" + d[8:],          # magic
    lambda d: d[:-1],                       # truncated
    lambda d: d[:10],                       # no header
    lambda d: d[:6] + b"\x09" + d[7:],      # version
    lambda d: d.replace(b"'<f4'", b"'<i4'", 1),  # record layout
    lambda d: d + b"\x00",                  # trailing data
])
def test_truth_pool_rejects_corrupt_files(mutate):
    with pytest.raises(ValueError):
        truth_pool.decode_pool(mutate(truth_pool.encode_pool(_records())))


def test_truth_pool_rejects_too_many_leptons():
    r = _records()
    r["n_lep"][0] = 5
    with pytest.raises(ValueError):
        truth_pool.encode_pool(r)


# ---------------------------------------------------------------- raw blocks

def _events(detector):
    return [lepton_event(detector, [lepton(11, 40, 0.3, 1.0, -1), lepton(13, 35, -1.0, -2.0, 1)], 5),
            RawEvent.empty(6)]


def test_raw_block_round_trip(detector):
    events = _events(detector)
    block = raw.decode_block(block_bytes(detector, events, run=42, lb=7, lbs_in_run=20))
    assert block.header == raw.BlockHeader(42, 7, 2, 20, detector.hash, "test")
    assert list(block.event_numbers) == [5, 6]
    assert len(block.tracker) == 20 and set(block.tracker_event) == {0}
    assert len(block.muon) == 3
    np.testing.assert_array_equal(block.calo, events[0].calo)
    assert block.tracker["label"].max() == 2


def test_raw_header_layout(detector):
    data = block_bytes(detector, [RawEvent.empty()], run=3, lb=2)
    assert data[:8] == b"T0RAW001"
    assert int.from_bytes(data[12:16], "little") == 3
    assert int.from_bytes(data[32:40], "little") == detector.hash
    assert data[-16:-8] == b"T0RAWEND"


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d[:-1], "trailer"),
    (lambda d: d[:-16] + b"XXXXXXXX" + d[-8:], "trailer"),
    (lambda d: b"NOTRAW01" + d[8:], "magic"),
    (lambda d: d[:20] + (99).to_bytes(4, "little") + d[24:], "trailer event count"),
    (lambda d: d[:100] + d[-16:], "event data"),
])
def test_raw_block_rejects_corruption(detector, mutate, message):
    with pytest.raises(RawFormatError, match=message):
        raw.decode_block(mutate(block_bytes(detector, _events(detector))))


def test_raw_header_rejects_impossible_lumi_block(detector):
    with pytest.raises(RawFormatError, match="lumi block"):
        raw.parse_header(block_bytes(detector, [], lb=5, lbs_in_run=3))


def test_validate_file_checks_header_and_trailer_only(detector, tmp_path):
    path = tmp_path / "b.raw"
    path.write_bytes(block_bytes(detector, _events(detector), run=9))
    assert raw.validate_file(path).run == 9
    path.write_bytes(path.read_bytes()[:-3])
    with pytest.raises(RawFormatError):
        raw.validate_file(path)
    path.write_bytes(b"short")
    with pytest.raises(RawFormatError):
        raw.validate_file(path)


def test_block_file_name():
    assert raw.block_file_name(1, 1) == "run000001_lb0001.raw"


@pytest.mark.emulator
def test_python_reads_cpp_blocks_and_cpp_reads_python_pool(emulator, pool_path, tmp_path, detector):
    from ..helpers import run_emulator
    run_emulator(pool_path, tmp_path, events_per_lb=10, lbs_per_run=2, max_blocks=2, first_run=77)
    block = raw.read_block(tmp_path / "run000077_lb0002.raw")
    assert block.header.run == 77 and block.header.lb == 2 and block.header.lbs_in_run == 2
    assert block.header.detector_hash == detector.hash
    assert block.n_events == 10 and len(block.event_numbers) == 10
    assert (block.tracker["label"] == 0).sum() == 10 * detector.noise_tracker_hits
