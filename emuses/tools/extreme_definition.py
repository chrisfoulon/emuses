"""Which subjects an effect-size map describes: the extremes of the observed target.

Decision B1 (``dev-docs/methodology/heatmaps_clusters_and_effect_size_maps.md``,
2026-09-08): the subjects that enter a map are chosen by thresholding their
**observed** target scores, not by the 5th/95th percentile of the predicted grid
surface. The grid is a picture of the model; it no longer chooses subjects.

Two cuts, both computed on the scores this function is given (the
prediction-training subjects):

``percentile:P``  high = scores at or above the (100 - P)th percentile, low = at or
                  below the Pth. The default is ``percentile:5``.
``sd:K``          high = scores at or above mean + K * SD, low = at or below
                  mean - K * SD (sample SD, ``ddof=1``).

Both are invariant to an affine rescale of the scores, so it does not matter whether
the scores were normalised before reaching here. A normative reference in raw units
(part 2 of the plan) is the case where it would.

Ties at a cut are all kept: every subject whose score equals the cut value is in the
group. NaN scores (a subject with no value for this target) are never in a group and
do not count toward the cut.

A 0/1 target (one-vs-rest classification) is not thresholded: a percentile of a 0/1
vector picks an arbitrary subset of one class. High is the positive class, and there
is no low group. Any other two-valued target raises, because which value is
"positive" is not something this function can know.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

DEFAULT_CUT = "percentile:5"

CUT_KINDS = ("percentile", "sd")


class ExtremeDefinitionError(ValueError):
    """The target cannot define an extreme group, and returning one would be a guess."""


@dataclass(frozen=True)
class ExtremeGroups:
    """The selected subjects for one target, and what selected them.

    ``high`` and ``low`` are indices into the scores the selection was computed on.
    ``low`` is empty for a binary target. The thresholds are in the units of those
    scores (``None`` for a binary target, where nothing is thresholded).
    """

    high: np.ndarray
    low: np.ndarray
    cut: str
    target_kind: str  # "continuous" or "binary"
    high_threshold: Optional[float]
    low_threshold: Optional[float]
    n_scored: int
    notes: list = field(default_factory=list)

    def metadata(self) -> dict:
        """JSON-ready description, for ``metadata.json``."""
        return {
            "cut": self.cut,
            "target_kind": self.target_kind,
            "high_threshold": self.high_threshold,
            "low_threshold": self.low_threshold,
            "threshold_units": "the target scores as the heatmap stage optimised them",
            "n_scored": self.n_scored,
            "n_high": int(len(self.high)),
            "n_low": int(len(self.low)),
            "notes": list(self.notes),
        }


def parse_cut(cut: str) -> tuple[str, float]:
    """``"percentile:5"`` -> ``("percentile", 5.0)``. Raises on anything else."""
    if not isinstance(cut, str) or ":" not in cut:
        raise ExtremeDefinitionError(
            f"cut must look like 'percentile:5' or 'sd:2', got {cut!r}"
        )
    kind, _, value = cut.partition(":")
    kind = kind.strip().lower()
    if kind not in CUT_KINDS:
        raise ExtremeDefinitionError(
            f"unknown cut kind {kind!r} in {cut!r}; known kinds: {', '.join(CUT_KINDS)}"
        )
    try:
        number = float(value)
    except ValueError as exc:
        raise ExtremeDefinitionError(f"cut value in {cut!r} is not a number") from exc
    if not np.isfinite(number):
        raise ExtremeDefinitionError(f"cut value in {cut!r} is not finite")
    if kind == "percentile" and not (0.0 < number < 50.0):
        raise ExtremeDefinitionError(
            f"a percentile cut must be strictly between 0 and 50, got {number} "
            f"(at 50 the high and low groups would overlap)"
        )
    if kind == "sd" and number <= 0.0:
        raise ExtremeDefinitionError(f"an SD cut must be positive, got {number}")
    return kind, number


def select_extreme_subjects(scores, cut: str = DEFAULT_CUT) -> ExtremeGroups:
    """Indices of the high and low extremes of one target's observed scores.

    Parameters
    ----------
    scores : array-like, shape (n_subjects,)
        Observed target scores of the prediction-training subjects, in the order of
        the embedding and feature rows. NaN means "no score for this subject".
    cut : str
        ``"percentile:P"`` (0 < P < 50) or ``"sd:K"`` (K > 0). Default ``percentile:5``.

    Returns
    -------
    ExtremeGroups

    Raises
    ------
    ExtremeDefinitionError
        If the scores are all NaN, constant, two-valued but not 0/1, or the cut is
        malformed. A definition never returns nothing silently.
    """
    kind, value = parse_cut(cut)
    scores = np.asarray(scores, dtype=float)
    if scores.ndim != 1:
        raise ExtremeDefinitionError(
            f"scores must be one target (1-D), got shape {scores.shape}"
        )

    scored = np.isfinite(scores)
    n_scored = int(scored.sum())
    if n_scored == 0:
        raise ExtremeDefinitionError(
            "every score is NaN (or infinite): there is no observed target to take "
            "extremes of"
        )

    values = np.unique(scores[scored])
    if len(values) == 1:
        raise ExtremeDefinitionError(
            f"the target is constant ({values[0]!r} for all {n_scored} scored "
            f"subjects): it has no extremes"
        )

    if len(values) == 2:
        if set(values.tolist()) == {0.0, 1.0}:
            high = np.flatnonzero(scored & (scores == 1.0))
            return ExtremeGroups(
                high=high,
                low=np.array([], dtype=int),
                cut=cut,
                target_kind="binary",
                high_threshold=None,
                low_threshold=None,
                n_scored=n_scored,
                notes=[
                    "0/1 target: high is the positive class, no low group; the cut "
                    "was not applied"
                ],
            )
        raise ExtremeDefinitionError(
            f"the target takes exactly two values {values.tolist()}; only a 0/1 target "
            f"has a defined positive class. A percentile or SD cut on a two-valued "
            f"target would pick an arbitrary subset of one value. Recode it as 0/1."
        )

    finite = scores[scored]
    if kind == "percentile":
        high_threshold = float(np.percentile(finite, 100.0 - value))
        low_threshold = float(np.percentile(finite, value))
    else:
        mean = float(np.mean(finite))
        sd = float(np.std(finite, ddof=1))
        high_threshold = mean + value * sd
        low_threshold = mean - value * sd

    # Comparisons with NaN are False, so unscored subjects never enter a group.
    with np.errstate(invalid="ignore"):
        high = np.flatnonzero(scores >= high_threshold)
        low = np.flatnonzero(scores <= low_threshold)

    overlap = np.intersect1d(high, low)
    if len(overlap):
        raise ExtremeDefinitionError(
            f"the high and low groups share {len(overlap)} subjects: the cut {cut!r} "
            f"falls inside a block of tied scores (high >= {high_threshold:g}, "
            f"low <= {low_threshold:g}), so the groups are not extremes. Use a "
            f"target with more distinct values or a narrower cut."
        )

    notes = []
    if len(high) == 0:
        notes.append("no subject reaches the high cut")
    if len(low) == 0:
        notes.append("no subject reaches the low cut")

    return ExtremeGroups(
        high=high,
        low=low,
        cut=cut,
        target_kind="continuous",
        high_threshold=high_threshold,
        low_threshold=low_threshold,
        n_scored=n_scored,
        notes=notes,
    )
