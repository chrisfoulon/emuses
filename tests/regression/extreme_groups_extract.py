"""What a run saved about its extreme groups, read back before the run folder is deleted.

Kept apart from ``regression_metrics.extract_metrics``: those metrics are compared to
the pinned baselines, and these facts are checked against the run's own inputs instead,
so they need no baseline and work on any machine.
"""

from pathlib import Path

import json

import numpy as np
import pandas as pd


def extract_extreme_groups(out_dir):
    """Per target: saved groups, saved maps, and the run's own training scores/features.

    The scores and features come from ``split_dataset/``, written by EMUSESPipeline
    before any stage runs. They are an independent record of who the training subjects
    are, which is the point: the check recomputes the selection from them rather than
    from anything the heatmap stage wrote.
    """
    out_dir = Path(out_dir)
    split = out_dir / "split_dataset"
    scores = np.load(split / "train_labels.npy")
    features = np.load(split / "train_features.npy")
    if scores.ndim == 1:
        scores = scores[:, None]

    facts = {"train_scores": scores, "train_features": features, "targets": {}}
    for idx in range(scores.shape[1]):
        folder = out_dir / f"target_{idx}" / "extreme-effects"
        entry = {"folder_exists": folder.is_dir()}
        if folder.is_dir():
            entry["high"] = np.load(folder / "high_extreme_subjects.npy")
            entry["low"] = np.load(folder / "low_extreme_subjects.npy")
            with open(folder / "metadata.json") as f:
                entry["metadata"] = json.load(f)
            entry["maps"] = {}
            for side in ("high", "low"):
                csv = folder / f"effect_size_map_target_{idx}_cluster_{side}.csv"
                if csv.exists():
                    entry["maps"][side] = pd.read_csv(csv).values[0]
        entry["old_folders"] = sorted(
            p.name for p in (out_dir / f"target_{idx}").glob("*-effects")
            if p.name != "extreme-effects"
        )
        facts["targets"][idx] = entry
    return facts
