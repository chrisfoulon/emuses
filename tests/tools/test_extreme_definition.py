"""select_extreme_subjects: which subjects an effect-size map describes (decision B1).

Every expected group below is computed by hand in the comment next to it, not by
calling numpy the way the implementation does: a test that re-runs the
implementation's arithmetic would agree with it whatever it did.

These tests cannot see whether the pipeline USES the selection. That is
tests/regression/test_extreme_groups.py.
"""

import numpy as np
import pytest

from emuses.tools.extreme_definition import (
    DEFAULT_CUT,
    ExtremeDefinitionError,
    parse_cut,
    select_extreme_subjects,
)


class TestPercentileCut:
    def test_default_is_percentile_5(self):
        assert DEFAULT_CUT == "percentile:5"
        groups = select_extreme_subjects(np.arange(20.0))
        assert groups.cut == "percentile:5"

    def test_twenty_evenly_spaced_scores(self):
        # 0..19: the 95th percentile (linear) is 0.95 * 19 = 18.05, so only 19 is at or
        # above it; the 5th is 0.95, so only 0 is at or below it.
        groups = select_extreme_subjects(np.arange(20.0), "percentile:5")
        assert groups.high.tolist() == [19]
        assert groups.low.tolist() == [0]
        assert groups.high_threshold == pytest.approx(18.05)
        assert groups.low_threshold == pytest.approx(0.95)
        assert groups.target_kind == "continuous"

    def test_indices_follow_input_order_not_sorted_order(self):
        # Same values shuffled: the groups are the POSITIONS of 19 and 0.
        scores = np.array([5, 19, 3, 0, 12, 7, 1, 2, 4, 6, 8, 9, 10, 11, 13, 14, 15, 16, 17, 18.0])
        groups = select_extreme_subjects(scores, "percentile:5")
        assert groups.high.tolist() == [1]
        assert groups.low.tolist() == [3]

    def test_ties_at_the_cut_are_all_kept(self):
        # 1..17 then three 20s (n=20). Sorted positions 18 and 19 are both 20, so the
        # 95th percentile is exactly 20 and all three tied subjects are at it.
        scores = np.array(list(range(1, 18)) + [20, 20, 20], dtype=float)
        groups = select_extreme_subjects(scores, "percentile:5")
        assert groups.high_threshold == 20.0
        assert groups.high.tolist() == [17, 18, 19]

    def test_ten_percent(self):
        # 0..19 at percentile:10: 90th = 0.9 * 19 = 17.1 -> {18, 19}; 10th = 1.9 -> {0, 1}.
        groups = select_extreme_subjects(np.arange(20.0), "percentile:10")
        assert groups.high.tolist() == [18, 19]
        assert groups.low.tolist() == [0, 1]


class TestSdCut:
    def test_hand_computed(self):
        # [0, 0, 0, 1, 10]: mean 2.2; squared deviations 3 * 4.84 + 1.44 + 60.84 = 76.8,
        # sample SD sqrt(76.8 / 4) = sqrt(19.2) = 4.3818.
        # sd:1 -> high cut 6.5818 takes {4}; low cut -2.1818 takes nobody.
        groups = select_extreme_subjects(np.array([0, 0, 0, 1, 10.0]), "sd:1")
        assert groups.high.tolist() == [4]
        assert groups.low.tolist() == []
        assert groups.high_threshold == pytest.approx(2.2 + np.sqrt(19.2))
        assert groups.low_threshold == pytest.approx(2.2 - np.sqrt(19.2))
        assert "no subject reaches the low cut" in groups.notes

    def test_sd2_and_percentile_agree_on_a_normal_sample(self):
        # Under a normal, mean + 2 SD is the 97.725th percentile, so sd:2 and
        # percentile:2.275 describe the same tails. On 20000 draws the groups should
        # coincide up to the few subjects sitting between the two estimated cuts.
        rng = np.random.default_rng(0)
        scores = rng.normal(50.0, 10.0, size=20000)
        by_sd = select_extreme_subjects(scores, "sd:2")
        by_pct = select_extreme_subjects(scores, "percentile:2.275")
        for side in ("high", "low"):
            a, b = set(getattr(by_sd, side).tolist()), set(getattr(by_pct, side).tolist())
            jaccard = len(a & b) / len(a | b)
            assert jaccard > 0.9, (side, jaccard, len(a), len(b))
        # And the default 5 % is wider than 2 SD (1.645 SD), so it contains it.
        default = select_extreme_subjects(scores)
        assert set(by_sd.high.tolist()) <= set(default.high.tolist())
        assert set(by_sd.low.tolist()) <= set(default.low.tolist())

    def test_cuts_are_invariant_to_an_affine_rescale(self):
        rng = np.random.default_rng(1)
        scores = rng.normal(size=300)
        for cut in ("percentile:5", "sd:2"):
            raw = select_extreme_subjects(scores, cut)
            rescaled = select_extreme_subjects(3.0 * scores + 100.0, cut)
            assert raw.high.tolist() == rescaled.high.tolist()
            assert raw.low.tolist() == rescaled.low.tolist()


class TestNaN:
    def test_nan_subjects_are_never_selected_and_do_not_count(self):
        # 0..19 with two NaNs appended: the cut is on the 20 scored values exactly as
        # in test_twenty_evenly_spaced_scores, and the NaN positions 20, 21 are out.
        scores = np.concatenate([np.arange(20.0), [np.nan, np.nan]])
        groups = select_extreme_subjects(scores, "percentile:5")
        assert groups.high.tolist() == [19]
        assert groups.low.tolist() == [0]
        assert groups.n_scored == 20

    def test_all_nan_raises(self):
        with pytest.raises(ExtremeDefinitionError, match="NaN"):
            select_extreme_subjects(np.full(10, np.nan))


class TestNonContinuous:
    def test_zero_one_target_is_the_positive_class_with_no_low_group(self):
        scores = np.array([0, 1, 0, 0, 1, 1, 0, 0, 0, 1])
        groups = select_extreme_subjects(scores, "percentile:5")
        assert groups.target_kind == "binary"
        assert groups.high.tolist() == [1, 4, 5, 9]
        assert groups.low.tolist() == []
        assert groups.high_threshold is None

    def test_zero_one_with_nan_ignores_the_nan(self):
        scores = np.array([0, 1, np.nan, 1, 0, 0])
        groups = select_extreme_subjects(scores)
        assert groups.high.tolist() == [1, 3]

    def test_zero_one_target_carries_no_warning(self):
        groups = select_extreme_subjects(np.array([0, 1, 0, 1, 0.0]))
        assert groups.warnings == []

    def test_other_two_valued_target_reads_the_larger_value_as_positive(self):
        # Decided 2026-12-15 (option A): a 0/1 target normalised by zscore arrives as
        # two other values; every EMUSES normalisation keeps the order, so 1 -> larger.
        # Larger value 2 sits at positions 1, 2, 4.
        groups = select_extreme_subjects(np.array([1, 2, 2, 1, 2, 1.0]))
        assert groups.target_kind == "binary"
        assert groups.high.tolist() == [1, 2, 4]
        assert groups.low.tolist() == []

    def test_other_two_valued_target_warns_that_the_reading_is_an_assumption(self):
        # Chris's comment on the decision: say when something may change how the
        # values read. A 1/2 coding where 1 is the case would be read backwards.
        groups = select_extreme_subjects(np.array([-0.8, 1.2, 1.2, -0.8]))
        assert len(groups.warnings) == 1
        assert "not 0/1" in groups.warnings[0]
        assert "positive class" in groups.warnings[0]
        assert groups.metadata()["warnings"] == groups.warnings

    def test_ties_so_heavy_the_groups_overlap_raise(self):
        # 98 zeros: both cuts land on 0, high would be everyone and low 98 of them.
        scores = np.r_[np.zeros(98), 1.0, 2.0]
        with pytest.raises(ExtremeDefinitionError, match="share 98 subjects"):
            select_extreme_subjects(scores)

    def test_constant_target_raises(self):
        with pytest.raises(ExtremeDefinitionError, match="constant"):
            select_extreme_subjects(np.full(12, 3.5))

    def test_constant_apart_from_nan_raises(self):
        with pytest.raises(ExtremeDefinitionError, match="constant"):
            select_extreme_subjects(np.array([2.0, np.nan, 2.0, 2.0]))


class TestCutParsing:
    @pytest.mark.parametrize("cut, expected", [
        ("percentile:5", ("percentile", 5.0)),
        ("sd:2", ("sd", 2.0)),
        ("SD:1.5", ("sd", 1.5)),
    ])
    def test_valid(self, cut, expected):
        assert parse_cut(cut) == expected

    @pytest.mark.parametrize("cut", [
        "5", "percentile", "percentile:50", "percentile:0", "percentile:-1",
        "sd:0", "sd:-2", "z:2", "percentile:abc", "sd:nan", None,
    ])
    def test_invalid_raises(self, cut):
        with pytest.raises(ExtremeDefinitionError):
            parse_cut(cut)

    def test_two_dimensional_scores_raise(self):
        with pytest.raises(ExtremeDefinitionError, match="1-D"):
            select_extreme_subjects(np.zeros((5, 2)))


def test_metadata_is_json_ready():
    import json

    groups = select_extreme_subjects(np.arange(20.0))
    meta = groups.metadata()
    json.dumps(meta)
    assert meta["n_high"] == 1 and meta["n_low"] == 1
    assert meta["high_threshold"] == pytest.approx(18.05)


class TestGroupShare:
    """Decided 2026-12-15 (option A): keep tied subjects, flag a group over twice nominal."""

    def test_shares_are_recorded_against_the_nominal_share(self):
        # 0..19 at percentile:5: one subject on each side, 1/20 = 0.05 each.
        meta = select_extreme_subjects(np.arange(20.0), "percentile:5").metadata()
        assert meta["nominal_share"] == pytest.approx(0.05)
        assert meta["high_share"] == pytest.approx(0.05)
        assert meta["low_share"] == pytest.approx(0.05)
        assert meta["warnings"] == []

    def test_a_ceiling_over_twice_nominal_is_kept_and_flagged(self):
        # 0..79 then 20 subjects at the ceiling 100: the 95th percentile is 100, so all
        # 20 tied subjects are high (20/100 = 0.20 > 2 * 0.05). Low: 0..4 at or below
        # the 5th percentile 4.95, 5/100 = 0.05, not flagged.
        scores = np.r_[np.arange(80.0), np.full(20, 100.0)]
        groups = select_extreme_subjects(scores, "percentile:5")
        assert len(groups.high) == 20
        assert len(groups.low) == 5
        assert len(groups.warnings) == 1
        assert groups.warnings[0].startswith("the high group is 20 %")
        assert "20 of its 20 subjects are tied at 100" in groups.warnings[0]

    def test_a_floor_flags_the_low_group(self):
        # Mirror of the ceiling: 20 subjects at the floor -100, then 0..79. The 5th
        # percentile is -100, so all 20 tied subjects are low (20 %); high is 75..79,
        # 5 subjects, 5 %, not flagged.
        scores = np.r_[np.full(20, -100.0), np.arange(80.0)]
        groups = select_extreme_subjects(scores, "percentile:5")
        assert len(groups.low) == 20
        assert len(groups.warnings) == 1
        assert groups.warnings[0].startswith("the low group is 20 %")
        assert "tied at -100" in groups.warnings[0]

    def test_an_oversize_group_without_a_tie_does_not_claim_one(self):
        # 6 distinct scores: each cut takes 1 subject, 1/6 = 16.7 % > 10 %, no tie.
        groups = select_extreme_subjects(np.arange(1.0, 7.0), "percentile:5")
        assert len(groups.warnings) == 2
        assert all("no tie causes it" in w for w in groups.warnings)
        assert not any("ceiling" in w for w in groups.warnings)

    def test_an_sd_cut_flags_against_its_normal_tail_and_prints_it_readably(self):
        # 0..97 then 500, 500: mean 57.02, SD ~ 69.0; mean + 3 SD ~ 264, so high is
        # the two 500s, 2 % > 2 * 0.135 %. The nominal must not print as "0 %".
        scores = np.r_[np.arange(98.0), 500.0, 500.0]
        groups = select_extreme_subjects(scores, "sd:3")
        assert len(groups.high) == 2
        assert len(groups.warnings) == 1
        assert "nominal 0.135 % of sd:3" in groups.warnings[0]

    @pytest.mark.parametrize("p", [10, 15, 20, 30])
    def test_exactly_twice_nominal_is_not_flagged_at_other_cuts(self, p):
        # n = 100 distinct values plus a block at the top sized exactly 2p/100 of n:
        # build 100 - 2p distinct values then 2p tied at 1000. The high cut lands in
        # the block, so high = 2p subjects = exactly twice nominal: not flagged.
        scores = np.r_[np.arange(100.0 - 2 * p), np.full(2 * p, 1000.0)]
        groups = select_extreme_subjects(scores, f"percentile:{p}")
        assert len(groups.high) == 2 * p
        assert not any(w.startswith("the high group") for w in groups.warnings)

    def test_exactly_twice_nominal_is_not_flagged(self):
        # 0..17 then two at 50: 95th percentile (linear) of 20 values = 50, high is the
        # two tied subjects, 2/20 = 0.10 = exactly twice 0.05: not over, no flag.
        scores = np.r_[np.arange(18.0), 50.0, 50.0]
        groups = select_extreme_subjects(scores, "percentile:5")
        assert len(groups.high) == 2
        assert groups.warnings == []

    def test_sd_cut_nominal_share_is_the_normal_tail(self):
        # sd:2 -> one-sided normal tail beyond 2 SD = 0.02275 (to 4 digits).
        meta = select_extreme_subjects(np.arange(20.0), "sd:2").metadata()
        assert meta["nominal_share"] == pytest.approx(0.02275, abs=1e-4)

    def test_binary_target_has_no_nominal_share(self):
        meta = select_extreme_subjects(np.array([0, 1, 1, 0.0])).metadata()
        assert meta["nominal_share"] is None
        assert meta["high_share"] == pytest.approx(0.5)
