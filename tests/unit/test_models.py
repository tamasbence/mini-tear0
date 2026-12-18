import numpy as np
import pytest

from services.common.features import feature_names, feature_vector
from services.common.models import MODEL_KINDS, ModelStore, TrainedModel, make_model, select_threshold

from ..helpers import synthetic_features


def matrix(feats):
    return np.stack([feature_vector(f) for f in feats])


@pytest.fixture(scope="module")
def data():
    good = matrix(synthetic_features(150, seed=1))
    heldout = matrix(synthetic_features(60, seed=2))
    faults = {
        "scalar": matrix(synthetic_features(20, seed=3, shift={"noise_tracker_hits_per_event": 2.0})),
        "histogram": matrix(synthetic_features(20, seed=4, shift={"mll": 0.4})),
    }
    return good, heldout, faults


@pytest.mark.parametrize("kind", MODEL_KINDS)
def test_every_model_separates_obvious_faults(kind, data):
    good, heldout, faults = data
    model = make_model(kind, seed=0).fit(good)
    threshold = select_threshold(model.score(heldout), 0.05)
    for name, x in faults.items():
        assert np.mean(model.score(x) > threshold) >= 0.9, name
    assert np.mean(model.score(heldout) > threshold) <= 0.05


@pytest.mark.parametrize("kind", MODEL_KINDS)
def test_models_handle_missing_values(kind, data):
    good, heldout, _ = data
    good = good.copy()
    good[::3, -3] = np.nan  # e.g. a Z peak that could not be fitted
    model = make_model(kind).fit(good)
    x = heldout.copy()
    x[:, -3] = np.nan
    assert np.all(np.isfinite(model.score(x)))


def test_scores_are_deterministic_for_a_seed(data):
    good, heldout, _ = data
    a = make_model("isolation_forest", seed=3).fit(good).score(heldout)
    b = make_model("isolation_forest", seed=3).fit(good).score(heldout)
    np.testing.assert_array_equal(a, b)


def test_unknown_model_kind():
    with pytest.raises(ValueError):
        make_model("svm")


def test_select_threshold_hits_the_target_fpr():
    scores = np.arange(100.0)
    assert select_threshold(scores, 0.0) == 99.0
    assert select_threshold(scores, 0.05) == 94.0
    assert np.mean(scores > select_threshold(scores, 0.05)) == pytest.approx(0.05)
    assert select_threshold(np.array([3.0]), 0.5) == 3.0
    with pytest.raises(ValueError):
        select_threshold(scores, 1.0)
    with pytest.raises(ValueError):
        select_threshold(np.array([]), 0.1)


def test_threshold_margin_is_measured_in_the_spread_of_good_scores():
    scores = np.arange(101.0)  # median 50, max 100
    assert select_threshold(scores, 0.0, margin=0.5) == pytest.approx(125.0)
    assert select_threshold(scores * 2, 0.0, margin=0.5) == pytest.approx(250.0)
    with pytest.raises(ValueError):
        select_threshold(scores, 0.0, margin=-1)


def trained(data, threshold=1.0):
    good, _, _ = data
    return TrainedModel("chi2", make_model("chi2").fit(good), threshold, feature_names(), {"x": 1})


def test_trained_model_scores_feature_dicts(data):
    model = trained(data)
    scores = model.score(synthetic_features(3, seed=9))
    assert scores.shape == (3,)
    assert model.is_flagged(1.5) and not model.is_flagged(1.0)


def test_model_store_versions_and_round_trip(tmp_path, data):
    store = ModelStore(tmp_path / "models")
    assert store.versions() == [] and store.latest_version() is None and store.load() is None
    assert store.save(trained(data, 1.0), {"fpr": 0.01}) == 1
    assert store.save(trained(data, 2.0), {"fpr": 0.02}) == 2
    assert store.versions() == [1, 2]
    latest = store.load()
    assert latest.version == 2 and latest.threshold == 2.0
    assert store.load(1).threshold == 1.0
    meta = store.metadata(2)
    assert meta["threshold"] == 2.0 and meta["metrics"] == {"fpr": 0.02} and meta["kind"] == "chi2"
    assert not list((tmp_path / "models").glob("*.tmp"))


def test_model_store_ignores_incomplete_versions(tmp_path, data):
    store = ModelStore(tmp_path)
    store.save(trained(data), {})
    (tmp_path / "model_v2.joblib").write_bytes(b"half written")  # no JSON yet
    assert store.latest_version() == 1


def test_model_store_rejects_a_different_feature_set(tmp_path, data):
    store = ModelStore(tmp_path)
    model = trained(data)
    model.feature_names = ["something", "else"]
    store.save(model, {})
    with pytest.raises(ValueError, match="different feature set"):
        store.load()
