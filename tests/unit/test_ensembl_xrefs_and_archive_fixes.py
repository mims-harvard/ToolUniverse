"""Regression guard for Fix-R19A-1/2:

- EnsemblXrefsTool._get_xrefs silently truncated `xrefs` to 100 entries
  while `database_summary` was computed from the full, untruncated list --
  confirmed live for TP53 (ENSG00000141510, 157 real xrefs) that the
  per-database counts didn't match what was actually present in the
  truncated array, with no flag indicating truncation happened. The cap
  is now high enough to essentially never trigger, and an explicit
  `truncated` flag is set when it does.
- EnsemblArchiveTool blanket-mapped every upstream HTTP 400 to "Invalid
  Ensembl ID format", discarding the real message -- confirmed live for a
  syntactically valid but nonexistent ID (ENSG00000999999), which
  Ensembl's own archive endpoint returns as HTTP 400 with body
  {"error": "No object found for ENSG00000999999"}, not a format problem.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.ensembl_xrefs_tool import EnsemblXrefsTool
from tooluniverse.ensembl_archive_tool import EnsemblArchiveTool

pytestmark = pytest.mark.unit


def _xrefs_tool():
    return EnsemblXrefsTool({"name": "xrefs_test", "fields": {"endpoint": "xrefs_by_id"}})


def _archive_tool():
    return EnsemblArchiveTool({"name": "archive_test", "fields": {"endpoint": "get_id_history"}})


def _resp(json_body):
    r = MagicMock()
    r.json.return_value = json_body
    r.raise_for_status = MagicMock()
    return r


def test_xrefs_database_summary_matches_returned_xrefs_count():
    tool = _xrefs_tool()
    # 157 entries across a couple of databases, like the real TP53 response.
    raw = [
        {"dbname": "HGNC", "primary_id": f"HGNC:{i}", "display_id": "TP53"}
        for i in range(100)
    ] + [
        {"dbname": "EntrezGene", "primary_id": f"{i}", "display_id": "TP53"}
        for i in range(57)
    ]

    with patch("tooluniverse.ensembl_xrefs_tool.requests.get", return_value=_resp(raw)):
        result = tool.run({"ensembl_id": "ENSG00000141510"})

    data = result["data"]
    assert len(data["xrefs"]) == 157
    assert data["truncated"] is False
    assert sum(data["database_summary"].values()) == len(data["xrefs"])
    assert result["metadata"]["total_xrefs"] == 157


def test_xrefs_after_default_page_are_reachable():
    tool = _xrefs_tool()
    raw = [{"dbname": "HGNC", "primary_id": str(i)} for i in range(600)]

    with patch("tooluniverse.ensembl_xrefs_tool.requests.get", return_value=_resp(raw)):
        first = tool.run({"ensembl_id": "ENSG00000141510"})
        second = tool.run(
            {"ensembl_id": "ENSG00000141510", "offset": 500, "limit": 500}
        )

    assert len(first["data"]["xrefs"]) == 500
    assert first["data"]["truncated"] is True
    assert first["metadata"]["next_offset"] == 500
    assert len(second["data"]["xrefs"]) == 100
    assert second["metadata"]["has_more"] is False
    assert {x["primary_id"] for x in first["data"]["xrefs"]}.isdisjoint(
        x["primary_id"] for x in second["data"]["xrefs"]
    )


def test_archive_400_surfaces_upstream_not_found_message(monkeypatch):
    tool = _archive_tool()
    resp = MagicMock()
    resp.status_code = 400
    resp.json.return_value = {"error": "No object found for ENSG00000999999"}
    http_error = requests.exceptions.HTTPError(response=resp)

    def fake_get(*a, **k):
        raise http_error

    with patch("tooluniverse.ensembl_archive_tool.requests.get", side_effect=fake_get):
        result = tool.run({"ensembl_id": "ENSG00000999999"})

    assert result["status"] == "error"
    assert result["error"] == "No object found for ENSG00000999999"
    assert "Invalid Ensembl ID format" not in result["error"]


def test_archive_400_falls_back_to_generic_message_when_no_body(monkeypatch):
    tool = _archive_tool()
    resp = MagicMock()
    resp.status_code = 400
    resp.json.side_effect = ValueError("not json")
    http_error = requests.exceptions.HTTPError(response=resp)

    def fake_get(*a, **k):
        raise http_error

    with patch("tooluniverse.ensembl_archive_tool.requests.get", side_effect=fake_get):
        result = tool.run({"ensembl_id": "not-even-an-id"})

    assert result["status"] == "error"
    assert "Invalid Ensembl ID format" in result["error"]


def _batch_tool():
    return EnsemblArchiveTool({"name": "archive_test", "fields": {"endpoint": "batch_lookup"}})


def test_batch_lookup_surfaces_version_replacement_and_peptide():
    """Silent-failure guard: the batch handler dropped `version`,
    `possible_replacement` and `peptide` while the single-ID handler
    (_get_id_history) returned all three. The archive endpoint sends the
    identical record shape to both the GET and POST routes, so the batch
    answer could not say which version an ID is at, or -- despite the tool's
    own description promising "identifying deprecated IDs, and finding their
    replacements" -- what a retired ID was replaced by.

    The upstream fields, confirmed live, are named exactly `version`,
    `possible_replacement` and `peptide`.
    """
    tool = _batch_tool()
    # Shape mirrors the live POST /archive/id response, with a retired ID
    # that carries a real replacement.
    upstream = [
        {
            "id": "ENSG00000141510",
            "latest": "ENSG00000141510.21",
            "version": 21,
            "release": "116",
            "assembly": "GRCh38",
            "is_current": "1",
            "type": "Gene",
            "possible_replacement": [],
            "peptide": None,
        },
        {
            # Live shape of a retired ID (confirmed for ENSG00000261657):
            # is_current is an empty string and possible_replacement carries
            # the replacement stable IDs with a confidence score.
            "id": "ENSG00000261657",
            "latest": "ENSG00000261657.1",
            "version": 1,
            "release": "75",
            "assembly": "GRCh37",
            "is_current": "",
            "type": "Gene",
            "possible_replacement": [
                {"stable_id": "ENSG00000144741", "score": 1}
            ],
            "peptide": None,
        },
    ]
    with patch(
        "tooluniverse.ensembl_archive_tool.requests.post",
        return_value=_resp(upstream),
    ):
        result = tool.run({"ensembl_ids": "ENSG00000141510,ENSG00000261657"})

    assert result["status"] == "success"
    entries = result["data"]["entries"]
    assert len(entries) == 2
    for entry in entries:
        assert "version" in entry
        assert "possible_replacement" in entry
        assert "peptide" in entry

    current, retired = entries
    assert current["version"] == 21
    assert current["possible_replacement"] == []
    assert current["is_current"] is True
    # The field the description is named for: a retired ID's replacement must
    # survive the batch route, not only the single-ID route.
    assert retired["is_current"] is False
    assert retired["possible_replacement"] == [
        {"stable_id": "ENSG00000144741", "score": 1}
    ]
    assert retired["version"] == 1
