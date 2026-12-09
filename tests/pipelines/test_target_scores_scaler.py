"""Which scores scaler each prediction target's map is put back into units with (item 000).

The pipeline stores the scaler as ``scores_scaler_info = {method, scaling_factors: {column:
factors}}``. Target ``target_N`` is the Nth scores column, so the match is by position, and it
only means something when there is exactly one scaler column per target.
"""

import pytest

from emuses.pipelines.heatmap_stage import _scores_scaler_metadata, _target_scores_scaler
from emuses.tools.grid_creator import HeatmapIntegrityError


def _context(columns, method="zscore"):
    return {
        "scores_scaler_info": {
            "path": "scores_scaler.joblib",
            "method": method,
            "scaling_factors": {c: {"col": c} for c in columns},
        }
    }


def test_no_normalisation_gives_no_scaler():
    assert _target_scores_scaler({}, 0, "target_0", 1) is None


def test_targets_take_scaler_columns_by_position_under_their_own_name():
    # Headerless scores files give integer column labels; named ones give strings. Either
    # way the grid creator looks the scaler up by target name, so it is re-keyed.
    ctx = _context(["memory", "language"])
    assert _target_scores_scaler(ctx, 1, "target_1", 2) == {"target_1": {"col": "language"}}
    ctx = _context([0, 1, 2])
    assert _target_scores_scaler(ctx, 0, "target_0", 3) == {"target_0": {"col": 0}}


def test_one_vs_rest_targets_cannot_borrow_the_label_scaler():
    # 3 binary targets built from one normalised label column: target_0 must NOT be
    # denormalised with the label's scaler while the others are left alone.
    ctx = _context([0])
    with pytest.raises(HeatmapIntegrityError, match="3 prediction targets"):
        _target_scores_scaler(ctx, 0, "target_0", 3)


def test_metadata_carries_the_fitting_method():
    md = _scores_scaler_metadata({**_context([0], method="robust"), "metadata": {"a": 1}})
    assert md == {"a": 1, "scores_normalization_method": "robust"}
