"""
Region-based statistical analysis functionality for statistical maps in HeatmapStage.

This module provides the RegionStatisticalAnalyzer class that implements two-stage filtering,
HDBSCAN clustering within high-confidence regions, and statistical analysis via input_matrix_stat_map.
"""

import json
import logging
from pathlib import Path
from typing import Dict, List

import hdbscan
import numpy as np
from scipy.ndimage import binary_erosion

from emuses.tools.stats_utils import input_matrix_stat_map
from emuses.tools.output_utils import save_statistical_maps
from emuses.tools.extreme_definition import DEFAULT_CUT, select_extreme_subjects

logger = logging.getLogger(__name__)


class RegionStatisticalAnalyzer:
    """
    Creates statistical maps using two-stage filtering and region-based clustering analysis.

    Executes AFTER prediction and correlation grid creation with sophisticated region detection.
    Supports two-stage threshold filtering, HDBSCAN clustering, and statistical analysis.

    Parameters
    ----------
    visualization_threshold : float, default=0.2
        Confidence threshold for initial visualization filtering.

        **This default is not calibrated, and was calibrated against nothing before.**
        Until 2026-09-06 the confidence it filters was a constant 1.0 at every grid
        point (see ``GridCreator.aggregate_confidence``), so 0.2 admitted everything and
        any value below 1.0 would have behaved identically. Step 3 gave the number a
        scale; it did not give this threshold a justification.

        What 0.2 now means: keep a grid point where
        ``agreement x variability >= 0.2``, in which ``agreement`` is the fraction of
        the training target's SD *not* spanned by disagreement between the CV folds at
        that point, and ``variability`` is one global scalar -- the fraction of the
        target's SD spanned by the ensemble surface across the whole grid. Measured on
        the swiss_roll regression fixture: variability 0.814, agreement 0.000-0.999,
        confidence 0.000-0.813 with mean 0.634, so 0.2 drops roughly the sparsest fifth.

        Note the consequence of ``variability`` being global: if the ensemble surface
        spans less than 0.2 of the target's SD, **nothing** passes this threshold at any
        agreement, because the whole map is multiplied below it. That is a cliff, not a
        gradient, and it is a property of the threshold being absolute while one factor
        is global. It costs nothing today -- ``visualization_threshold`` is read only by
        ``apply_two_stage_filtering``, reached only from ``create_region_statistical_maps``,
        which only the FastAPI service calls; the pipeline's own path
        (``create_statistical_maps``) never reads it: since decision B1 it selects
        subjects by their observed target scores, not by any grid value. Anyone wiring this into the pipeline has to resolve the cliff first.
    effect_size_threshold : float, default=0.5
        Prediction threshold for effect size filtering
    min_cluster_size : int, default=3
        Minimum cluster size for HDBSCAN clustering
    statistical_test : str, default="mann-whitney"
        Statistical test for input_matrix_stat_map. Options: "mann-whitney", "t-test"
    """

    VALID_STATISTICAL_TESTS = ["mann-whitney", "t-test"]

    def __init__(self,
                 visualization_threshold: float = 0.2,
                 effect_size_threshold: float = 0.5,
                 min_cluster_size: int = 3,
                 statistical_test: str = "mann-whitney"):
        # Validate thresholds
        if visualization_threshold < 0:
            raise ValueError("visualization_threshold must be non-negative")
        if effect_size_threshold < 0:
            raise ValueError("effect_size_threshold must be non-negative")
        if min_cluster_size <= 0:
            raise ValueError("min_cluster_size must be positive")

        # Validate statistical test
        if statistical_test not in self.VALID_STATISTICAL_TESTS:
            raise ValueError(f"Invalid statistical test: {statistical_test}. "
                             f"Valid tests: {self.VALID_STATISTICAL_TESTS}")

        self.visualization_threshold = visualization_threshold
        self.effect_size_threshold = effect_size_threshold
        self.min_cluster_size = min_cluster_size
        self.statistical_test = statistical_test

        logger.info(f"RegionStatisticalAnalyzer initialized with "
                    f"visualization_threshold={visualization_threshold}, "
                    f"effect_size_threshold={effect_size_threshold}, "
                    f"min_cluster_size={min_cluster_size}, "
                    f"statistical_test={statistical_test}")

    def apply_two_stage_filtering(self,
                                  grid_coords: np.ndarray,
                                  prediction_values: np.ndarray,
                                  confidence_values: np.ndarray) -> np.ndarray:
        """
        Apply two-stage threshold filtering for region selection.

        Implements visualization threshold (confidence) + effect size threshold (prediction)
        for identifying high-confidence regions suitable for clustering analysis.

        Parameters
        ----------
        grid_coords : np.ndarray
            Grid coordinates with shape (n_grid_points, 2)
        prediction_values : np.ndarray
            Prediction values with shape (n_grid_points,)
        confidence_values : np.ndarray
            Confidence values with shape (n_grid_points,)

        Returns
        -------
        np.ndarray
            Indices of grid points that pass both filtering stages
        """
        # Stage 1: Visualization threshold (confidence filtering)
        confidence_mask = confidence_values >= self.visualization_threshold

        # Stage 2: Effect size threshold (prediction filtering)
        effect_mask = prediction_values >= self.effect_size_threshold

        # Combine both filters
        combined_mask = confidence_mask & effect_mask
        filtered_indices = np.where(combined_mask)[0]

        logger.debug(f"Two-stage filtering: {len(filtered_indices)}/{len(grid_coords)} points passed")
        logger.debug(f"Confidence filter: {np.sum(confidence_mask)} points")
        logger.debug(f"Effect size filter: {np.sum(effect_mask)} points")

        return filtered_indices

    def perform_region_clustering(self, region_coords: np.ndarray) -> np.ndarray:
        """
        Perform HDBSCAN clustering within high-confidence regions.

        Applies density-based clustering to identify coherent regions within
        filtered coordinates for subsequent statistical analysis.

        Parameters
        ----------
        region_coords : np.ndarray
            Filtered region coordinates with shape (n_region_points, 2)

        Returns
        -------
        np.ndarray
            Cluster labels with shape (n_region_points,). Noise points have label -1
        """
        if len(region_coords) < self.min_cluster_size:
            logger.warning(f"Insufficient points for clustering: {len(region_coords)} < {self.min_cluster_size}")
            return np.full(len(region_coords), -1)

        logger.debug(f"Performing HDBSCAN clustering on {len(region_coords)} region points")

        # Create HDBSCAN clusterer
        clusterer = hdbscan.HDBSCAN(
            min_cluster_size=self.min_cluster_size,
            min_samples=1  # Use default min_samples = 1
        )

        # Fit clustering model
        clusterer.fit(region_coords)

        cluster_labels = clusterer.labels_
        n_clusters = len(set(cluster_labels)) - (1 if -1 in cluster_labels else 0)
        n_noise = list(cluster_labels).count(-1)

        logger.debug(f"HDBSCAN clustering result: {n_clusters} clusters, {n_noise} noise points")

        return cluster_labels

    def compute_statistical_analysis(self,
                                     input_matrix: np.ndarray,
                                     cluster_indices: List[np.ndarray]) -> Dict[str, Dict]:
        """
        Compute feature-space statistical analysis for clusters using input_matrix_stat_map.

        Performs statistical comparison for each cluster with ≥min_cluster_size points
        using input_matrix_stat_map to generate effect size maps.

        Parameters
        ----------
        input_matrix : np.ndarray
            Input matrix with shape (n_samples, n_features)
        cluster_indices : list of np.ndarray
            List of index arrays for each cluster

        Returns
        -------
        dict
            Statistical maps for each valid cluster
            Format: {"cluster_N": {"stat_map": array, "pval_map": array, "effect_size_map": array}}
        """
        statistical_maps = {}

        logger.debug(f"Computing statistical analysis for {len(cluster_indices)} clusters")

        for i, indices in enumerate(cluster_indices):
            if len(indices) < self.min_cluster_size:
                logger.debug(f"Skipping cluster {i}: {len(indices)} points < {self.min_cluster_size}")
                continue

            logger.debug(f"Processing cluster {i} with {len(indices)} points")

            try:
                # Compute statistical analysis using input_matrix_stat_map
                # Use n_cores=1 to avoid daemonic processes conflict in pipeline context
                stat_map, pval_map, effect_size_map = input_matrix_stat_map(
                    input_matrix,
                    indices,
                    test_name=self.statistical_test,
                    n_cores=1
                )

                statistical_maps[f"cluster_{i}"] = {
                    "stat_map": stat_map,
                    "pval_map": pval_map,
                    "effect_size_map": effect_size_map,
                    "cluster_indices": indices  # Store cluster indices for visualization
                }

                logger.debug(f"Cluster {i} effect size range: "
                             f"[{np.min(effect_size_map):.3f}, {np.max(effect_size_map):.3f}]")

            except Exception as e:
                logger.error(f"Failed to compute statistical analysis for cluster {i}: {e}")
                continue

        logger.info(f"Computed statistical analysis for {len(statistical_maps)} valid clusters")
        return statistical_maps

    def _extract_region_boundary_points(self, mask: np.ndarray) -> np.ndarray:
        """
        Extract boundary points from a binary mask using erosion-based approach.

        Parameters
        ----------
        mask : np.ndarray
            Binary mask of significant region

        Returns
        -------
        np.ndarray
            Array of boundary points with shape (n_points, 2)
        """
        if not np.any(mask):
            return np.array([]).reshape(0, 2)

        # Find boundary by eroding mask and taking difference
        eroded = binary_erosion(mask)
        boundary = mask & ~eroded

        # Get boundary coordinates
        boundary_points = np.column_stack(np.where(boundary))
        return boundary_points

    def _write_extreme_group_map(self, region_type: str, sample_indices: np.ndarray,
                                 training_embeddings: np.ndarray, input_matrix: np.ndarray,
                                 target_name: str, target_output: Path, input_type: str,
                                 output_format_info, target_scores: np.ndarray,
                                 heatmap_values) -> int:
        """Write ONE effect-size map for one extreme group (all its subjects).

        The group is compared against every other training subject (the reference group
        is still "everyone else"; D1 is undecided). There is no clustering of the group
        here: decision A (2026-12-09) dropped the fresh HDBSCAN that used to split it,
        because under the observed-score selection the group is spread over the whole
        morphospace. Splitting it into profiles is the frozen-clusterer piece (C1).

        Returns 1 if a map was written, 0 if the group was too small or the statistics
        failed (both logged).
        """
        if len(sample_indices) < self.min_cluster_size:
            logger.warning(
                f"{target_name}: {region_type} extreme group has {len(sample_indices)} "
                f"subjects, fewer than {self.min_cluster_size}; no {region_type} map written"
            )
            return 0

        statistical_maps = self.compute_statistical_analysis(input_matrix, [sample_indices])
        if not statistical_maps:
            logger.warning(f"{target_name}: no statistical map for the {region_type} group")
            return 0
        data = statistical_maps["cluster_0"]

        if heatmap_values is not None:
            try:
                self._generate_group_overlay_visualization(
                    heatmap_values, training_embeddings, target_scores, sample_indices,
                    target_name, region_type, target_output,
                )
            except Exception as e:
                logger.error(f"Failed to generate the {region_type} group overlay: {e}")

        save_statistical_maps(
            {region_type: data["effect_size_map"]},
            target_output,
            input_type,
            output_format_info,
            filename_prefix=f"effect_size_map_{target_name}",
            save_output=True,
            generate_plots=False
        )
        return 1

    def create_statistical_maps(self,
                                input_matrix: np.ndarray,
                                target_data: Dict[str, np.ndarray],
                                output_folder: Path,
                                input_type: str,
                                output_format_info,
                                training_embeddings: np.ndarray,
                                cut: str = DEFAULT_CUT,
                                heatmap_values=None) -> Dict:
        """Effect-size maps of the subjects at the extremes of each OBSERVED target.

        Decision B1: the subjects a map describes are chosen by thresholding their
        observed target scores (``select_extreme_subjects``), not by a percentile of
        the predicted grid surface. The grids stay as pictures. Because the selection
        no longer depends on the grid, the prediction and correlation grids would give
        the same subjects, so there is one folder per target, ``extreme-effects/``.

        Writes, per target, under ``target_<name>/extreme-effects/``:
        ``effect_size_map_<name>_cluster_high.*`` and ``..._cluster_low.*`` (one map
        per group; the ``cluster_`` infix comes from ``save_statistical_maps``),
        ``high_extreme_subjects.npy``, ``low_extreme_subjects.npy`` (indices into the
        training rows; low is empty for a two-valued target) and ``metadata.json`` with the
        cut, its value in the target's units and the group sizes.

        Parameters
        ----------
        input_matrix : np.ndarray
            Features of the prediction-training subjects, (n_subjects, n_features).
        target_data : dict
            {target_name: observed scores of the same subjects, same row order}.
        output_folder : Path
            The target folder (``.../target_0``) or a base folder.
        input_type, output_format_info
            Passed to ``save_statistical_maps``.
        training_embeddings : np.ndarray
            Coordinates of the same subjects; used only for the overlay pictures.
        cut : str
            ``percentile:P`` or ``sd:K``; see ``emuses.tools.extreme_definition``.
        heatmap_values : np.ndarray, optional
            The prediction grid, drawn under the group in the overlay picture. Never
            used to choose subjects.

        Raises
        ------
        ExtremeDefinitionError
            When a target cannot define an extreme group (constant, all NaN, or ties
            so heavy the high and low groups overlap). Not caught here: a map of a guessed group is worse than none.
        """
        output_folder = Path(output_folder)
        input_matrix = np.asarray(input_matrix)

        results = {
            'statistical_results': {},
            'analysis_metadata': {
                'selection': 'observed target scores (decision B1)',
                'cut': cut,
                'min_group_size': self.min_cluster_size,
                'statistical_test': self.statistical_test
            }
        }

        for target_name, target_scores in target_data.items():
            target_scores = np.asarray(target_scores)
            if len(target_scores) != len(input_matrix):
                raise ValueError(
                    f"{target_name}: {len(target_scores)} scores for {len(input_matrix)} "
                    f"feature rows. They must be the same subjects in the same order, or "
                    f"the maps describe the wrong people."
                )
            groups = select_extreme_subjects(target_scores, cut)
            logger.info(
                f"{target_name}: extreme groups by {cut} on the observed scores: "
                f"{len(groups.high)} high, {len(groups.low)} low of {groups.n_scored} scored"
            )
            for warning in groups.warnings:
                logger.warning(f"{target_name}: {warning}")

            if output_folder.name.startswith("target_"):
                target_output = output_folder / "extreme-effects"
            else:
                target_output = output_folder / f"target_{target_name}" / "extreme-effects"
            target_output.mkdir(parents=True, exist_ok=True)

            maps_written = {}
            for region_type, indices in (("high", groups.high), ("low", groups.low)):
                if region_type == "low" and groups.target_kind == "binary":
                    continue
                maps_written[region_type] = self._write_extreme_group_map(
                    region_type, indices, training_embeddings, input_matrix,
                    target_name, target_output, input_type, output_format_info,
                    target_scores, heatmap_values,
                )

            high_path = target_output / "high_extreme_subjects.npy"
            low_path = target_output / "low_extreme_subjects.npy"
            np.save(high_path, groups.high)
            np.save(low_path, groups.low)

            target_results = {
                'target_name': target_name,
                'extreme_definition': groups.metadata(),
                'maps_written': maps_written,
                'reference_group': 'every other training subject',
                'artifacts': {
                    'high_extreme_subjects': str(high_path),
                    'low_extreme_subjects': str(low_path),
                },
            }
            metadata_path = target_output / "metadata.json"
            with open(metadata_path, 'w') as f:
                json.dump(target_results, f, indent=2)
            target_results['artifacts']['metadata'] = str(metadata_path)
            results['statistical_results'][target_name] = target_results

        return results

    def create_region_statistical_maps(self,
                                       grid_coords: np.ndarray,
                                       prediction_values: np.ndarray,
                                       confidence_values: np.ndarray,
                                       input_matrix: np.ndarray,
                                       target_data: Dict[str, np.ndarray],
                                       output_folder: Path,
                                       input_type: str,
                                       output_format_info) -> Dict:
        """
        Main interface: Create region-based statistical maps for all targets.

        Implements complete workflow: two-stage filtering → region clustering → statistical analysis.
        Creates target_*/statistical-maps-*/ folder structure with artifacts.

        Parameters
        ----------
        grid_coords : np.ndarray
            Grid coordinates with shape (n_grid_points, 2)
        prediction_values : np.ndarray
            Prediction values with shape (n_grid_points,)
        confidence_values : np.ndarray
            Confidence values with shape (n_grid_points,)
        input_matrix : np.ndarray
            Input matrix with shape (n_samples, n_features)
        target_data : dict
            Target variable data {target_name: scores, ...}
        output_folder : Path
            Base output directory
        input_type : str
            Data format type for save_statistical_maps ('nifti', 'image', 'spreadsheet')
        output_format_info : various
            Format info for save_statistical_maps (affine, shape, columns)

        Returns
        -------
        dict
            Results with artifact paths and metadata for all targets
        """
        output_folder = Path(output_folder)
        results = {
            'statistical_results': {},
            'analysis_metadata': {
                'visualization_threshold': self.visualization_threshold,
                'effect_size_threshold': self.effect_size_threshold,
                'min_cluster_size': self.min_cluster_size,
                'statistical_test': self.statistical_test
            }
        }

        logger.info(f"Creating region-based statistical maps for {len(target_data)} targets")

        # Step 1: Apply two-stage filtering
        filtered_indices = self.apply_two_stage_filtering(
            grid_coords, prediction_values, confidence_values
        )

        if len(filtered_indices) == 0:
            logger.warning("No regions passed two-stage filtering")
            for target_name in target_data.keys():
                results['statistical_results'][target_name] = {
                    'clusters_analyzed': 0,
                    'message': 'No regions passed filtering thresholds'
                }
            return results

        # Step 2: Perform region clustering
        filtered_coords = grid_coords[filtered_indices]
        cluster_labels = self.perform_region_clustering(filtered_coords)

        # Extract cluster indices
        unique_clusters = set(cluster_labels)
        unique_clusters.discard(-1)  # Remove noise label
        cluster_indices = []
        for cluster_id in sorted(unique_clusters):
            cluster_mask = cluster_labels == cluster_id
            cluster_points = filtered_indices[cluster_mask]
            cluster_indices.append(cluster_points)

        logger.info(f"Found {len(cluster_indices)} clusters for statistical analysis")

        # Step 3: Process each target
        for target_name in target_data.keys():
            logger.info(f"Processing target: {target_name}")

            try:
                # Create target-specific output directory
                # Check if output_folder already contains target structure (e.g., .../target_0/)
                if output_folder.name.startswith(f"target_"):
                    # HeatmapStage already created target-specific folder
                    target_output = output_folder / "statistical-maps-prediction"
                else:
                    # Create target structure ourselves
                    target_output = output_folder / f"target_{target_name}" / "statistical-maps-prediction"
                target_output.mkdir(parents=True, exist_ok=True)

                # Compute statistical analysis
                statistical_maps = self.compute_statistical_analysis(input_matrix, cluster_indices)

                if statistical_maps:
                    # Extract effect size maps for save_statistical_maps
                    effect_size_maps = {
                        cluster_name: data["effect_size_map"]
                        for cluster_name, data in statistical_maps.items()
                    }

                    # Save statistical maps using save_statistical_maps
                    save_statistical_maps(
                        effect_size_maps,
                        target_output,
                        input_type,
                        output_format_info,
                        filename_prefix="region_effect_size",
                        save_output=True,
                        generate_plots=False
                    )

                    # Save metadata
                    metadata = {
                        'target_name': target_name,
                        'clusters_analyzed': len(statistical_maps),
                        'filtering_results': {
                            'total_grid_points': len(grid_coords),
                            'points_after_filtering': len(filtered_indices),
                            'clusters_found': len(cluster_indices),
                            'valid_clusters': len(statistical_maps)
                        },
                        'thresholds': {
                            'visualization_threshold': self.visualization_threshold,
                            'effect_size_threshold': self.effect_size_threshold,
                            'min_cluster_size': self.min_cluster_size
                        },
                        'statistical_analysis': {
                            'test_method': self.statistical_test,
                            'clusters': {
                                cluster_name: {
                                    'effect_size_range': [float(np.min(data["effect_size_map"])),
                                                          float(np.max(data["effect_size_map"]))],
                                    'mean_effect_size': float(np.mean(data["effect_size_map"])),
                                    'std_effect_size': float(np.std(data["effect_size_map"]))
                                }
                                for cluster_name, data in statistical_maps.items()
                            }
                        }
                    }

                    metadata_path = target_output / "statistical_analysis_metadata.json"
                    with open(metadata_path, 'w') as f:
                        json.dump(metadata, f, indent=2)

                    results['statistical_results'][target_name] = metadata
                else:
                    results['statistical_results'][target_name] = {
                        'clusters_analyzed': 0,
                        'message': 'No clusters met minimum size requirements'
                    }

                logger.info(f"Created statistical maps for target {target_name}")

            except Exception as e:
                logger.error(f"Failed to create statistical maps for target {target_name}: {e}")
                results['statistical_results'][target_name] = {'error': str(e)}
                continue

        logger.info(f"Completed region-based statistical analysis for {len(results['statistical_results'])} targets")
        return results

    def _generate_group_overlay_visualization(self, heatmap_values, training_embeddings,
                                              target_scores, sample_indices, target_name,
                                              region_type, target_output: Path):
        """Picture: the prediction grid with one extreme group highlighted on it."""
        from emuses.tools.heatmap_visualization import plot_prediction_cluster_overlay

        viz_folder = target_output / "cluster_visualizations"
        viz_folder.mkdir(exist_ok=True)
        filename = f"prediction_heatmap_{target_name}_{region_type}_extreme_overlay.png"
        plot_prediction_cluster_overlay(
            heatmap_values=heatmap_values,
            training_embeddings=training_embeddings,
            target_scores=target_scores,
            cluster_sample_indices=sample_indices,
            cluster_name=f"{region_type} extreme group",
            target_name=target_name,
            significance_type=region_type,
            output_path=viz_folder / filename,
            show_plot=False
        )
        logger.info(f"Generated group overlay: {filename}")
