"""Saved prediction maps must be in the target's units when scores are normalised.

Item 000 (STATUS.md): with ``--scores_normalization`` set, the heatmap stage handed the grid
creator a scaler under a key nothing writes, so ``prediction_values.npy`` and
``corrected_values.npy`` were saved in the *normalised* space. The run exited 0 and every other
check stayed green; only the units were wrong.

Swiss roll, because its target (4.76 to 14.04, mean 9.38, sd 2.77) is nowhere near z-score
units, so a map left in normalised space cannot pass by accident.
"""

import shutil
import tempfile
from pathlib import Path

import numpy as np
import pytest

from regression_config import PROJECT_ROOT, run_pipeline

pytestmark = pytest.mark.slow

MAPS = ("prediction_values", "corrected_values")


@pytest.fixture(scope="module")
def zscore_run():
    workdir = Path(tempfile.mkdtemp(prefix="emuses_scores_norm_"))
    try:
        out = run_pipeline("swiss_roll", workdir / "run", {"scores_normalization": "zscore"})
        maps = {
            name: np.load(out / "target_0" / "prediction-heatmaps" / f"{name}.npy")
            for name in MAPS
        }
        yield maps
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.fixture(scope="module")
def target():
    return np.loadtxt(PROJECT_ROOT / "test_data" / "swiss_roll_scores.csv")


@pytest.mark.parametrize("name", MAPS)
def test_saved_map_is_in_target_units(zscore_run, target, name):
    values = zscore_run[name]
    values = values[np.isfinite(values)]
    assert values.size > 0
    margin = target.std()
    # In target units the map lives inside the target's range (a kernel/ensemble prediction
    # cannot leave it by more than a fraction of the spread). In z-score units it spans about
    # -1.6..1.7, which fails the lower bound by ~6.
    assert values.min() > target.min() - margin, f"{name} min {values.min():.3f}: still normalised?"
    assert values.max() < target.max() + margin
    assert abs(values.mean() - target.mean()) < target.std(), (
        f"{name} mean {values.mean():.3f} vs target mean {target.mean():.3f}"
    )
