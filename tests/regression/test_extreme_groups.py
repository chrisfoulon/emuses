"""Run-level check: the maps describe the extremes of the OBSERVED scores (decision B1).

Every unit test of ``select_extreme_subjects`` would still pass if the pipeline
computed the selection and then built its maps from some other set of subjects, such
as the old grid selection. This file is the one that would not: it reads the run's own
training scores and features from ``split_dataset/`` (written before any stage runs),
recomputes who should be in each group without calling the selection code, and checks
the saved groups and the saved effect-size maps against that.

Machine-independent: nothing here is compared to a baseline, so it runs under
``--foreign-machine`` too.
"""

import numpy as np
import pytest

from regression_config import DATASETS
from emuses.tools.stats_utils import input_matrix_stat_map

CUT_PERCENT = 5.0  # the default cut, percentile:5


def _expected_top(scores, sign):
    """Indices of the scored subjects in the top 5 % (sign=+1) or bottom 5 % (sign=-1).

    By rank, not np.percentile: linear interpolation puts the (100-P)th percentile at
    sorted position (1 - P/100) * (n - 1), so it lies in (sorted[f-1], sorted[f]] with f
    that position's ceiling. Every subject scoring at least sorted[f] is in, which keeps
    ties at the cut (the two 40-sample datasets have 27 distinct values in 50 rows).
    """
    scored = np.flatnonzero(np.isfinite(scores))
    values = sign * scores[scored]
    n = len(values)
    first = int(np.ceil((1 - CUT_PERCENT / 100) * (n - 1)))
    cut_value = np.sort(values)[first]
    return np.sort(scored[values >= cut_value])


@pytest.mark.parametrize("dataset", list(DATASETS))
def test_one_extreme_effects_folder_and_no_grid_folders(extreme_groups, dataset):
    for idx, entry in extreme_groups[dataset]["targets"].items():
        assert entry["folder_exists"], f"{dataset} target_{idx}: no extreme-effects/"
        assert entry["old_folders"] == [], (
            f"{dataset} target_{idx}: grid-selected folders came back: {entry['old_folders']}"
        )


@pytest.mark.parametrize("dataset", list(DATASETS))
def test_saved_groups_are_the_observed_extremes(extreme_groups, dataset):
    facts = extreme_groups[dataset]
    for idx, entry in facts["targets"].items():
        scores = facts["train_scores"][:, idx].astype(float)
        np.testing.assert_array_equal(
            np.sort(entry["high"]), _expected_top(scores, +1),
            err_msg=f"{dataset} target_{idx}: high group is not the top 5 % of observed scores",
        )
        np.testing.assert_array_equal(
            np.sort(entry["low"]), _expected_top(scores, -1),
            err_msg=f"{dataset} target_{idx}: low group is not the bottom 5 % of observed scores",
        )


@pytest.mark.parametrize("dataset", list(DATASETS))
def test_each_saved_map_is_the_map_of_its_saved_group(extreme_groups, dataset):
    """The map file was computed from the saved group, against everyone else.

    Mann-Whitney effect sizes depend only on ranks within each feature, so the raw
    ``train_features`` give the same map as the normalised matrix the stage used.
    """
    facts = extreme_groups[dataset]
    for idx, entry in facts["targets"].items():
        # A group big enough for a map must have one, or this test passes on nothing.
        # 3 is the stage's min_cluster_size.
        due = {side for side in ("high", "low") if len(entry[side]) >= 3}
        assert set(entry["maps"]) == due, (
            f"{dataset} target_{idx}: maps written {sorted(entry['maps'])}, "
            f"groups large enough {sorted(due)}"
        )
        for side, saved in entry["maps"].items():
            _, _, effect = input_matrix_stat_map(
                facts["train_features"], entry[side], test_name="mann-whitney", n_cores=1
            )
            np.testing.assert_allclose(
                saved, effect, atol=1e-12,
                err_msg=f"{dataset} target_{idx} {side}: the map is not the saved group's map",
            )


def test_swiss_roll_writes_both_maps(extreme_groups):
    """On swiss_roll (240 training subjects) each 5 % group has 12 subjects, enough for
    a map. Without this, the map test above could pass by finding no maps at all."""
    entry = extreme_groups["swiss_roll"]["targets"][0]
    assert len(entry["high"]) == 12 and len(entry["low"]) == 12
    assert set(entry["maps"]) == {"high", "low"}


@pytest.mark.parametrize("dataset", list(DATASETS))
def test_metadata_on_disk_records_shares_and_flags_oversize_groups(extreme_groups, dataset):
    """Decided 2026-12-15 (A): each group's share is in metadata.json, and a group over
    twice the nominal 5 % carries a warning there. Recomputed from the saved groups, so
    a warning computed and then not written, or written for the wrong side, fails."""
    facts = extreme_groups[dataset]
    for idx, entry in facts["targets"].items():
        meta = entry["metadata"]["extreme_definition"]
        n_scored = int(np.isfinite(facts["train_scores"][:, idx].astype(float)).sum())
        expected_flags = set()
        for side in ("high", "low"):
            n = len(entry[side])
            assert meta[f"{side}_share"] == pytest.approx(n / n_scored), (
                f"{dataset} target_{idx}: {side}_share is not the saved group's share")
            if n > 2 * CUT_PERCENT / 100 * n_scored:
                expected_flags.add(side)
        flagged = {w.split()[1] for w in meta["warnings"] if w.startswith("the ")
                   and w.split()[2] == "group"}
        assert flagged == expected_flags, (
            f"{dataset} target_{idx}: warnings flag {flagged}, oversize groups are "
            f"{expected_flags}")
