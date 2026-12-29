"""OpenTopoData_get_elevation must query the DEM dataset it was asked for.

The endpoint was pinned to ``https://api.opentopodata.org/v1/srtm30m`` while
the tool declared a ``dataset`` parameter. OpenTopoData selects the model in
the path, not with a query parameter, so the declared filter was sent as an
ignored ``?dataset=`` and every answer came from srtm30m. Measured live on
2026-12-29 at Death Valley (36.455556,-116.866667):

    dataset=ned10m  -> {"dataset": "srtm30m", "elevation": -51.0}
    dataset=aster   -> {"dataset": "srtm30m", "elevation": -51.0}
    dataset=<junk>  -> {"dataset": "srtm30m", "elevation": -51.0}

while the service itself answers -50.79 m for ned10m and -78.0 m for etopo1 at
the same point, so the ignored filter changed the number as well as the label.
Two of the documented slugs ('aster', 'eudem') are not the ones the service
serves either ('aster30m', 'eudem25m').
"""

import json
from pathlib import Path

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parent.parent.parent
    / "src/tooluniverse/data/opentopodata_tools.json"
)


def _config():
    return json.loads(CONFIG_PATH.read_text())[0]


class _FakeResponse:
    def __init__(self, url):
        self.status_code = 200
        self._payload = {"results": [], "status": "OK"}
        self.text = json.dumps(self._payload)
        self.headers = {"content-type": "application/json"}
        self.url = url

    def json(self):
        return self._payload


def _request(arguments):
    tool = BaseRESTTool(_config())
    captured = {}
    import tooluniverse.base_rest_tool as mod

    original = mod.request_with_retry

    def fake_request(session, method, url, **kwargs):
        captured["url"] = url
        captured["params"] = kwargs.get("params", {})
        return _FakeResponse(url)

    mod.request_with_retry = fake_request
    try:
        tool.run(dict(arguments))
    finally:
        mod.request_with_retry = original
    return captured


DEATH_VALLEY = "36.455556,-116.866667"


@pytest.mark.parametrize("dataset", ["ned10m", "etopo1", "eudem25m", "gebco2020"])
def test_the_requested_dataset_is_the_one_queried(dataset):
    """The requested dataset is the path segment the request is sent to."""
    captured = _request({"locations": DEATH_VALLEY, "dataset": dataset})
    assert captured["url"] == f"https://api.opentopodata.org/v1/{dataset}"
    assert "dataset" not in captured["params"], (
        "OpenTopoData selects the model in the path; a dataset query parameter "
        "is dropped on the floor"
    )


def test_srtm30m_is_still_the_default():
    """Omitting dataset keeps the previous default model."""
    captured = _request({"locations": DEATH_VALLEY})
    assert captured["url"] == "https://api.opentopodata.org/v1/srtm30m"


def test_the_documented_slugs_are_the_ones_the_service_serves():
    """The slugs named in the parameter description are real ones.

    'aster' and 'eudem' are not datasets api.opentopodata.org serves; it answers
    them with HTTP 400 "Dataset 'aster' not in config.".
    """
    description = _config()["parameter"]["properties"]["dataset"]["description"]
    for slug in ("srtm30m", "srtm90m", "aster30m", "ned10m", "eudem25m", "mapzen"):
        assert f"'{slug}'" in description
    assert "'aster'" not in description
    assert "'eudem'" not in description
