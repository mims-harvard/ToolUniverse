"""Unit tests for the HAGR (Human Ageing Genomic Resources) tools.

Network access is fully mocked: a fake requests.get returns an in-memory zip
built from small fixture tables, so these tests never touch the live HAGR site.
"""

import io
import zipfile

import pytest

import tooluniverse.hagr_tool as hagr
from tooluniverse.hagr_tool import HAGRTool

pytestmark = pytest.mark.unit

_ANAGE = (
    "HAGRID\tKingdom\tGenus\tSpecies\tCommon name\tMaximum longevity (yrs)\n"
    "02789\tAnimalia\tHomo\tsapiens\tHuman\t122.5\n"
    "01111\tAnimalia\tHeterocephalus\tglaber\tNaked mole-rat\t31\n"
)
_CELLAGE = (
    "Entrez ID\tGene symbol\tGene name\tCancer Cell\tType of senescence\t"
    "Senescence Effect\tReference\n"
    "7157\tTP53\ttumor protein p53\tYes\tReplicative\tInduces\t9275177\n"
    "7157\tTP53\ttumor protein p53\tYes\tStress-induced\tInduces\t9275177\n"
)
_DRUGAGE = (
    "compound_name,species,strain,dosage,avg_lifespan_change_percent,pubmed_id\n"
    "Rapamycin,Mus musculus,UM-HET3,14 ppm,13,19587680\n"
    "Metformin,Caenorhabditis elegans,N2,50 mM,36,20090912\n"
)

_FIXTURES = {
    "anage_data.txt": _ANAGE,
    "cellage3.tsv": _CELLAGE,
    "drugage.csv": _DRUGAGE,
}


class _FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        return None


def _zip_for(url):
    if "species" in url:
        member = "anage_data.txt"
    elif "cells" in url:
        member = "cellage3.tsv"
    else:
        member = "drugage.csv"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(member, _FIXTURES[member])
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _mock_network(monkeypatch):
    hagr._CACHE.clear()

    def fake_get(url, *args, **kwargs):
        return _FakeResponse(_zip_for(url))

    monkeypatch.setattr(hagr.requests, "get", fake_get)
    yield
    hagr._CACHE.clear()


def _tool(operation):
    return HAGRTool({"name": f"t_{operation}", "fields": {"operation": operation}})


def test_anage_binomial_lookup():
    out = _tool("anage_species").run({"species": "Homo sapiens"})
    assert out["status"] == "success"
    assert out["matched_by"] == "binomial"
    assert out["match_count"] == 1
    rec = out["records"][0]
    assert rec["Maximum longevity (yrs)"] == "122.5"
    assert rec["Common name"] == "Human"


def test_anage_common_name_fallback():
    out = _tool("anage_species").run({"species": "naked mole-rat"})
    assert out["status"] == "success"
    assert out["matched_by"] == "common_name"
    assert out["records"][0]["Genus"] == "Heterocephalus"


def test_anage_missing_param():
    out = _tool("anage_species").run({})
    assert out["status"] == "error"
    assert "species" in out["error"]


def test_anage_not_found():
    out = _tool("anage_species").run({"species": "Nonexistus speciei"})
    assert out["status"] == "error"


def test_cellage_gene_multiple_records():
    out = _tool("cellage_gene").run({"symbol": "tp53"})  # case-insensitive
    assert out["status"] == "success"
    assert out["symbol"] == "TP53"
    assert out["match_count"] == 2
    assert {r["Type of senescence"] for r in out["records"]} == {
        "Replicative",
        "Stress-induced",
    }


def test_cellage_gene_not_found():
    out = _tool("cellage_gene").run({"symbol": "FAKEGENE"})
    assert out["status"] == "error"


def test_drugage_substring_search():
    out = _tool("drugage_compound").run({"compound": "rapa"})
    assert out["status"] == "success"
    assert out["total_matches"] == 1
    assert out["records"][0]["compound_name"] == "Rapamycin"
    assert out["truncated"] is False


def test_drugage_limit_truncates():
    out = _tool("drugage_compound").run({"compound": "m", "limit": 1})
    assert out["status"] == "success"
    assert out["total_matches"] >= 2
    assert out["returned"] == 1
    assert out["truncated"] is True


def test_drugage_not_found():
    out = _tool("drugage_compound").run({"compound": "zzzznodrug"})
    assert out["status"] == "error"


def test_unknown_operation():
    """An unrecognised operation returns an error dict, not an exception."""
    out = _tool("bogus_op").run({"species": "Homo sapiens"})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]


def test_download_failure_returns_error(monkeypatch):
    """A network failure is converted to an error dict, never raised."""
    hagr._CACHE.clear()

    def boom(url, *args, **kwargs):
        raise hagr.requests.exceptions.RequestException("network down")

    monkeypatch.setattr(hagr.requests, "get", boom)
    out = _tool("anage_species").run({"species": "Homo sapiens"})
    assert out["status"] == "error"
    assert "Download failed" in out["error"]
