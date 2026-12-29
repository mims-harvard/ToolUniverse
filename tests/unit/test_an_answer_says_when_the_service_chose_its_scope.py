"""A default window the caller never asked for has to be stated in the answer.

The row axis as #824 closed it is about a page of a known total. This is the
other shape: the SERVICE applied a default filter that bounds the answer, and
neither the arguments nor the response said what it was.

Measured live 2026-12-29 against the DONKI configs' own endpoint. With no
arguments:

* ``NASA_DONKI_get_solar_flares`` answered 7 flares spanning 2026-12-02 to
  2026-12-29 -- DONKI's own ~30-day window -- as ``status: success``,
  ``count: 7``, with nothing bounding it. The same month-long window asked
  explicitly for 2024-05 answers 181.
* ``NASA_DONKI_get_solar_energetic_particles`` answered ``count: 0``. "No solar
  energetic particle events" and "none in the last 30 days" are different
  answers and only the second is true.

Five of the six DONKI tools did not mention the window in their descriptions at
all; the sixth mentioned it only as a property of the request. None of the six
said it in the answer, where a caller reads the number.

``fields.unrequested_scope_note`` is the general mechanism, so the tests cover
both it and its wiring.
"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

_CONFIG = Path(__file__).parents[2] / "src/tooluniverse/data/nasa_donki_tools.json"


def _configs():
    return json.loads(_CONFIG.read_text())


def _flare_config():
    return next(
        item for item in _configs() if item["name"] == "NASA_DONKI_get_solar_flares"
    )


def _patch(monkeypatch, rows):
    def request(session, method, url, **kwargs):
        response = Mock(status_code=200, text="")
        response.json.return_value = rows
        return response

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)


@pytest.mark.parametrize("config", _configs(), ids=lambda c: c["name"])
def test_every_donki_tool_opts_into_the_scope_note(config):
    scope = config["fields"]["unrequested_scope_note"]
    assert scope["parameters"] == ["startDate", "endDate"]
    assert "most recent 30 days" in scope["note"]
    # A zero is the case the note exists for.
    assert "zero included" in scope["note"]


@pytest.mark.parametrize("config", _configs(), ids=lambda c: c["name"])
def test_every_donki_description_states_the_default_window(config):
    assert "default window" in config["description"]
    assert "60 days" in config["description"]
    for name in ("startDate", "endDate"):
        assert "60 days" in config["parameter"]["properties"][name]["description"]


def test_a_defaulted_window_is_reported_on_the_answer(monkeypatch):
    _patch(monkeypatch, [{"flrID": "x", "beginTime": "2026-12-02T14:58Z"}])
    result = BaseRESTTool(_flare_config()).run({})
    assert result["status"] == "success"
    assert result["scope_defaulted_by_service"] == ["startDate", "endDate"]
    assert "most recent 30 days" in result["scope_note"]


def test_an_empty_answer_is_reported_as_a_window_not_as_absence(monkeypatch):
    _patch(monkeypatch, [])
    result = BaseRESTTool(_flare_config()).run({})
    assert result["count"] == 0
    assert result["scope_defaulted_by_service"] == ["startDate", "endDate"]


def test_a_half_stated_window_names_the_half_the_service_chose(monkeypatch):
    _patch(monkeypatch, [{"flrID": "x"}])
    result = BaseRESTTool(_flare_config()).run({"startDate": "2024-05-01"})
    assert result["scope_defaulted_by_service"] == ["endDate"]


def test_a_fully_stated_window_gets_no_note(monkeypatch):
    _patch(monkeypatch, [{"flrID": "x"}])
    result = BaseRESTTool(_flare_config()).run(
        {"startDate": "2024-05-01", "endDate": "2024-05-31"}
    )
    assert "scope_note" not in result
    assert "scope_defaulted_by_service" not in result


def test_a_tool_that_does_not_opt_in_is_untouched(monkeypatch):
    config = _flare_config()
    del config["fields"]["unrequested_scope_note"]
    _patch(monkeypatch, [{"flrID": "x"}])
    result = BaseRESTTool(config).run({})
    assert "scope_note" not in result
    assert "scope_defaulted_by_service" not in result


def test_the_note_is_not_put_on_an_error(monkeypatch):
    """DONKI rejects a range over 60 days; an error is not a scoped answer."""

    def request(session, method, url, **kwargs):
        response = Mock(status_code=400, text="Date range cannot exceed 60 days.")
        response.json.return_value = {}
        return response

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)
    result = BaseRESTTool(_flare_config()).run({})
    assert result["status"] == "error"
    assert "scope_note" not in result


@pytest.mark.parametrize("config", _configs(), ids=lambda c: c["name"])
def test_the_record_schema_declares_the_fields_every_row_carries(config):
    """Measured on 2024-05-01..2024-05-31: present on every record of every type.

    These were never dropped -- the configs relay the whole record -- but the
    schema is the contract an agent reads, and it described a DONKI event with
    no link, no notification history and no revision id.
    """
    items = config["return_schema"]["oneOf"][0]["items"]["properties"]
    for name in ("link", "sentNotifications", "submissionTime", "versionId"):
        assert name in items, f"{config['name']} missing {name}"


def _diseasesh_config():
    path = Path(__file__).parents[2] / "src/tooluniverse/data/diseasesh_tools.json"
    return next(
        item
        for item in json.loads(path.read_text())
        if item["name"] == "DiseaseSh_get_historical"
    )


def test_a_covid_series_cut_to_its_last_month_says_so(monkeypatch):
    """The same shape on a second service, found by sweeping for it.

    Measured 2026-12-29: DiseaseSh_get_historical for country=USA with no
    lastdays returns 30 days, 2/8/23 to 3/9/23, out of the 1,143 days
    (1/22/20 to 3/9/23) that lastdays=all returns -- 2.6% of the series, as
    status success with no count, no total and no note. The totals are
    cumulative, so the first day of that window is not the start of the
    outbreak.
    """
    days = {f"2/{day}/23": day * 100 for day in range(1, 29)}

    def request(session, method, url, **kwargs):
        response = Mock(status_code=200, text="")
        response.json.return_value = {
            "country": "USA",
            "timeline": {"cases": days, "deaths": days, "recovered": days},
        }
        return response

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)
    config = _diseasesh_config()
    result = BaseRESTTool(config).run({"country": "USA"})
    assert result["scope_defaulted_by_service"] == ["lastdays"]
    assert "1,143 days" in result["scope_note"]
    assert "scope_note" not in BaseRESTTool(config).run(
        {"country": "USA", "lastdays": "all"}
    )
