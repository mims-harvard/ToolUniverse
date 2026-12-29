"""CTIS gender, trial region, therapeutic area and country filters must filter.

CTIS ignores a ``searchCriteria`` key it does not know, without an error and
without a warning: the answer is byte-for-byte the answer to the same search
with the key left out. Measured live 2026-12-29 against the baseline
``containAll="breast cancer"`` (557 matching trials):

    sent key              total   the key CTIS acts on     total
    genderCode:[1]          557   gender:[1]                 427
    genderCode:[2]          557   gender:[2]                 553
    genderCode:["ZZZ"]      557
    trialRegionCode:[1]     557   trialRegion:[1]            294
    therapeuticArea:["9"]   557   therapeuticAreaCode:[4]   4168 (alone)
    zzzBogusKey:[1]         557

So "breast-cancer trials in women" and "oncology trials" were answered with
every breast-cancer trial and with every trial in the register, reported as a
filtered count.

``msc`` is the fourth: CTIS acts on it, but only as an ISO 3166-1 NUMERIC code.
Live, ``msc:["276"]`` returns 163 breast-cancer trials while ``"DE"``,
``"DEU"``, ``"Germany"``, ``"1"``, ``"10"`` and ``"80"`` each return 0 -- read
by a caller as "CTIS has no breast-cancer trial in Germany".

Network is mocked throughout: these assert on the request the wrapper builds.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.ctis_tool import CTISSearchTrialsTool

_CONFIG = {
    "name": "CTIS_search_trials_filtered",
    "type": "CTISSearchTrialsTool",
    "parameter": {"type": "object", "properties": {}},
}

_PAYLOAD = {
    "pagination": {"totalRecords": 1, "currentPage": 1, "totalPages": 1},
    "data": [{"ctNumber": "2023-000000-00-00", "ctTitle": "A trial", "ctStatus": 4}],
}


def _run(arguments):
    """Run the tool and return (result, the searchCriteria CTIS was sent)."""
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = _PAYLOAD
    response.raise_for_status.return_value = None
    with patch("tooluniverse.ctis_tool.requests.post", return_value=response) as post:
        result = CTISSearchTrialsTool(dict(_CONFIG)).run(arguments)
    if not post.call_args:
        return result, None
    return result, post.call_args.kwargs["json"]["searchCriteria"]


@pytest.mark.parametrize(
    "arguments, key, dead_key, expected",
    [
        ({"query": "breast cancer", "gender_code": [2]}, "gender", "genderCode", [2]),
        (
            {"query": "breast cancer", "trial_region_code": [1]},
            "trialRegion",
            "trialRegionCode",
            [1],
        ),
        (
            {"therapeutic_area": "C04"},
            "therapeuticAreaCode",
            "therapeuticArea",
            [4],
        ),
    ],
)
def test_filter_is_sent_under_the_key_ctis_acts_on(arguments, key, dead_key, expected):
    result, criteria = _run(arguments)
    assert result["status"] == "success"
    assert dead_key not in criteria, (
        f"{dead_key} is a key CTIS ignores: sending it returns the unfiltered "
        f"result set, reported as a filtered one"
    )
    assert criteria[key] == expected


def test_therapeutic_area_code_is_a_list_position_not_the_mesh_number():
    """C04 is CTIS code 4, but G13 is 47 and N05 is 56 -- each confirmed live."""
    for area, code in (("C04", 4), ("F03", 33), ("G13", 47), ("N05", 56), ("N06", 57)):
        _result, criteria = _run({"therapeutic_area": area})
        assert criteria["therapeuticAreaCode"] == [code], area


def test_country_name_or_letter_code_becomes_the_iso_numeric_code():
    for value in ("Germany", "DE", "DEU", "276", 276):
        _result, criteria = _run({"query": "breast cancer", "country": value})
        assert criteria["msc"] == ["276"], value


def test_country_outside_the_eea_is_an_error_not_an_empty_result():
    result, criteria = _run({"query": "breast cancer", "country": "Switzerland"})
    assert criteria is None, "CTIS must not be asked for a non-member state"
    assert result["status"] == "error"
    assert "Switzerland" in result["error"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"query": "breast cancer", "gender_code": ["ongoing"]},
        {"query": "breast cancer", "trial_region_code": [9]},
        {"therapeutic_area": "oncology"},
    ],
)
def test_an_unknown_code_is_refused_before_the_request(arguments):
    result, criteria = _run(arguments)
    assert criteria is None, (
        "an unknown code must not reach CTIS: CTIS ignores it and answers with "
        "the whole unfiltered result set"
    )
    assert result["status"] == "error"


def test_resolved_codes_are_disclosed_in_the_metadata():
    result, _criteria = _run(
        {"query": "breast cancer", "country": "Germany", "gender_code": [2]}
    )
    resolved = result["metadata"]["filters_resolved"]
    assert resolved["msc"] == ["276=Germany"]
    assert resolved["gender"] == ["2=Female"]


def test_age_group_codes_carry_the_bands_ctis_actually_uses():
    """1=In Utero, 2=0-17, 3=18-64, 4=65+ -- measured on live ageGroupCode."""
    _result, criteria = _run({"query": "breast cancer", "age_group_code": ["3"]})
    assert criteria["ageGroupCode"] == [3]
    result, criteria = _run({"query": "breast cancer", "age_group_code": ["elderly"]})
    assert criteria is None
    assert "65+ years" in result["error"]
