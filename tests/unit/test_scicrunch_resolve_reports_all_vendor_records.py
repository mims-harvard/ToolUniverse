"""SciCrunch_resolve_rrid returned 1 of 30 records and never said so.

``https://scicrunch.org/resolver/RRID:CVCL_0030.json`` answers anonymously with
``hits.total == 30`` and 30 hits. Measured on 2026-12-28, they are not
duplicates: all 30 ``_source`` blobs differ, and what differs is what a citation
is made of --

===  ===================================  ======================  ==========================================
hit  ``rrid.properCitation``              ``vendors``             ``issues``
===  ===================================  ======================  ==========================================
0    ``BCRJ Cat# 0100, RRID:CVCL_0030``   BCRJ cat 0100           indirect: Discontinued (ATCC CRL-7923)
1    ``ATCC Cat# CRL-7923, ...``          ATCC cat CRL-7923       direct: Discontinued
===  ===================================  ======================  ==========================================

So the 30 records are 30 vendor/catalogue instances of one cell line, each with
its own proper citation and its own discontinuation status. The tool read
``hits[0]`` only, with no use of ``hits.total`` anywhere in the file: it
presented one arbitrary vendor's citation (BCRJ, not the vendor most papers
cite) as *the* citation, dropped the other 29, and dropped every ``vendors`` and
``issues`` block, so a "Discontinued" flag never reached the caller at all.

Within ``item`` -- the part the record's own fields come from -- only ``docid``
and ``uuid`` differ across the 30 hits, neither of them returned, so the
single-record shape is right and the per-vendor detail belongs beside it rather
than as 30 flattened records.

These guards use a live-shaped three-hit CVCL_0030 body plus the one-hit
SCR_002526 shape (``hits.total == 1``, ``vendors: null``, status "No Known
Issues") to pin both ends.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.scicrunch_rrid_tool import SciCrunchRRIDTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "scicrunch_rrid_tools.json"
)

_ITEM = {
    "name": "HeLa",
    "description": "Human cervical adenocarcinoma cell line.",
    "types": [{"name": "cell line"}],
    "keywords": [],
    "synonyms": [],
    "alternateIdentifiers": [{"curie": "CLO:CLO_0003684"}],
}

_DISCONTINUED = {
    "catalogNumber": "CRL-7923",
    "comments": "Discontinued: ATCC; CRL-7923",
    "issue": "Discontinued",
    "vendor": "ATCC",
    "discontinued": True,
}


def _hit(citation, vendor, catalog, issues):
    # item is byte-identical across the live hits apart from docid/uuid.
    return {
        "_source": {
            "item": dict(_ITEM),
            "rrid": {"curie": "RRID:CVCL_0030", "properCitation": citation},
            "vendors": [{"name": vendor, "catalogNumber": catalog, "uri": ""}],
            "issues": issues,
        }
    }


# Three of the live 30, keeping the BCRJ-first ordering the resolver returns.
_MULTI_BODY = {
    "hits": {
        "total": 30,
        "hits": [
            _hit(
                "BCRJ Cat# 0100, RRID:CVCL_0030",
                "BCRJ",
                "0100",
                {
                    "totalIssues": {"count": 1},
                    "status": ["Issues found"],
                    "indirect": [dict(_DISCONTINUED, directIssue=False)],
                },
            ),
            _hit(
                "ATCC Cat# CRL-7923, RRID:CVCL_0030",
                "ATCC",
                "CRL-7923",
                {
                    "totalIssues": {"count": 1},
                    "status": ["Issues found"],
                    "direct": [dict(_DISCONTINUED, directIssue=True)],
                },
            ),
            _hit(
                "RCB Cat# RCB3680, RRID:CVCL_0030",
                "RCB",
                "RCB3680",
                {
                    "totalIssues": {"count": 1},
                    "status": ["Issues found"],
                    "indirect": [dict(_DISCONTINUED, directIssue=False)],
                },
            ),
        ],
    }
}

# The live SCR_002526 shape: one record, no vendors, no issues.
_SINGLE_BODY = {
    "hits": {
        "total": 1,
        "hits": [
            {
                "_source": {
                    "item": {
                        "name": "MBF BioScience: Stereo Investigator",
                        "availability": [{"keyword": "Restricted"}],
                    },
                    "rrid": {
                        "curie": "RRID:SCR_002526",
                        "properCitation": (
                            "MBF BioScience: Stereo Investigator (RRID:SCR_002526)"
                        ),
                    },
                    "vendors": None,
                    "issues": {
                        "totalIssues": {"count": 0},
                        "status": ["No Known Issues"],
                    },
                }
            }
        ],
    }
}


def _run(body, rrid="CVCL_0030"):
    tool = SciCrunchRRIDTool({"name": "x", "fields": {"operation": "resolve_rrid"}})
    resp = MagicMock(status_code=200)
    resp.raise_for_status.return_value = None
    resp.json.return_value = body
    with patch("tooluniverse.scicrunch_rrid_tool.requests.get", return_value=resp):
        return tool.run({"rrid": rrid})


def test_record_count_is_reported():
    """hits.total reaches the caller: 1 of 30 may not be presented as all of it."""
    metadata = _run(_MULTI_BODY)["metadata"]
    assert metadata["total_records"] == 30
    assert metadata["returned"] == 3
    assert "30" in metadata["records_note"]
    assert "vendor" in metadata["records_note"].lower()


def test_every_vendor_citation_is_listed():
    """Each record's proper citation is its own; all of them are returned."""
    data = _run(_MULTI_BODY)["data"]
    assert data["proper_citations"] == [
        "BCRJ Cat# 0100, RRID:CVCL_0030",
        "ATCC Cat# CRL-7923, RRID:CVCL_0030",
        "RCB Cat# RCB3680, RRID:CVCL_0030",
    ]
    # the single value stays what it was, for callers that read it
    assert data["proper_citation"] == "BCRJ Cat# 0100, RRID:CVCL_0030"


def test_vendors_are_surfaced():
    """Who sells the resource, and under which catalogue number."""
    assert _run(_MULTI_BODY)["data"]["vendors"] == [
        {"name": "BCRJ", "catalog_number": "0100", "uri": None},
        {"name": "ATCC", "catalog_number": "CRL-7923", "uri": None},
        {"name": "RCB", "catalog_number": "RCB3680", "uri": None},
    ]


def test_discontinued_status_reaches_the_caller():
    """The Discontinued flag lives only in `issues` and was dropped entirely."""
    data = _run(_MULTI_BODY)["data"]
    assert data["discontinued"] is True
    assert data["issue_status"] == ["Issues found"]
    # one issue, not one copy per record: direct and indirect are the same issue
    assert data["issues"] == [
        {
            "issue": "Discontinued",
            "vendor": "ATCC",
            "catalog_number": "CRL-7923",
            "comments": "Discontinued: ATCC; CRL-7923",
            "discontinued": True,
            "direct": True,
        }
    ]


def test_single_record_resource_is_not_dressed_up():
    """An RRID with one record says so, with empty vendor/issue lists."""
    result = _run(_SINGLE_BODY, "SCR_002526")
    data = result["data"]
    assert result["metadata"]["total_records"] == 1
    assert result["metadata"]["returned"] == 1
    assert data["proper_citations"] == [
        "MBF BioScience: Stereo Investigator (RRID:SCR_002526)"
    ]
    assert data["vendors"] == []
    assert data["issues"] == []
    assert data["issue_status"] == ["No Known Issues"]
    assert data["discontinued"] is False
    assert data["availability"] == ["Restricted"]


def test_new_keys_are_declared_in_the_return_schema():
    """The config documents the keys the tool now emits."""
    config = json.loads(CONFIG_PATH.read_text())[0]
    declared = config["return_schema"]["oneOf"][0]["properties"]
    for key in (
        "proper_citations",
        "vendors",
        "issues",
        "issue_status",
        "discontinued",
    ):
        assert key in declared, f"{key} is returned but not declared"
