"""MDDB_get_project: the simulated-time field must carry the right unit.

MDDB's `totalTime` is in nanoseconds, not picoseconds. For MD-A001RE the API
returns totalTime=100.1 and its NAME says "Gromacs 100 ns MD ... (100 ns)";
the metadata LENGTH is 100 ns and FRAMESTEP (ns) * totalFrames == totalTime.
The wrapper exposed this value as `total_simulated_time_ps`, reporting a
100 ns run as 100 ps -- off by 1000x under the "total simulated time" the
tool's own description promises. The field is now `total_simulated_time_ns`.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.mddb_tool import MDDBTool

pytestmark = pytest.mark.unit


def _config():
    with open("src/tooluniverse/data/mddb_tools.json") as fh:
        return next(t for t in json.load(fh) if t["name"] == "MDDB_get_project")


def _run():
    # Shape mirrors the live MD-A001RE payload: totalTime is nanoseconds.
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "accession": "MD-A001RE",
        "metadata": {"NAME": "Gromacs 100 ns MD ... (100 ns)", "LENGTH": 100},
        "mdcount": 1,
        "totalTime": 100.1,
        "totalFrames": 1001,
        "totalSize": 356398672,
    }
    with patch("tooluniverse.mddb_tool.requests.get", return_value=response):
        return MDDBTool(_config()).run({"accession": "MD-A001RE"})


def test_simulated_time_is_reported_in_nanoseconds():
    """The nanosecond value is exposed under an ns-named key, not ps."""
    data = _run()["data"]
    # The nanosecond value must be present under a nanosecond-named key, and
    # the old picosecond name (off by 1000x) must be gone.
    assert data["total_simulated_time_ns"] == 100.1
    assert "total_simulated_time_ps" not in data


def test_return_schema_declares_the_nanosecond_field():
    """The return_schema lists the ns field and drops the old ps one."""
    properties = _config()["return_schema"]["oneOf"][0]["properties"]
    assert "total_simulated_time_ns" in properties
    assert "total_simulated_time_ps" not in properties
    assert set(_run()["data"]) <= set(properties)
