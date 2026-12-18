"""Anomaly-detection models for lumi blocks and the versioned model store.

Every model maps a feature matrix to a score where higher = more anomalous.
All models are trained on fault-free ("certified good") reference blocks only.
"""

from __future__ import annotations

import json
import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.exceptions import ConvergenceWarning
from sklearn.impute import SimpleImputer
from sklearn.neural_network import MLPRegressor

from .features import feature_groups, feature_names, feature_vector

MODEL_KINDS = ("isolation_forest", "autoencoder", "chi2")


class _Standardiser:
    """Mean-impute missing values, then scale to unit variance.

    Features that (almost) never vary in good blocks, such as the noise-hit count, get a
    floor on their spread of 0.1 % of their mean, so a deviation is measured relative to
    the feature's size instead of exploding or vanishing.
    """

    REL_FLOOR, ABS_FLOOR = 1e-3, 1e-9

    def fit(self, x: np.ndarray) -> _Standardiser:
        self.imputer = SimpleImputer(strategy="mean", keep_empty_features=True).fit(x)
        x = self.imputer.transform(x)
        self.mean = x.mean(axis=0)
        self.std = np.maximum(x.std(axis=0), np.maximum(self.REL_FLOOR * np.abs(self.mean), self.ABS_FLOOR))
        return self

    def transform(self, x: np.ndarray) -> np.ndarray:
        return (self.imputer.transform(x) - self.mean) / self.std


class _GroupDeviations:
    """Standardised features -> one deviation per monitored quantity: chi2/ndf of each
    histogram to the reference mean, z² of each scalar."""

    def fit(self, x: np.ndarray) -> _GroupDeviations:
        self.standardiser = _Standardiser().fit(x)
        self.groups = list(feature_groups().values())
        return self

    def transform(self, x: np.ndarray) -> np.ndarray:
        z2 = self.standardiser.transform(x) ** 2
        return np.column_stack([z2[:, g].mean(axis=1) for g in self.groups])


class ChiSquareModel:
    """Baseline: chi2/ndf of each histogram (and scalar) to the reference mean; score = worst one."""

    def fit(self, x: np.ndarray) -> ChiSquareModel:
        self.deviations = _GroupDeviations().fit(x)
        return self

    def score(self, x: np.ndarray) -> np.ndarray:
        return self.deviations.transform(x).max(axis=1)


class IsolationForestModel:
    """IsolationForest on order statistics of the per-quantity deviations.

    On the raw ~360 bins the random splits rarely pick the few bins that matter, and a
    feature that is constant in good blocks can never be split on at all. The sorted
    deviations (largest, 2nd, 3rd, mean) vary in good data and capture a fault in any
    histogram, so the forest learns what "normally noisy" looks like across all of them.
    """

    TOP_K = 3

    def __init__(self, seed: int = 0, n_estimators: int = 200) -> None:
        self.forest = IsolationForest(n_estimators=n_estimators, random_state=seed)

    def _summary(self, x: np.ndarray) -> np.ndarray:
        d = self.deviations.transform(x)
        top = -np.sort(-d, axis=1)[:, : self.TOP_K]
        return np.log1p(np.column_stack([top, d.mean(axis=1)]))

    def fit(self, x: np.ndarray) -> IsolationForestModel:
        self.deviations = _GroupDeviations().fit(x)
        self.forest.fit(self._summary(x))
        return self

    def score(self, x: np.ndarray) -> np.ndarray:
        return -self.forest.score_samples(self._summary(x))


class AutoencoderModel:
    """Small MLP trained to reproduce its input; score = mean squared reconstruction error."""

    def __init__(self, seed: int = 0, hidden: tuple[int, ...] = (32, 8, 32), max_iter: int = 400) -> None:
        self.net = MLPRegressor(hidden_layer_sizes=hidden, alpha=1e-3, max_iter=max_iter, tol=1e-4,
                                random_state=seed)

    def fit(self, x: np.ndarray) -> AutoencoderModel:
        self.standardiser = _Standardiser().fit(x)
        z = self.standardiser.transform(x)
        with warnings.catch_warnings():
            # Stopping at max_iter is intended: the bottleneck must not learn the identity.
            warnings.simplefilter("ignore", ConvergenceWarning)
            self.net.fit(z, z)
        return self

    def score(self, x: np.ndarray) -> np.ndarray:
        z = self.standardiser.transform(x)
        return np.mean((self.net.predict(z) - z) ** 2, axis=1)


def make_model(kind: str, seed: int = 0):
    if kind == "isolation_forest":
        return IsolationForestModel(seed=seed)
    if kind == "autoencoder":
        return AutoencoderModel(seed=seed)
    if kind == "chi2":
        return ChiSquareModel()
    raise ValueError(f"unknown model kind {kind!r}; choose from {MODEL_KINDS}")


def select_threshold(reference_scores: np.ndarray, target_fpr: float, margin: float = 0.0) -> float:
    """Threshold for at most `target_fpr` of held-out good blocks above it, plus a safety margin.

    The quantile q of a few dozen held-out blocks is itself noisy; `margin` moves the threshold
    up by `margin * (q - median)`, in units of the good blocks' own spread, so that whole good
    runs (tens of blocks each) are not sent to manual review by chance.
    """
    if not 0 <= target_fpr < 1:
        raise ValueError("target_fpr must be in [0, 1)")
    if margin < 0:
        raise ValueError("margin must be >= 0")
    scores = np.sort(np.asarray(reference_scores, dtype=float))
    if len(scores) == 0:
        raise ValueError("no reference scores")
    allowed = int(np.floor(target_fpr * len(scores)))  # blocks allowed above the threshold
    quantile = float(scores[len(scores) - 1 - allowed])
    return quantile + margin * (quantile - float(np.median(scores)))


@dataclass
class TrainedModel:
    """What the worker loads: the fitted model plus everything needed to apply it."""

    kind: str
    model: object
    threshold: float
    feature_names: list[str]
    reference_mean: dict = field(default_factory=dict)  # feature dict of the mean good block
    version: int = 0

    def score(self, features: list[dict]) -> np.ndarray:
        return self.model.score(np.stack([feature_vector(f) for f in features]))

    def is_flagged(self, score: float) -> bool:
        return bool(score > self.threshold)


class ModelStore:
    """Versioned models on a shared volume: model_vN.joblib + model_vN.json."""

    _pattern = re.compile(r"^model_v(\d+)\.json$")

    def __init__(self, directory: str | os.PathLike) -> None:
        self.directory = Path(directory)

    def versions(self) -> list[int]:
        if not self.directory.is_dir():
            return []
        found = (self._pattern.match(p.name) for p in self.directory.iterdir())
        return sorted(int(m.group(1)) for m in found if m)

    def latest_version(self) -> int | None:
        versions = self.versions()
        return versions[-1] if versions else None

    def save(self, trained: TrainedModel, metrics: dict) -> int:
        self.directory.mkdir(parents=True, exist_ok=True)
        version = (self.latest_version() or 0) + 1
        trained.version = version
        joblib.dump(trained, self.directory / f"model_v{version}.joblib")
        meta = {"version": version, "kind": trained.kind, "threshold": trained.threshold,
                "feature_names": trained.feature_names, "metrics": metrics}
        # The JSON is written last (atomically): its presence marks the version complete.
        tmp = self.directory / f".model_v{version}.json.tmp"
        tmp.write_text(json.dumps(meta, indent=2))
        os.replace(tmp, self.directory / f"model_v{version}.json")
        return version

    def load(self, version: int | None = None) -> TrainedModel | None:
        version = version if version is not None else self.latest_version()
        if version is None:
            return None
        trained = joblib.load(self.directory / f"model_v{version}.joblib")
        if trained.feature_names != feature_names():
            raise ValueError(f"model v{version} was trained on a different feature set")
        return trained

    def metadata(self, version: int) -> dict:
        return json.loads((self.directory / f"model_v{version}.json").read_text())
