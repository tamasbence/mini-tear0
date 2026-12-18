"""Trainer (Kubernetes Job): fit the anomaly models on reference blocks, pick thresholds,
evaluate against truth and publish the default model as the next version.

    python -m services.trainer.train --reference data/training/reference.jsonl \
        --evaluation data/training/evaluation.jsonl --model-dir data/models
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np

from services.common.features import feature_names, feature_vector, mean_features
from services.common.models import MODEL_KINDS, ModelStore, TrainedModel, make_model, select_threshold

from . import dataset
from .evaluate import evaluate, markdown_report, plot_roc


def split_by_run(samples: list[dataset.BlockSample], holdout_fraction: float):
    """Whole runs go to either the training or the held-out set (blocks of a run are correlated)."""
    runs = sorted({s.run for s in samples})
    n_holdout = max(1, round(len(runs) * holdout_fraction)) if len(runs) > 1 else 0
    holdout_runs = set(runs[len(runs) - n_holdout:])
    train = [s for s in samples if s.run not in holdout_runs]
    holdout = [s for s in samples if s.run in holdout_runs]
    if not holdout:  # a single run: hold out its last blocks instead
        cut = max(1, int(len(samples) * (1 - holdout_fraction)))
        train, holdout = samples[:cut], samples[cut:]
    return train, holdout


def matrix(samples: list[dataset.BlockSample]) -> np.ndarray:
    return np.stack([feature_vector(s.features) for s in samples])


def fit(kind: str, train: list[dataset.BlockSample], holdout: list[dataset.BlockSample],
        target_fpr: float, margin: float = 0.0, seed: int = 0) -> TrainedModel:
    model = make_model(kind, seed=seed).fit(matrix(train))
    threshold = select_threshold(model.score(matrix(holdout)), target_fpr, margin)
    return TrainedModel(kind=kind, model=model, threshold=threshold, feature_names=feature_names(),
                        reference_mean=mean_features([s.features for s in train]))


def train_and_evaluate(reference: list[dataset.BlockSample], evaluation: list[dataset.BlockSample],
                       kinds: tuple[str, ...], target_fpr: float, margin: float = 0.0,
                       holdout_fraction: float = 0.3,
                       seed: int = 0) -> tuple[dict[str, TrainedModel], dict[str, dict]]:
    """Fits every model kind; evaluates on held-out reference blocks + the evaluation set."""
    train, holdout = split_by_run(reference, holdout_fraction)
    test = holdout + list(evaluation)
    faults = [s.fault for s in test]
    params = [s.params for s in test]
    models, results = {}, {}
    for kind in kinds:
        trained = fit(kind, train, holdout, target_fpr, margin, seed)
        models[kind] = trained
        results[kind] = evaluate(trained.model.score(matrix(test)), trained.threshold, faults, params)
        results[kind]["n_train"] = len(train)
        results[kind]["n_holdout"] = len(holdout)
    return models, results


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--reference", type=Path, required=True, help="fault-free blocks (dataset jsonl)")
    p.add_argument("--evaluation", type=Path, help="blocks with injected faults (dataset jsonl)")
    p.add_argument("--model-dir", type=Path, default=Path(os.environ.get("MODEL_DIR", "data/models")))
    p.add_argument("--report-dir", type=Path, help="default: <model-dir>/reports")
    p.add_argument("--kind", default=os.environ.get("MODEL_KIND", "isolation_forest"), choices=MODEL_KINDS)
    p.add_argument("--compare", default=",".join(MODEL_KINDS), help="model kinds to evaluate")
    p.add_argument("--target-fpr", type=float, default=float(os.environ.get("TARGET_FPR", "0.01")))
    p.add_argument("--threshold-margin", type=float, default=float(os.environ.get("THRESHOLD_MARGIN", "0")),
                   help="extra threshold headroom in units of (quantile - median) of held-out scores")
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args(argv)

    reference = dataset.load(a.reference)
    evaluation = dataset.load(a.evaluation) if a.evaluation else []
    kinds = tuple(dict.fromkeys([a.kind, *a.compare.split(",")]))
    models, results = train_and_evaluate(reference, evaluation, kinds, a.target_fpr, a.threshold_margin,
                                         seed=a.seed)

    store = ModelStore(a.model_dir)
    version = store.save(models[a.kind], metrics=results[a.kind] | {"compared": {
        k: {m: r.get(m) for m in ("fpr", "recall", "auc")} for k, r in results.items()}})

    report_dir = a.report_dir or a.model_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / f"evaluation_v{version}.json").write_text(json.dumps(results, indent=2))
    table = markdown_report(results, a.kind)
    (report_dir / f"evaluation_v{version}.md").write_text(table)
    plot_roc(results, report_dir / f"roc_v{version}.png")
    print(f"published model v{version} ({a.kind}, threshold {models[a.kind].threshold:.4g})\n")
    print(table)


if __name__ == "__main__":
    main()
