"""create_statistical_maps: one extreme-effects/ folder per target (decision B1).

Was "dual effects": a prediction-effects/ and a correlation-effects/ folder, each
choosing subjects from a percentile of its own grid. Once the observed target scores
choose the subjects, both folders would hold the same maps, so there is one.

The maps are computed for real (no mock of input_matrix_stat_map): the test that
matters here is that the saved map is the map OF THE SAVED GROUP, which a mock
cannot show.
"""

import json
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from emuses.tools.extreme_definition import ExtremeDefinitionError, select_extreme_subjects
from emuses.tools.region_statistical_analyzer import RegionStatisticalAnalyzer
from emuses.tools.stats_utils import input_matrix_stat_map

N_SUBJECTS = 60
COLUMNS = [f"f{i}" for i in range(6)]


@pytest.fixture
def data():
    rng = np.random.default_rng(3)
    scores = rng.normal(size=N_SUBJECTS)
    features = rng.normal(size=(N_SUBJECTS, len(COLUMNS)))
    features[:, 0] += 3.0 * scores  # feature 0 tracks the target
    embeddings = rng.random((N_SUBJECTS, 2))
    return scores, features, embeddings


def _run(analyzer, scores, features, embeddings, folder, cut="percentile:10"):
    return analyzer.create_statistical_maps(
        input_matrix=features,
        target_data={"target_0": scores},
        output_folder=Path(folder) / "target_0",
        input_type="spreadsheet",
        output_format_info=COLUMNS,
        training_embeddings=embeddings,
        cut=cut,
    )


def test_one_folder_with_the_groups_and_metadata(data):
    scores, features, embeddings = data
    with tempfile.TemporaryDirectory() as tmp:
        _run(RegionStatisticalAnalyzer(), scores, features, embeddings, tmp)
        target = Path(tmp) / "target_0"
        assert sorted(p.name for p in target.iterdir()) == ["extreme-effects"]
        folder = target / "extreme-effects"
        expected = select_extreme_subjects(scores, "percentile:10")
        np.testing.assert_array_equal(np.load(folder / "high_extreme_subjects.npy"), expected.high)
        np.testing.assert_array_equal(np.load(folder / "low_extreme_subjects.npy"), expected.low)

        meta = json.loads((folder / "metadata.json").read_text())
        definition = meta["extreme_definition"]
        assert definition["cut"] == "percentile:10"
        assert definition["n_high"] == len(expected.high) == 6
        assert definition["n_low"] == len(expected.low) == 6
        # The cut's value in the target's units: the 90th percentile of the scores.
        assert definition["high_threshold"] == pytest.approx(np.percentile(scores, 90))
        assert meta["maps_written"] == {"high": 1, "low": 1}


def test_the_saved_map_is_the_map_of_the_saved_group(data):
    scores, features, embeddings = data
    with tempfile.TemporaryDirectory() as tmp:
        _run(RegionStatisticalAnalyzer(), scores, features, embeddings, tmp)
        folder = Path(tmp) / "target_0" / "extreme-effects"
        for side in ("high", "low"):
            group = np.load(folder / f"{side}_extreme_subjects.npy")
            _, _, effect = input_matrix_stat_map(features, group, test_name="mann-whitney", n_cores=1)
            saved = pd.read_csv(folder / f"effect_size_map_target_0_cluster_{side}.csv")
            np.testing.assert_allclose(saved.values[0], effect)
        # And the signal is where it should be: feature 0 has the largest effect.
        high_map = pd.read_csv(folder / "effect_size_map_target_0_cluster_high.csv").values[0]
        assert np.argmax(np.abs(high_map)) == 0


def test_no_hdbscan_split_one_map_per_group(data):
    # Decision A (2026-12-09): no fresh clustering of the group. Exactly one map per side.
    scores, features, embeddings = data
    with tempfile.TemporaryDirectory() as tmp:
        _run(RegionStatisticalAnalyzer(), scores, features, embeddings, tmp)
        folder = Path(tmp) / "target_0" / "extreme-effects"
        maps = sorted(p.name for p in folder.glob("effect_size_map_*.csv"))
        assert maps == [
            "effect_size_map_target_0_cluster_high.csv",
            "effect_size_map_target_0_cluster_low.csv",
        ]


def test_binary_target_writes_only_the_positive_class(data):
    _, features, embeddings = data
    labels = (np.arange(N_SUBJECTS) % 3 == 0).astype(int)
    with tempfile.TemporaryDirectory() as tmp:
        _run(RegionStatisticalAnalyzer(), labels, features, embeddings, tmp)
        folder = Path(tmp) / "target_0" / "extreme-effects"
        assert np.load(folder / "high_extreme_subjects.npy").tolist() == np.flatnonzero(labels).tolist()
        assert np.load(folder / "low_extreme_subjects.npy").size == 0
        assert not (folder / "effect_size_map_target_0_cluster_low.csv").exists()
        meta = json.loads((folder / "metadata.json").read_text())
        assert meta["extreme_definition"]["target_kind"] == "binary"
        assert meta["maps_written"] == {"high": 1}


def test_a_constant_target_stops_rather_than_writing_a_guess(data):
    _, features, embeddings = data
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(ExtremeDefinitionError, match="constant"):
            _run(RegionStatisticalAnalyzer(), np.ones(N_SUBJECTS), features, embeddings, tmp)


def test_scores_and_features_of_different_lengths_are_refused(data):
    scores, features, embeddings = data
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(ValueError, match="same subjects"):
            _run(RegionStatisticalAnalyzer(), scores[:-1], features, embeddings, tmp)


def test_a_group_smaller_than_min_size_writes_no_map(data):
    scores, features, embeddings = data
    with tempfile.TemporaryDirectory() as tmp:
        # percentile:5 of 60 subjects keeps 3 per side; min size 4 refuses both.
        _run(RegionStatisticalAnalyzer(min_cluster_size=4), scores, features, embeddings, tmp,
             cut="percentile:5")
        folder = Path(tmp) / "target_0" / "extreme-effects"
        assert not list(folder.glob("effect_size_map_*"))
        meta = json.loads((folder / "metadata.json").read_text())
        assert meta["maps_written"] == {"high": 0, "low": 0}
        assert meta["extreme_definition"]["n_high"] == 3
