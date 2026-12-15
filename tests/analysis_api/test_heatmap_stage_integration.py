"""
Test cases for HeatmapStage triple grid analysis integration.

One RegionStatisticalAnalyzer.create_statistical_maps call per target (decision B1).
"""

import unittest
import numpy as np
import pandas as pd
from pathlib import Path
from unittest.mock import Mock, patch
import tempfile
import shutil

from emuses.pipelines.heatmap_stage import HeatmapStage
from emuses.tools.grid_creator import HeatmapIntegrityError


class TestHeatmapStageTripleGridIntegration(unittest.TestCase):
    """Test the updated _execute_triple_grid_analysis method with dual analysis pattern."""

    @classmethod
    def setUpClass(cls):
        """Load real test data for validation."""
        project_root = Path(__file__).parent.parent.parent
        cls.features = pd.read_csv(project_root / 'test_data/features.csv', header=None).values
        cls.targets = pd.read_csv(project_root / 'test_data/regression_scores_multitarget.csv', header=None).values

    def setUp(self):
        """Set up test data."""
        # Create temporary directory for outputs
        self.temp_dir = tempfile.mkdtemp()
        self.output_folder = Path(self.temp_dir)
        
        # Use real data patterns
        # Embeddings (rescaled to 0-1 range as required for heatmaps)
        raw_embeddings = self.features[:100, :2]
        self.embeddings = (raw_embeddings - raw_embeddings.min(axis=0)) / (raw_embeddings.max(axis=0) - raw_embeddings.min(axis=0))
        
        # Target matrix (2 targets, scaled to [0, 1])
        target_col_1 = self.targets[:100, 0] if self.targets.shape[1] > 0 else self.features[:100, 0]
        target_col_2 = self.targets[:100, 1] if self.targets.shape[1] > 1 else self.features[:100, 1]
        # Scale to [0, 1] range
        target_col_1 = (target_col_1 - target_col_1.min()) / (target_col_1.max() - target_col_1.min())
        target_col_2 = (target_col_2 - target_col_2.min()) / (target_col_2.max() - target_col_2.min())
        self.target_matrix = np.column_stack([target_col_1, target_col_2])
        
        # Input matrix (scaled to [0, 1])
        base_input = np.tile(self.features[:100, :], (1, 5))[:, :500]  # Tile to get 500 features
        self.input_matrix = (base_input - base_input.min()) / (base_input.max() - base_input.min())
        
        # Mock context with trained models
        self.context = {
            "prediction_models": [
                {"target": "target_0", "model": "mock_model_0"},
                {"target": "target_1", "model": "mock_model_1"}
            ],
            "prediction_train_features": self.input_matrix
        }
        
        # Mock logger
        self.logger = Mock()
        
        # Create HeatmapStage instance with required parameters
        mock_config = Mock()
        mock_output_format_info = Mock()
        self.heatmap_stage = HeatmapStage(mock_config, mock_output_format_info)

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir)

    @patch('emuses.tools.region_statistical_analyzer.RegionStatisticalAnalyzer')
    @patch('emuses.tools.correlation_grid_creator.CorrelationGridCreator')
    @patch('emuses.tools.grid_creator.GridCreator')
    def test_an_integrity_error_escapes_the_stage(
            self, mock_grid_creator, mock_correlation_creator, mock_statistical_analyzer):
        """A map that would be WRONG must stop the run, not be logged and stepped over.

        This stage is written throughout to continue on partial functionality -- a missing
        component leaves an absent artifact, and an absent artifact is visible to whoever
        reads the output folder. A component that produces a plausible but incorrect map is
        the opposite: nothing downstream can tell. There are two broad handlers between
        GridCreator and the caller (per-target, and the whole triple-grid block, the latter
        carrying an explicit "Don't raise" comment); both have to let this class through, so
        this test goes through the stage rather than unit-testing either one.
        """
        mock_grid_instance = Mock()
        mock_grid_creator.return_value = mock_grid_instance
        mock_correlation_creator.return_value = Mock()
        mock_statistical_analyzer.return_value = Mock()
        mock_grid_instance.create_prediction_heatmaps.side_effect = HeatmapIntegrityError(
            "null level is in different units from the map it corrects"
        )

        with self.assertRaises(HeatmapIntegrityError):
            self.heatmap_stage._execute_triple_grid_analysis(
                context=self.context,
                embeddings=self.embeddings,
                target_matrix=self.target_matrix,
                output_folder=self.output_folder,
                logger=self.logger
            )

    def _run_with_mocked_grids(self, mock_grid_creator, mock_correlation_creator,
                               mock_statistical_analyzer, target_matrix, maps_error=None):
        mock_statistical_instance = Mock()
        mock_statistical_instance.create_statistical_maps.side_effect = maps_error
        mock_statistical_analyzer.return_value = mock_statistical_instance
        rng = np.random.default_rng(0)
        grid_coords = rng.random((10000, 2))
        self.corrected_values = rng.random(10000)
        mock_grid_creator.return_value.create_prediction_heatmaps.return_value = {
            'grid_coordinates': grid_coords, 'corrected_values': self.corrected_values,
        }
        mock_correlation_creator.return_value.create_correlation_heatmaps.return_value = {
            'grid_coordinates': grid_coords,
            'pearson_correlation': 2 * rng.random(10000) - 1,
        }
        self.heatmap_stage._execute_triple_grid_analysis(
            context=self.context,
            embeddings=self.embeddings,
            target_matrix=target_matrix,
            output_folder=self.output_folder,
            logger=self.logger
        )
        return mock_statistical_instance.create_statistical_maps.call_args_list

    @patch('emuses.tools.region_statistical_analyzer.RegionStatisticalAnalyzer')
    @patch('emuses.tools.correlation_grid_creator.CorrelationGridCreator')
    @patch('emuses.tools.grid_creator.GridCreator')
    def test_one_statistical_maps_call_per_target(self, mock_grid_creator, mock_correlation_creator, mock_statistical_analyzer):
        """Decision B1: one call per target, not one per grid.

        The prediction and correlation grids no longer choose the subjects, so two calls
        would write the same maps twice under two names.
        """
        calls = self._run_with_mocked_grids(
            mock_grid_creator, mock_correlation_creator, mock_statistical_analyzer,
            self.target_matrix,
        )
        self.assertEqual(len(calls), self.target_matrix.shape[1])
        for _, kwargs in calls:
            self.assertNotIn('significance_values', kwargs)
            self.assertNotIn('grid_coords', kwargs)
            self.assertNotIn('significance_source', kwargs)
            self.assertEqual(kwargs['cut'], 'percentile:5')

    @patch('emuses.tools.region_statistical_analyzer.RegionStatisticalAnalyzer')
    @patch('emuses.tools.correlation_grid_creator.CorrelationGridCreator')
    @patch('emuses.tools.grid_creator.GridCreator')
    def test_a_target_that_cannot_define_extremes_stops_the_run(
            self, mock_grid_creator, mock_correlation_creator, mock_statistical_analyzer):
        """Every other statistical-maps failure is logged and the run goes on. This one
        must not be: a run that exits 0 with no maps reads as a run with maps."""
        from emuses.tools.extreme_definition import ExtremeDefinitionError
        with self.assertRaises(ExtremeDefinitionError):
            self._run_with_mocked_grids(
                mock_grid_creator, mock_correlation_creator, mock_statistical_analyzer,
                self.target_matrix, maps_error=ExtremeDefinitionError("constant target"),
            )

    @patch('emuses.tools.region_statistical_analyzer.RegionStatisticalAnalyzer')
    @patch('emuses.tools.correlation_grid_creator.CorrelationGridCreator')
    @patch('emuses.tools.grid_creator.GridCreator')
    def test_the_selection_gets_the_observed_scores_and_the_grid_only_as_a_picture(
            self, mock_grid_creator, mock_correlation_creator, mock_statistical_analyzer):
        calls = self._run_with_mocked_grids(
            mock_grid_creator, mock_correlation_creator, mock_statistical_analyzer,
            self.target_matrix,
        )
        for idx, (_, kwargs) in enumerate(calls):
            name = f"target_{idx}"
            self.assertEqual(list(kwargs['target_data']), [name])
            np.testing.assert_array_equal(kwargs['target_data'][name], self.target_matrix[:, idx])
            np.testing.assert_array_equal(kwargs['input_matrix'], self.input_matrix)
            np.testing.assert_array_equal(kwargs['training_embeddings'], self.embeddings)
            np.testing.assert_array_equal(kwargs['heatmap_values'], self.corrected_values)
