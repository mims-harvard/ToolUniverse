"""PHI-base: local query, pagination, error paths, and config conventions.

These tests publish a small table in place of the release, so no network is used;
they exercise the query/pagination/error logic and the JSON config conventions.
"""

import json
from pathlib import Path

import pytest

import tooluniverse.phibase_tool as pb
from helpers.bulk_table import as_csv, publish
from tooluniverse.phibase_tool import PHIbaseTool, DEFAULT_RECORD_LIMIT, _page

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2] / "src/tooluniverse/data/phibase_tools.json"
)

_FIELDS = [dst for _, dst in pb._FIELD_MAP]


def _rec(**kw):
    rec = {f: "" for f in _FIELDS}
    rec.update(kw)
    return rec


@pytest.fixture
def rows(monkeypatch, tmp_path):
    data = [
        _rec(
            phi_base_id="PHI:553",
            gene_name="ssrA",
            pathogen_species="Salmonella enterica",
            mutant_phenotype="reduced virulence",
            pubmed_id="16113260",
        ),
        _rec(
            phi_base_id="PHI:553",
            gene_name="ssrA",
            pathogen_species="Salmonella enterica",
            mutant_phenotype="reduced virulence",
            pubmed_id="10692360",
        ),
        _rec(
            phi_base_id="PHI:2620",
            gene_name="PprB",
            pathogen_species="Pseudomonas aeruginosa",
            mutant_phenotype="reduced virulence",
        ),
        _rec(
            phi_base_id="PHI:9001",
            gene_name="xyz",
            pathogen_species="Pseudomonas aeruginosa",
            mutant_phenotype="loss of pathogenicity",
        ),
    ]
    sources = [{src: rec[dst] for src, dst in pb._FIELD_MAP} for rec in data]
    publish(monkeypatch, tmp_path, as_csv(sources))
    return data


def _tool(operation):
    cfg = {
        "name": f"PHIbase_{operation}",
        "type": "PHIbaseTool",
        "fields": {"operation": operation},
        "parameter": {"type": "object", "properties": {}, "required": []},
    }
    return PHIbaseTool(cfg)


def test_search_by_pathogen_substring_and_phenotype(rows):
    tool = _tool("search_by_pathogen")
    out = tool.run({"pathogen_species": "pseudomonas"})
    assert out["status"] == "success"
    assert out["data"]["total_records"] == 2  # case-insensitive substring
    out2 = tool.run(
        {
            "pathogen_species": "Pseudomonas aeruginosa",
            "mutant_phenotype": "loss of pathogenicity",
        }
    )
    assert out2["data"]["total_records"] == 1
    assert out2["data"]["records"][0]["gene_name"] == "xyz"


def test_search_by_gene_exact_case_insensitive(rows):
    tool = _tool("search_by_gene")
    out = tool.run({"gene_name": "SSRA"})
    assert out["status"] == "success"
    assert out["data"]["total_records"] == 2
    # substring must NOT match: "ssr" is not the whole gene name
    assert tool.run({"gene_name": "ssr"})["data"]["total_records"] == 0


def test_get_entry_accepts_bare_and_prefixed_id(rows):
    tool = _tool("get_entry")
    for pid in ("553", "PHI:553", "phi:553"):
        out = tool.run({"phi_base_id": pid})
        assert out["status"] == "success", pid
        assert out["data"]["total_records"] == 2, pid


@pytest.mark.parametrize(
    "op,args",
    [
        ("search_by_pathogen", {"pathogen_species": "  "}),
        ("search_by_gene", {"gene_name": ""}),
        ("get_entry", {"phi_base_id": None}),
    ],
)
def test_blank_required_argument_errors(rows, op, args):
    out = _tool(op).run(args)
    assert out["status"] == "error"
    assert "error" in out and out["error"]


def test_unknown_operation_errors(rows):
    out = _tool("bogus").run({"pathogen_species": "Salmonella"})
    assert out["status"] == "error"
    assert "available_operations" in out


def test_pagination_exposes_total_and_next_offset(rows):
    tool = _tool("search_by_pathogen")
    out = tool.run({"pathogen_species": "Pseudomonas aeruginosa", "limit": 1})
    d = out["data"]
    assert d["total_records"] == 2
    assert d["returned_records"] == 1
    assert d["has_more"] is True
    assert d["truncated"] is True
    assert d["next_offset"] == 1
    # paging the remainder
    out2 = tool.run(
        {"pathogen_species": "Pseudomonas aeruginosa", "limit": 1, "offset": 1}
    )
    assert out2["data"]["has_more"] is False
    assert out2["data"]["next_offset"] is None


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"limit": 0}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"limit": -5}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"offset": -5}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"limit": "abc"}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"limit": None}, (DEFAULT_RECORD_LIMIT, 0)),
    ],
)
def test_bad_paging_values_degrade_safely(arguments, expected):
    assert _page(arguments) == expected


def test_config_conventions():
    tools = json.loads(CONFIG.read_text())
    assert len(tools) == 3
    for tool in tools:
        props = tool["parameter"]["properties"]
        # operation lives in fields, not as a one-value enum the agent must set
        assert "operation" not in props, tool["name"]
        assert tool["fields"]["operation"]
        assert "operation" not in tool["parameter"]["required"]
        assert len(tool["name"]) <= 55, tool["name"]
        # oneOf return schema with a required "error" on the error branch
        branches = tool["return_schema"]["oneOf"]
        assert any("error" in b.get("required", []) for b in branches), tool["name"]


def test_a_release_cut_short_is_an_error_not_a_smaller_total(monkeypatch, tmp_path):
    """A third of the file used to answer 186 of 749 records, for good."""
    row = {src: "x" for src, _ in pb._FIELD_MAP}
    provider = publish(monkeypatch, tmp_path, as_csv([row] * 4))
    provider.lost = 2 * len(as_csv([row])) // 3
    out = _tool("search_by_pathogen").run({"pathogen_species": "x"})
    assert out["status"] == "error"
    assert "bytes" in out["error"]
    provider.lost = 0
    out = _tool("search_by_pathogen").run({"pathogen_species": "x"})
    assert out["data"]["total_records"] == 4
