"""Fixtures for the numerical regression suite.

The suite runs the pipeline once per dataset, extracts the metrics, and
**deletes the run folder immediately**. Root sits at ~90% and a previous session
filled it, producing 40 spurious "No space left on device" failures.
"""

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from regression_config import DATASETS, REGRESSION_CONFIG, run_pipeline
from regression_metrics import extract_metrics
from extreme_groups_extract import extract_extreme_groups
from regression_provenance import collect_provenance, describe_environment_drift

BASELINE_DIR = Path(__file__).resolve().parent / "baselines"

# `--regen-baselines` is registered in tests/conftest.py, not here, and must stay there.
# pytest honours pytest_addoption only from *initial* conftests, and with `testpaths = tests`
# this file is not one under a bare `pytest`. Declaring it here read as tidy - the flag next to
# the fixtures that use it - and silently disabled this entire suite in every whole-tree run
# for as long as it stood. See tests/test_pytest_option_registration.py, which fails if it
# comes back.


@pytest.fixture(scope="session")
def regenerating(pytestconfig):
    return pytestconfig.getoption("--regen-baselines")


# Filled by regression_results from the same runs, before their folders are deleted.
# Separate from the metrics because nothing here is compared to a baseline.
EXTREME_GROUPS = {}


@pytest.fixture(scope="session")
def extreme_groups(regression_results):
    """Per dataset, what ``extract_extreme_groups`` read from the run folder."""
    return EXTREME_GROUPS


@pytest.fixture(scope="session")
def regression_results(regenerating):
    """Run each dataset once, keep only the metrics.

    Session-scoped because a run costs 25-34 s and every assertion in the suite
    reads from the same one.
    """
    workdir = Path(tempfile.mkdtemp(prefix="emuses_regression_"))
    results = {}
    try:
        for dataset in DATASETS:
            out_dir = workdir / dataset
            run_pipeline(dataset, out_dir)
            results[dataset] = extract_metrics(out_dir)
            EXTREME_GROUPS[dataset] = extract_extreme_groups(out_dir)
            shutil.rmtree(out_dir, ignore_errors=True)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    if regenerating:
        BASELINE_DIR.mkdir(parents=True, exist_ok=True)
        for dataset, metrics in results.items():
            payload = {
                "config": REGRESSION_CONFIG,
                "provenance": collect_provenance(),
                "metrics": metrics,
            }
            path = BASELINE_DIR / f"{dataset}.json"
            path.write_text(json.dumps(payload, indent=2, sort_keys=True))
            print(f"\nregenerated baseline: {path}")

    return results


@pytest.fixture(scope="session")
def baselines(regenerating):
    """Load the pinned baselines. A missing one fails; it is never created silently.

    Creating a baseline on demand would let the suite ratchet to whatever the
    code currently does, which is the failure mode a regression suite exists to
    prevent.

    Returns nothing while regenerating: this is session-scoped, so it is set up
    at the first test, before ``regression_results`` has written anything.
    """
    if regenerating:
        return {}

    loaded = {}
    for dataset in DATASETS:
        path = BASELINE_DIR / f"{dataset}.json"
        if not path.exists():
            pytest.fail(
                f"No baseline at {path}. Regenerate deliberately with:\n"
                f"    pytest tests/regression --regen-baselines\n"
                "and say in the commit message what moved the numbers and why."
            )
        loaded[dataset] = json.loads(path.read_text())
    return loaded


@pytest.fixture(scope="session")
def environment_note(baselines):
    """Per-dataset description of how this machine differs from the baseline's.

    Appended to every numerical assertion message; index it by dataset.

    Keyed per dataset rather than computed once from the first baseline, even
    though a regeneration writes them all in one run and they therefore agree.
    The single-value version read whichever dataset sorted first, so perturbing
    any *other* baseline's provenance changed nothing and the note kept
    reporting "identical" -- a check that silently does nothing, reporting
    success. Caught by perturbing it, which is the only way that class of bug
    ever is.
    """
    if not baselines:  # regenerating; there is nothing to compare against
        return {dataset: "" for dataset in DATASETS}
    return {
        dataset: describe_environment_drift(payload.get("provenance"))
        for dataset, payload in baselines.items()
    }
