"""ChEMBL_get_molecule_targets must not pass one activity page off as all targets.

The tool deduplicates targets out of /activity.json, and it used to read a
single 500-row page. Measured live for aspirin (CHEMBL25) on 2026-12-24:

    page_meta.total_count                      4087 activity records
    distinct target_chembl_id in rows 0-499      42
    distinct target_chembl_id in all 4087       356

so it answered ``count: 42`` with no note, under a description that promised
"all unique targets". It now pages the activity table and reports what it
covered (``activities_scanned``, ``total_activities``, ``complete``), with a
``note`` when a cap cut the scan or ``limit`` cut the list.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import chem_tool
from tooluniverse.chem_tool import ChEMBLRESTTool

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "chembl_tools.json"
)


def _tool():
    for cfg in json.load(open(CONFIG)):
        if cfg["name"] == "ChEMBL_get_molecule_targets":
            return ChEMBLRESTTool(cfg)
    raise AssertionError("ChEMBL_get_molecule_targets not in chembl_tools.json")


@pytest.fixture(autouse=True)
def _no_schema_lookup():
    chem_tool._CHEMBL_FILTER_FIELDS.clear()
    chem_tool._CHEMBL_FILTER_FIELDS.update(
        {"activity": {"molecule_chembl_id", "target_chembl_id", "record_id"}}
    )
    yield
    chem_tool._CHEMBL_FILTER_FIELDS.clear()


def _fake_activity_api(total, targets_per_row):
    """Serve /activity.json in 1000-row pages from a synthetic table."""
    rows = [
        {
            "target_chembl_id": targets_per_row(i),
            "target_pref_name": f"Target {targets_per_row(i)}",
            "target_organism": "Homo sapiens",
        }
        for i in range(total)
    ]
    calls = []

    def _request(session, method, url, params=None, **kwargs):
        calls.append(params)
        offset = int(params.get("offset", 0))
        limit = int(params.get("limit", 1000))
        page = rows[offset : offset + limit]
        response = MagicMock()
        response.status_code = 200
        response.url = f"{url}?offset={offset}"
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "activities": page,
            "page_meta": {
                "limit": limit,
                "offset": offset,
                "total_count": total,
                "next": (
                    f"/activity.json?offset={offset + limit}"
                    if offset + limit < total
                    else None
                ),
            },
        }
        return response

    return _request, calls


def test_an_xml_answer_is_returned_as_text_not_parsed_as_json():
    """ChEMBL answers 200 with XML for format=xml; .json() raised on all of it."""
    response = MagicMock()
    response.status_code = 200
    response.url = (
        "https://www.ebi.ac.uk/chembl/api/data/molecule/CHEMBL25.json?format=xml"
    )
    response.headers = {"Content-Type": "application/xml; charset=utf-8"}
    response.text = "<?xml version='1.0'?><response><molecule/></response>"
    response.raise_for_status.return_value = None
    response.json.side_effect = ValueError("Expecting value: line 1 column 1")
    for cfg in json.load(open(CONFIG)):
        if cfg["name"] == "ChEMBL_get_molecule":
            tool = ChEMBLRESTTool(cfg)
            break
    with patch("tooluniverse.chem_tool.request_with_retry", return_value=response):
        result = tool.run({"chembl_id": "CHEMBL25", "format": "xml"})
    assert result["status"] == "success", result
    assert result["data"].startswith("<?xml")
    assert result["format"] == "xml"


def test_png_is_no_longer_offered_for_molecule_images():
    """ChEMBL answers 400 'PNG format has been deprecated, please use SVG.'"""
    for cfg in json.load(open(CONFIG)):
        if cfg["name"] == "ChEMBL_get_molecule_image":
            formats = cfg["parameter"]["properties"]["format"]
            assert "png" not in formats["enum"], formats
            assert "svg" in formats["enum"]
            return
    raise AssertionError("ChEMBL_get_molecule_image not in chembl_tools.json")


def test_every_activity_page_is_read_before_reporting_targets():
    # 4087 rows, a new target every 11th row for the first 500 rows and many
    # more beyond: the shape that made one page look like the whole answer.
    def target_of(i):
        return f"CHEMBL{1000 + (i // 11)}"

    request, calls = _fake_activity_api(4087, target_of)
    with patch("tooluniverse.chem_tool.request_with_retry", side_effect=request):
        result = _tool().run({"molecule_chembl_id__exact": "CHEMBL25", "limit": 1000})

    assert result["status"] == "success", result
    expected = len({target_of(i) for i in range(4087)})
    first_page_only = len({target_of(i) for i in range(500)})
    assert expected > first_page_only  # the defect's shape
    assert result["targets_found"] == expected
    assert len(result["data"]["targets"]) == expected
    assert result["activities_scanned"] == 4087
    assert result["total_activities"] == 4087
    assert result["complete"] is True
    assert "note" not in result
    assert len(calls) == 5  # 1000-row pages


def test_a_molecule_with_one_page_costs_one_request_and_is_complete():
    request, calls = _fake_activity_api(2, lambda i: f"CHEMBL{i}")
    with patch("tooluniverse.chem_tool.request_with_retry", side_effect=request):
        result = _tool().run({"molecule_chembl_id__exact": "CHEMBL6329", "limit": 10})
    assert len(calls) == 1
    assert result["complete"] is True
    assert result["count"] == 2


def test_limit_cuts_the_target_list_and_says_so():
    request, _ = _fake_activity_api(1500, lambda i: f"CHEMBL{2000 + i}")
    with patch("tooluniverse.chem_tool.request_with_retry", side_effect=request):
        result = _tool().run({"molecule_chembl_id__exact": "CHEMBL25", "limit": 5})
    assert result["count"] == 5
    assert result["targets_found"] == 1500
    assert result["complete"] is False
    assert "1500" in result["note"] and "limit" in result["note"]


def test_a_cut_scan_can_be_continued_where_it_stopped():
    """next_activity_offset must let a second call read the next rows."""
    request, calls = _fake_activity_api(50000, lambda i: f"CHEMBL{3000 + i}")
    with patch("tooluniverse.chem_tool.request_with_retry", side_effect=request):
        first = _tool().run({"molecule_chembl_id__exact": "CHEMBL25", "limit": 100000})
    assert first["next_activity_offset"] == 10000
    assert f"activity_offset={first['next_activity_offset']}" in first["note"]
    calls.clear()
    with patch("tooluniverse.chem_tool.request_with_retry", side_effect=request):
        second = _tool().run(
            {
                "molecule_chembl_id__exact": "CHEMBL25",
                "limit": 100000,
                "activity_offset": first["next_activity_offset"],
            }
        )
    assert [int(c["offset"]) for c in calls][0] == 10000
    assert second["activity_offset"] == 10000
    assert second["next_activity_offset"] == 20000
    # The second call reads rows the first one never saw.
    first_ids = {t["target_chembl_id"] for t in first["data"]["targets"]}
    second_ids = {t["target_chembl_id"] for t in second["data"]["targets"]}
    assert not (first_ids & second_ids)


def test_the_page_cap_is_disclosed_rather_than_hidden():
    request, calls = _fake_activity_api(50000, lambda i: f"CHEMBL{3000 + i}")
    with patch("tooluniverse.chem_tool.request_with_retry", side_effect=request):
        result = _tool().run({"molecule_chembl_id__exact": "CHEMBL25", "limit": 100000})
    assert len(calls) == 10  # the cap
    assert result["activities_scanned"] == 10000
    assert result["total_activities"] == 50000
    assert result["complete"] is False
    assert "50000" in result["note"]
    assert "activity_offset=10000" in result["note"]
