import json

import numpy as np
import pytest

from services.common.models import ModelStore
from services.trainer import dataset, evaluate, train

from ..helpers import synthetic_features


def samples(n, run0=1, per_run=10, fault="none", params=None, seed=0, shift=None):
    feats = synthetic_features(n, seed=seed, shift=shift)
    return [dataset.BlockSample(run0 + i // per_run, i % per_run + 1, fault, params or {}, f)
            for i, f in enumerate(feats)]


def write_dataset(path, items):
    path.write_text("".join(json.dumps(s.__dict__) + "\n" for s in items))


# ---------------------------------------------------------------- evaluate

def test_fault_size_definitions():
    assert evaluate.fault_size("calo_scale", {"delta": -0.03}) == pytest.approx(3.0)
    assert evaluate.fault_size("misalignment", {"layer": 2, "shift_m": 3e-4}) == pytest.approx(300)
    assert evaluate.fault_size("noise_burst", {"fraction": 0.5, "multiplier": 3}) == pytest.approx(1.0)
    assert evaluate.fault_size("dead_region", {"eta_min": 0, "eta_max": 1, "phi_min": 0, "phi_width": 0.5}) == 0.5
    assert evaluate.fault_size("none", {}) == 0.0


def test_evaluate_counts_recall_fpr_and_size_bins():
    faults = ["none"] * 4 + ["calo_scale"] * 6
    params = [{}] * 4 + [{"delta": d} for d in (0.01, 0.015, 0.02, 0.03, 0.04, 0.05)]
    scores = np.array([0.1, 0.2, 0.3, 2.0] + [0.5, 0.6, 2.0, 2.0, 3.0, 3.0])
    r = evaluate.evaluate(scores, 1.0, faults, params)
    assert r["fpr"] == 0.25 and r["recall"] == pytest.approx(4 / 6)
    assert r["n_good"] == 4 and r["n_faulty"] == 6
    calo = r["per_fault"]["calo_scale"]
    assert calo["recall"] == pytest.approx(4 / 6)
    assert [b["recall"] for b in calo["by_size"]] == [0.0, 1.0, 1.0]  # small faults are missed
    assert 0 < r["auc"] <= 1 and r["roc"]["fpr"][0] == 0


def test_evaluate_without_good_blocks_has_no_roc():
    r = evaluate.evaluate(np.array([1.0]), 0.5, ["calo_scale"], [{"delta": 0.02}])
    assert "auc" not in r and r["fpr"] is None


def test_markdown_report_and_roc_plot(tmp_path):
    r = evaluate.evaluate(np.array([0.1, 2.0]), 1.0, ["none", "calo_scale"], [{}, {"delta": 0.02}])
    text = evaluate.markdown_report({"chi2": r}, "chi2")
    assert "| chi2 | 0.000 | 1.000 |" in text and "calo_scale (|delta| %)" in text
    assert evaluate.plot_roc({"chi2": r}, tmp_path / "roc.png")
    assert (tmp_path / "roc.png").stat().st_size > 1000


# ---------------------------------------------------------------- training

def test_split_by_run_keeps_runs_together():
    items = samples(50, per_run=10)
    tr, ho = train.split_by_run(items, 0.3)
    assert {s.run for s in tr}.isdisjoint({s.run for s in ho})
    assert len(ho) == 20 and len(tr) == 30


def test_split_single_run_falls_back_to_blocks():
    tr, ho = train.split_by_run(samples(10, per_run=100), 0.3)
    assert len(tr) == 7 and len(ho) == 3


def test_train_and_evaluate_all_models():
    reference = samples(120, seed=1)
    evaluation = (samples(20, run0=100, seed=2)
                  + samples(20, run0=200, fault="noise_burst", params={"fraction": 0.5, "multiplier": 4}, seed=3,
                            shift={"noise_tracker_hits_per_event": 3.0}))
    models, results = train.train_and_evaluate(reference, evaluation, ("chi2", "isolation_forest"), 0.05)
    for kind in ("chi2", "isolation_forest"):
        assert results[kind]["per_fault"]["noise_burst"]["recall"] >= 0.9
        assert results[kind]["fpr"] <= 0.15
        assert models[kind].reference_mean["noise_tracker_hits_per_event"] > 0
        assert results[kind]["n_train"] + results[kind]["n_holdout"] == 120


def test_trainer_cli_publishes_model_and_report(tmp_path):
    write_dataset(tmp_path / "ref.jsonl", samples(80, seed=1))
    write_dataset(tmp_path / "eval.jsonl", samples(10, run0=50, fault="calo_scale", params={"delta": 0.03},
                                                   seed=2, shift={"zee_mass": 3.0}))
    args = ["--reference", str(tmp_path / "ref.jsonl"), "--evaluation", str(tmp_path / "eval.jsonl"),
            "--model-dir", str(tmp_path / "models"), "--kind", "chi2", "--compare", "chi2",
            "--target-fpr", "0.05"]
    train.main(args)
    train.main(args)
    store = ModelStore(tmp_path / "models")
    assert store.versions() == [1, 2]
    meta = store.metadata(2)
    assert meta["kind"] == "chi2" and "compared" in meta["metrics"]
    reports = tmp_path / "models" / "reports"
    assert (reports / "evaluation_v2.md").exists() and (reports / "roc_v2.png").exists()
    assert json.loads((reports / "evaluation_v2.json").read_text())["chi2"]["per_fault"]["calo_scale"]["recall"] == 1.0


def test_dataset_load_round_trip(tmp_path):
    items = samples(3)
    write_dataset(tmp_path / "d.jsonl", items)
    assert dataset.load(tmp_path / "d.jsonl") == items
    assert not items[0].is_faulty


def test_truth_faults_later_lines_win(tmp_path):
    path = tmp_path / "truth_faults.jsonl"
    path.write_text('{"run": 1, "lb": 1, "fault": "none", "params": {}}\n'
                    '{"run": 1, "lb": 1, "fault": "calo_scale", "params": {"delta": 0.02}}\n')
    assert dataset.read_truth_faults(path)[(1, 1)]["fault"] == "calo_scale"
    assert dataset.read_truth_faults(tmp_path / "missing.jsonl") == {}


@pytest.mark.emulator
def test_generate_streams_blocks_into_features(emulator, pool_path, tmp_path):
    spec = dataset.EmulatorRun(emulator, pool_path, runs=2, first_run=10, events_per_lb=100, lbs_per_run=3,
                               fault_prob=1.0, faults="calo_scale", seed=4)
    items = dataset.generate(spec, tmp_path / "out.jsonl")
    assert [(s.run, s.lb) for s in items] == [(10, 1), (10, 2), (10, 3), (11, 1), (11, 2), (11, 3)]
    assert all(s.fault == "calo_scale" and "delta" in s.params for s in items)
    assert dataset.load(tmp_path / "out.jsonl") == items
    assert "zee_mass" in items[0].features
