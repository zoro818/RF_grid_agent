"""Backtest the classifier against grids the RF/NOC team already diagnosed manually.

Logs classification accuracy (cell vs coverage vs multi-cell) and the poor-grid
false-positive rate to an MLflow experiment.

Ground-truth file: a JSON/CSV list of records with at least:
    {"circle", "tech", "geohash7", "date", "true_verdict"}

Usage:
    python -m mlops.backtest --labels labels.json --experiment /Shared/grid_rca_backtest
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

import mlflow

from grid_rca import config
from grid_rca.agent import analyze_grid
from grid_rca.tools import GridRcaTools


def _load_labels(path: str) -> List[Dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8")
    if path.endswith(".json"):
        return json.loads(text)
    # minimal CSV fallback
    import csv
    import io

    return list(csv.DictReader(io.StringIO(text)))


def run_backtest(labels_path: str, experiment: str, config_path: str | None = None) -> Dict[str, float]:
    cfg = config.load_config(config_path)
    tools = GridRcaTools(cfg=cfg)
    labels = _load_labels(labels_path)

    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name="grid_rca_backtest"):
        mlflow.log_param("n_labeled_grids", len(labels))
        mlflow.log_param("catalog", cfg.get("catalog"))

        correct = 0
        confusion: Counter = Counter()
        poor_flag_fp = 0  # predicted issue but ground truth = healthy/not-poor

        for rec in labels:
            true = rec["true_verdict"]
            verdict = analyze_grid(
                tools,
                circle=rec["circle"], tech=rec["tech"],
                geohash7=rec["geohash7"], date=rec["date"],
            )
            pred = verdict.verdict  # use_enum_values -> plain str
            confusion[(true, pred)] += 1
            if pred == true:
                correct += 1
            if true in ("healthy", "not_poor") and pred not in ("insufficient_data", true):
                poor_flag_fp += 1

        n = max(len(labels), 1)
        metrics = {
            "classification_accuracy": correct / n,
            "poor_grid_false_positive_rate": poor_flag_fp / n,
        }
        mlflow.log_metrics(metrics)
        mlflow.log_dict(
            {f"{t}->{p}": c for (t, p), c in confusion.items()}, "confusion_matrix.json"
        )
        return metrics


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Grid RCA backtest")
    p.add_argument("--labels", required=True, help="Path to labeled ground-truth JSON/CSV")
    p.add_argument("--experiment", required=True, help="MLflow experiment path")
    p.add_argument("--config", help="Config YAML override")
    return p.parse_args()


if __name__ == "__main__":  # pragma: no cover
    args = _parse_args()
    print(run_backtest(args.labels, args.experiment, args.config))
