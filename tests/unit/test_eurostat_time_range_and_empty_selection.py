"""Eurostat must honour a documented year range and not pass off nothing as data.

Two failures, both measured live on 2026-12-29 against
https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/une_rt_a:

* ``time`` was documented as taking ``'2015:2022'``; sent as a plain ``time``
  parameter the service answers HTTP 400 ``"Invalid value for 'time'
  parameter."``. A range is expressed with ``sinceTimePeriod`` /
  ``untilTimePeriod``, and several periods with a repeated ``time``.
* ``geo='DEU'`` -- alpha-3 where Eurostat uses alpha-2 -- answered
  ``{"status": "success", ... "value": {}}`` with the geo dimension's category
  index empty, exactly like ``geo='XX'`` and unlike ``geo='DE'`` (72
  observations). A wrong country code and a country with no observations were
  the same answer.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parent.parent.parent / "src/tooluniverse/data/eurostat_tools.json"
)


def _config():
    return json.loads(CONFIG_PATH.read_text())[0]


def _tool():
    from tooluniverse.tool_registry import get_tool_registry

    config = _config()
    try:
        # Importing registers the class; on a tree that has no subclass yet the
        # fall-back below makes the assertions, not the import, what fails.
        import tooluniverse.eurostat_tool  # noqa: F401
    except ImportError:
        pass

    registry = get_tool_registry()
    cls = registry.get(config["type"])
    if cls is None:  # pragma: no cover - only on a tree without the subclass
        from tooluniverse.base_rest_tool import BaseRESTTool as cls
    return cls(config)


class _FakeResponse:
    def __init__(self, payload, url):
        self.status_code = 200
        self._payload = payload
        self.text = json.dumps(payload)
        self.headers = {"content-type": "application/json"}
        self.url = url

    def json(self):
        return self._payload


def _jsonstat(values, geo_index, time_index):
    return {
        "version": "2.0",
        "class": "dataset",
        "label": "Unemployment by sex and age - annual data",
        "source": "ESTAT",
        "value": values,
        "id": ["geo", "time"],
        "size": [len(geo_index), len(time_index)],
        "dimension": {
            "geo": {"label": "Geopolitical entity", "category": {"index": geo_index}},
            "time": {"label": "Time", "category": {"index": time_index}},
        },
    }


def _run(arguments, payload):
    tool = _tool()
    captured = {}
    import tooluniverse.base_rest_tool as mod

    original = mod.request_with_retry

    def fake_request(session, method, url, **kwargs):
        captured["url"] = url
        captured["params"] = kwargs.get("params", {})
        return _FakeResponse(payload, url)

    mod.request_with_retry = fake_request
    try:
        result = tool.run(dict(arguments))
    finally:
        mod.request_with_retry = original
    return result, captured


ONE_ROW = _jsonstat({"0": 3.1}, {"DE": 0}, {"2022": 0})


def test_a_year_range_is_sent_as_since_and_until():
    """'2015:2022' reaches Eurostat as sinceTimePeriod/untilTimePeriod."""
    _, captured = _run(
        {"datasetCode": "une_rt_a", "geo": "DE", "time": "2015:2022"}, ONE_ROW
    )
    params = captured["params"]
    assert params.get("sinceTimePeriod") == "2015"
    assert params.get("untilTimePeriod") == "2022"
    assert "time" not in params, "Eurostat answers a 'a:b' time with HTTP 400"


def test_several_periods_are_sent_as_a_repeated_time_parameter():
    """'2015,2018' becomes two time values, which the service accepts."""
    _, captured = _run(
        {"datasetCode": "une_rt_a", "geo": "DE", "time": "2015,2018"}, ONE_ROW
    )
    assert captured["params"]["time"] == ["2015", "2018"]


def test_one_period_is_still_sent_as_one_value():
    """A single period is unchanged."""
    _, captured = _run(
        {"datasetCode": "une_rt_a", "geo": "DE", "time": "2022"}, ONE_ROW
    )
    assert captured["params"]["time"] == "2022"
    assert "sinceTimePeriod" not in captured["params"]


def test_several_countries_are_sent_as_a_repeated_geo_parameter():
    """'DE,FR' selects both countries instead of one unknown code."""
    _, captured = _run({"datasetCode": "une_rt_a", "geo": "DE,FR"}, ONE_ROW)
    assert captured["params"]["geo"] == ["DE", "FR"]


def test_a_code_the_dataset_does_not_hold_is_an_error():
    """An alpha-3 country code is an error, not an empty success."""
    empty = _jsonstat({}, {}, {"2022": 0})
    result, _ = _run({"datasetCode": "une_rt_a", "geo": "DEU", "time": "2022"}, empty)
    assert result["status"] == "error"
    assert "geo" in result["error"]
    assert result["count"] == 0


def test_a_real_combination_with_no_observation_says_so_differently():
    """Every filter matched but the cell is empty: a different, honest message."""
    empty = _jsonstat({}, {"DE": 0}, {"2022": 0})
    result, _ = _run({"datasetCode": "une_rt_a", "geo": "DE", "time": "2022"}, empty)
    assert result["status"] == "error"
    assert "no observation" in result["error"]
    assert "geo" not in result["error"].split("observations.")[-1]


def test_observations_are_counted():
    """A real answer reports how many observations it carries."""
    payload = _jsonstat({"0": 3.1, "1": 7.3}, {"DE": 0}, {"2021": 0, "2022": 1})
    result, _ = _run({"datasetCode": "une_rt_a", "geo": "DE"}, payload)
    assert result["status"] == "success"
    assert result["count"] == 2
