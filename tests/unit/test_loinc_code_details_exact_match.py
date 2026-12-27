"""LOINC_get_code_details must return the code it was asked for.

The lookup sent the code as free text, so a short code such as 1-8
(Acyclovir [Susceptibility]) matched hundreds of codes and the top one,
89327-1, came back labelled as 1-8. Live on 2026-12-12:

    search?terms=1-8&df=LOINC_NUM,...               -> [324, ["89327-1", ...], ...]
    search?terms=1-8&sf=LOINC_NUM&df=LOINC_NUM,...  -> [1, ["1-8"], ...]
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.loinc_tool import LOINCTool

pytestmark = pytest.mark.unit


def _tool():
    return LOINCTool({"name": "LOINC_get_code_details", "type": "LOINCTool"})


def _response(payload):
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_lookup_restricts_the_search_to_the_loinc_number():
    payload = [1, ["1-8"], None, [["1-8", "Acyclovir [Susceptibility]"]]]
    with patch(
        "tooluniverse.loinc_tool.requests.get", return_value=_response(payload)
    ) as get:
        result = _tool().run({"loinc_code": "1-8"})
    assert get.call_args.kwargs["params"]["sf"] == "LOINC_NUM"
    assert result["code"] == "1-8"
    assert result["LONG_COMMON_NAME"] == "Acyclovir [Susceptibility]"


def test_a_different_code_is_not_returned_as_the_requested_one():
    # What the free-text search returned for 1-8: another code ranked first.
    payload = [
        324,
        ["89327-1"],
        None,
        [["89327-1", "CD3+CD8+CD27-CD45RO+CD62L- cells [#/volume] in Blood"]],
    ]
    with patch("tooluniverse.loinc_tool.requests.get", return_value=_response(payload)):
        result = _tool().run({"loinc_code": "1-8"})
    assert result["status"] == "error"
    assert "1-8" in result["error"]


def test_prefix_only_code_does_not_return_longer_code():
    # Even with sf=LOINC_NUM, an incomplete code prefix such as "2823" matches
    # longer codes starting with those digits (e.g. 28230-1).
    payload = [
        11,
        ["28230-1"],
        None,
        [["28230-1", "Cytomegalovirus Ab [Presence] in Serum"]],
    ]
    with patch("tooluniverse.loinc_tool.requests.get", return_value=_response(payload)):
        result = _tool().run({"loinc_code": "2823"})
    assert result["status"] == "error"
    assert "2823" in result["error"]


def test_ordinary_code_is_unchanged():
    payload = [
        1,
        ["2823-3"],
        None,
        [["2823-3", "Potassium [Moles/volume] in Serum or Plasma"]],
    ]
    with patch("tooluniverse.loinc_tool.requests.get", return_value=_response(payload)):
        result = _tool().run({"loinc_code": "2823-3"})
    assert result["code"] == "2823-3"
    assert result["loinc_code"] == "2823-3"


@pytest.mark.network
def test_live_short_code_returns_itself():
    result = _tool().run({"loinc_code": "1-8"})
    assert result["code"] == "1-8"
    assert result["LONG_COMMON_NAME"] == "Acyclovir [Susceptibility]"
