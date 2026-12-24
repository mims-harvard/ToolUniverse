"""A calculation pays for scipy only when it uses it.

Loading scipy.stats takes about 1.5 s of CPU and 55 MB. Dividing two numbers in
NCA_calculate_bioavailability paid for that.
"""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from tooluniverse.nca_tool import _straight_line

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


@pytest.mark.unit
def test_the_log_rank_p_value_does_not_cancel_to_zero():
    """A p-value small enough to matter must not arrive as 0.0.

    1 - erf(sqrt(chi2/2)) is exactly 0.0 from a chi2 near 75 upward, so a
    strongly separated pair of curves was reported with p = 0.0, which has no
    logarithm. erfc computes the same complement directly and agrees with
    scipy.stats.chi2.sf to 6e-14 relative down to 1e-306.
    """
    import math

    assert 1 - math.erf(math.sqrt(100 / 2)) == 0.0
    assert math.erfc(math.sqrt(100 / 2)) == pytest.approx(1.52397060483e-23, rel=1e-9)
    assert math.erfc(math.sqrt(3.84 / 2)) == pytest.approx(0.0500435212487, rel=1e-9)
