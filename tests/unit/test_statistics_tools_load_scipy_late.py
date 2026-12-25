"""A calculation pays for scipy only when it uses it.

Loading scipy.stats takes about 1.5 s of CPU and 55 MB. Dividing two numbers in
NCA_calculate_bioavailability paid for that.
"""

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from tooluniverse import drug_synergy_tool
from tooluniverse.nca_tool import _straight_line
from tooluniverse.survival_tool import SurvivalTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
RUN = """
import importlib, json, sys
module, config, arguments = sys.argv[1], *map(json.loads, sys.argv[2:])
tool = getattr(importlib.import_module("tooluniverse." + module), config["type"])
result = tool(config).run(arguments)
print(json.dumps([result["status"], [m for m in sys.modules if m.startswith("scipy")]]))
"""


@pytest.mark.parametrize(
    "module,name,may_load",
    [
        ("nca", "NCA_calculate_bioavailability", None),
        ("nca", "NCA_compute_parameters", None),
        ("nca", "NCA_fit_one_compartment", "scipy.optimize"),
        ("survival", "Survival_kaplan_meier", None),
        ("survival", "Survival_log_rank_test", None),
        ("survival", "Survival_cox_regression", "scipy.optimize"),
        ("drug_synergy", "DrugSynergy_calculate_bliss", None),
        ("drug_synergy", "DrugSynergy_calculate_loewe", "scipy.optimize"),
        ("dose_response", "DoseResponse_fit_curve", "scipy.optimize"),
    ],
)
def test_first_call_loads_only_what_it_uses(module, name, may_load):
    if may_load:
        pytest.importorskip("scipy")
    configs = ROOT / f"src/tooluniverse/data/{module}_tools.json"
    config = next(c for c in json.loads(configs.read_text()) if c["name"] == name)

    done = subprocess.run(
        [
            sys.executable,
            "-c",
            RUN,
            f"{module}_tool",
            json.dumps(config),
            json.dumps(config["test_examples"][0]),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT / "src",
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    status, loaded = json.loads(done.stdout.splitlines()[-1])

    assert status == "success"
    assert "scipy.stats" not in loaded
    if may_load is None:
        assert not loaded


def test_straight_line_equals_scipy():
    stats = pytest.importorskip("scipy.stats")
    rng = np.random.default_rng(4)
    for n in (2, 3, 8, 20):
        x = np.sort(rng.uniform(0, 48, n))
        y = 4 - 0.2 * x + rng.normal(size=n) / 5
        expected = stats.linregress(x, y)
        assert _straight_line(x, y) == pytest.approx(
            (expected.slope, expected.intercept, expected.rvalue), rel=1e-12
        )


def test_a_flat_line_has_no_correlation():
    slope, intercept, r = _straight_line(np.array([1.0, 2.0, 3.0]), np.full(3, 5.0))
    assert (slope, intercept, r) == (0.0, 5.0, 0.0)


def _survival(name, arguments):
    configs = ROOT / "src/tooluniverse/data/survival_tools.json"
    config = next(c for c in json.loads(configs.read_text()) if c["name"] == name)
    operation = config["parameter"]["properties"]["operation"]["default"]
    arguments = {"operation": operation, **arguments}
    return SurvivalTool(config).run(arguments)["data"]


@pytest.mark.parametrize("n,below", [(15, 1e-6), (200, 1e-60)])
def test_the_log_rank_tool_reports_a_small_p_value_and_not_zero(n, below):
    """Everyone in one group dies before anyone in the other does.

    p was rounded to six decimals, so all p-values below 5e-7 came out as 0.0.
    """
    stats = pytest.importorskip("scipy.stats")
    data = _survival(
        "Survival_log_rank_test",
        {
            "durations_a": list(range(1, n + 1)),
            "events_a": [1] * n,
            "durations_b": list(range(n + 1, 2 * n + 1)),
            "events_b": [1] * n,
        },
    )

    assert 0 < data["p_value"] < below
    # chi2_statistic is given to four decimals, which bounds the agreement.
    expected = stats.chi2.sf(data["chi2_statistic"], 1)
    assert data["p_value"] == pytest.approx(expected, rel=1e-4)


def test_cox_regression_reports_a_small_p_value_and_not_none():
    """p below 5e-5 was replaced by None, and beyond |z| = 8.2 it was lost."""
    pytest.importorskip("scipy")
    rng = np.random.default_rng(3)
    x = rng.normal(size=400)
    row = _survival(
        "Survival_cox_regression",
        {
            "durations": rng.exponential(np.exp(-1.2 * x)).tolist(),
            "event_observed": [1] * 400,
            "covariates": {"x": x.tolist()},
        },
    )["coefficients"][0]

    z = row["coefficient"] / (np.diff(np.log(row["hazard_ratio_95ci"]))[0] / 2 / 1.96)
    assert z > 9
    assert row["significant"] is True
    assert row["p_value"] == pytest.approx(math.erfc(z / math.sqrt(2)), rel=0.05)


def test_zip_without_scipy_names_scipy_and_not_the_data(monkeypatch):
    """It blamed the doses for the failed fit."""
    monkeypatch.setattr(drug_synergy_tool, "HAS_SCIPY", False)
    configs = ROOT / "src/tooluniverse/data/drug_synergy_tools.json"
    config = next(
        c
        for c in json.loads(configs.read_text())
        if c["name"] == "DrugSynergy_calculate_zip"
    )
    tool = drug_synergy_tool.DrugSynergyTool(config)

    assert "scipy is required" in tool.run(config["test_examples"][0])["error"]
