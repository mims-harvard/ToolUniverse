"""Unit tests for MoNATool (MassBank of North America spectral REST API).

Mocked against real MoNA response shapes captured live on 2026-12-07:
- GET /rest/spectra/search returns a JSON list of spectrum records.
- GET /rest/spectra/search/count returns a bare integer as text.
- GET /rest/spectra/{id} returns a single spectrum record whose peak list
  lives in the 'spectrum' field as "mz:intensity mz:intensity ..." tokens.

Covers query building (convenience filters and raw spring-filter), the
peak-list cap, missing-argument errors, and the 400 spring-filter rejection.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.mona_tool import MoNATool, MAX_PEAKS

pytestmark = pytest.mark.unit


def _tool(operation):
    return MoNATool({"name": "mona_test", "fields": {"operation": operation}})


def _resp(status_code=200, json_body=None, text=None):
    r = MagicMock()
    r.status_code = status_code
    r.text = text if text is not None else ""
    r.json.return_value = json_body
    r.raise_for_status = MagicMock()
    return r


_SPEC = {
    "id": "WA000952",
    "spectrum": "103:0.8 138:3.5 195:100.0 196:8.2",
    "splash": {"splash": "splash10-0002-0900000000-56ccf55a09bad8e9a3b2"},
    "library": {"library": "MassBank", "link": "https://massbank.eu/x"},
    "submitter": {"institution": "Nihon Waters K.K."},
    "tags": [{"text": "MassBank"}, {"text": "LC-MS"}],
    "metaData": [
        {"name": "accession", "value": "WA000952"},
        {"name": "ionization mode", "value": "positive"},
        {"name": "ms level", "value": "MS1"},
        {"name": "spectral entropy", "value": "0.59"},
    ],
    "compound": [
        {
            "inchiKey": "RYYVLZVUVIJVGH-UHFFFAOYSA-N",
            "inchi": "InChI=1S/C8H10N4O2/...",
            "names": [{"name": "Caffeine"}],
            "metaData": [
                {"name": "molecular formula", "value": "C8H10N4O2"},
                {"name": "SMILES", "value": "O=C1..."},
                {"name": "total exact mass", "value": "194.08"},
            ],
        }
    ],
}


def test_search_builds_compound_name_query_and_summarizes():
    tool = _tool("search_spectra")
    search = _resp(200, [_SPEC])
    count = _resp(200, text="102")

    with patch("tooluniverse.mona_tool.requests.get", side_effect=[search, count]) as g:
        result = tool.run({"compound_name": "Caffeine", "size": 1})

    # Query is spring-filter, not the retired RSQL == / =q= form.
    sent_query = g.call_args_list[0].kwargs["params"]["query"]
    assert sent_query == "compound.names.name:'Caffeine'"
    assert "==" not in sent_query and "=q=" not in sent_query

    assert result["status"] == "success"
    assert result["data"]["total_matches"] == 102
    assert result["data"]["returned"] == 1
    spec = result["data"]["spectra"][0]
    assert spec["id"] == "WA000952"
    assert spec["compound"]["inchikey"] == "RYYVLZVUVIJVGH-UHFFFAOYSA-N"
    assert spec["n_peaks"] == 4
    # Peak list must NOT be inlined into search summaries.
    assert "peaks" not in spec


def test_search_inchikey_uses_metadata_form_not_unindexed_field():
    tool = _tool("search_spectra")
    with patch(
        "tooluniverse.mona_tool.requests.get",
        side_effect=[_resp(200, []), _resp(200, text="0")],
    ) as g:
        tool.run({"inchikey": "RYYVLZVUVIJVGH-UHFFFAOYSA-N"})
    q = g.call_args_list[0].kwargs["params"]["query"]
    assert "compound.metaData.name:'InChIKey'" in q
    # The direct compound.inchiKey field times out, so it must not be used.
    assert "compound.inchiKey" not in q


def test_search_raw_query_passthrough_overrides_convenience():
    tool = _tool("search_spectra")
    raw = "exists(metaData.name:'ionization mode' and metaData.value:'negative')"
    with patch(
        "tooluniverse.mona_tool.requests.get",
        side_effect=[_resp(200, []), _resp(200, text="5")],
    ) as g:
        tool.run({"query": raw, "compound_name": "Caffeine"})
    assert g.call_args_list[0].kwargs["params"]["query"] == raw


def test_search_requires_a_filter():
    result = _tool("search_spectra").run({})
    assert result["status"] == "error"
    assert "at least one" in result["error"].lower()


def test_search_400_reports_springfilter_message():
    tool = _tool("search_spectra")
    bad = _resp(400, text='{"error":"invalid query syntax"}')
    with patch("tooluniverse.mona_tool.requests.get", return_value=bad):
        result = tool.run({"query": "name==Caffeine"})
    assert result["status"] == "error"
    assert "spring-filter" in result["error"]


def test_get_spectrum_parses_and_caps_peaks():
    tool = _tool("get_spectrum")
    with patch("tooluniverse.mona_tool.requests.get", return_value=_resp(200, _SPEC)):
        result = tool.run({"spectrum_id": "WA000952"})
    assert result["status"] == "success"
    d = result["data"]
    assert d["n_peaks"] == 4
    assert d["peaks_truncated"] is False
    # Peaks sorted by descending intensity; base peak first.
    assert d["peaks"][0] == {"mz": 195.0, "intensity": 100.0}
    assert d["library"] == "MassBank"
    assert d["compound"]["molecular_formula"] == "C8H10N4O2"


def test_get_spectrum_caps_large_peak_list():
    tool = _tool("get_spectrum")
    big = dict(_SPEC)
    big["spectrum"] = " ".join(f"{i}.0:{i}.0" for i in range(1, MAX_PEAKS + 51))
    with patch("tooluniverse.mona_tool.requests.get", return_value=_resp(200, big)):
        result = tool.run({"spectrum_id": "WA000952"})
    d = result["data"]
    assert d["n_peaks"] == MAX_PEAKS + 50
    assert d["peaks_returned"] == MAX_PEAKS
    assert d["peaks_truncated"] is True
    assert len(d["peaks"]) == MAX_PEAKS


def test_get_spectrum_requires_id():
    result = _tool("get_spectrum").run({})
    assert result["status"] == "error"
    assert "spectrum_id" in result["error"]


def test_get_spectrum_404():
    tool = _tool("get_spectrum")
    with patch("tooluniverse.mona_tool.requests.get", return_value=_resp(404)):
        result = tool.run({"spectrum_id": "NOPE999"})
    assert result["status"] == "error"
    assert "NOPE999" in result["error"]


def test_count_returns_integer():
    tool = _tool("count_spectra")
    with patch(
        "tooluniverse.mona_tool.requests.get", return_value=_resp(200, text="102")
    ):
        result = tool.run({"compound_name": "Caffeine"})
    assert result["status"] == "success"
    assert result["data"]["count"] == 102


def test_timeout_is_an_error_not_a_raise():
    tool = _tool("count_spectra")
    with patch(
        "tooluniverse.mona_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        result = tool.run({"compound_name": "Caffeine"})
    assert result["status"] == "error"
    assert "timed out" in result["error"].lower()


def test_unknown_operation():
    result = _tool("bogus").run({"compound_name": "Caffeine"})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]
