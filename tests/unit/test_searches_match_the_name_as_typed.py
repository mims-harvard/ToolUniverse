"""A correctly named gene, structure, species or country must not read as absent.

Three services match a filter value exactly as sent: the Allen Brain Atlas RMA
query language (`$eq`/`$li` are case-sensitive), EBI Search's TAXONOMY field
(taxon ids only) and LAPIS (country/region/division spellings). Each used to
answer a correctly spelt value with an empty, successful result.
"""

import json

import pytest

pytestmark = pytest.mark.unit

from tooluniverse import allen_brain_tool, cov_spectrum_tool, mirna_tool


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.url = "https://example.invalid"

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(f"unexpected status {self.status_code}")


# --- Allen Brain Atlas ----------------------------------------------------


def _allen(monkeypatch, payload=None):
    seen = {}

    def fake_get(url, params=None, timeout=None):
        seen["criteria"] = (params or {}).get("criteria")
        return _Response(
            payload
            if payload is not None
            else {"success": True, "msg": [], "total_rows": 0}
        )

    monkeypatch.setattr(allen_brain_tool.requests, "get", fake_get)
    return seen


def _tool(query_type):
    return allen_brain_tool.AllenBrainTool(
        {"name": "t", "type": "AllenBrainTool", "fields": {"query_type": query_type}}
    )


def test_gene_acronym_is_matched_without_regard_to_case(monkeypatch):
    """Gene acronym is matched without regard to case."""
    seen = _allen(monkeypatch)
    _tool("gene_search").run({"gene_acronym": "gad1"})
    assert "acronym$il'gad1'" in seen["criteria"]


def test_gene_name_search_is_matched_without_regard_to_case(monkeypatch):
    """Gene name search is matched without regard to case."""
    seen = _allen(monkeypatch)
    _tool("gene_search").run({"gene_name": "PARVALBUMIN"})
    assert "name$il'*PARVALBUMIN*'" in seen["criteria"]


def test_structure_search_is_matched_without_regard_to_case(monkeypatch):
    """Structure search is matched without regard to case."""
    seen = _allen(monkeypatch)
    _tool("structure_search").run({"acronym": "ca1"})
    assert "acronym$il'ca1'" in seen["criteria"]
    _tool("structure_search").run({"name": "Hippocampus"})
    assert "name$il'*Hippocampus*'" in seen["criteria"]


def test_expression_datasets_match_the_acronym_without_regard_to_case(monkeypatch):
    """Expression datasets match the acronym without regard to case."""
    seen = _allen(monkeypatch)
    _tool("expression_data").run({"gene_acronym": "gad1"})
    assert "genes[acronym$il'gad1']" in seen["criteria"]


def test_a_name_with_an_apostrophe_is_refused_with_a_reason(monkeypatch):
    """A name with an apostrophe is refused with a reason."""
    _allen(monkeypatch)
    result = _tool("gene_search").run({"gene_name": "5'-nucleotidase"})
    assert result["status"] == "error"
    assert "apostrophe" in result["error"]


def test_a_refused_query_reports_what_the_atlas_said(monkeypatch):
    """A refused query reports what the atlas said."""
    _allen(
        monkeypatch,
        payload={"success": False, "msg": "line 1, column 81: mismatched character"},
    )
    result = _tool("gene_search").run({"gene_acronym": "Gad1"})
    assert result["status"] == "error"
    assert "mismatched character" in result["error"]


# --- EBI Search / RNAcentral species filter -------------------------------


def test_a_species_outside_the_local_map_is_resolved_to_a_taxon_id(monkeypatch):
    """A species outside the local map is resolved to a taxon id."""
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append((url, params))
        if "ena/taxonomy" in url:
            return _Response([{"taxId": "9913", "scientificName": "Bos taurus"}])
        return _Response({"hitCount": 0, "entries": []})

    monkeypatch.setattr(mirna_tool.requests, "get", fake_get)
    mirna_tool._RESOLVED_TAXIDS.clear()
    tool = mirna_tool.miRNASearchTool({"name": "t", "type": "miRNASearchTool"})
    result = tool.run({"query": "HOTAIR", "species": "cow"})
    assert result["status"] == "success"
    assert "TAXONOMY:9913" in result["metadata"]["query"]


def test_an_unresolvable_species_is_an_error_not_an_empty_result(monkeypatch):
    """An unresolvable species is an error not an empty result."""
    searched = []

    def fake_get(url, params=None, timeout=None):
        if "ena/taxonomy" in url:
            return _Response([])
        searched.append(url)
        return _Response({"hitCount": 0, "entries": []})

    monkeypatch.setattr(mirna_tool.requests, "get", fake_get)
    mirna_tool._RESOLVED_TAXIDS.clear()
    tool = mirna_tool.miRNASearchTool({"name": "t", "type": "miRNASearchTool"})
    result = tool.run({"query": "HOTAIR", "species": "Nowhereia"})
    assert result["status"] == "error"
    assert result["parameter"] == "species"
    assert not searched, "no search should be run with a filter that matches nothing"


# --- CoV-Spectrum / LAPIS location filters --------------------------------


@pytest.fixture
def _clear_lapis_cache():
    cache = getattr(cov_spectrum_tool.CoVSpectrumTool, "_FIELD_VALUES", {})
    cache.clear()
    yield
    cache.clear()


def _lapis(monkeypatch, values=("Switzerland", "Zürich")):
    getattr(cov_spectrum_tool.CoVSpectrumTool, "_FIELD_VALUES", {}).clear()
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        field = (params or {}).get("fields")
        if field and not params.get("pangoLineage"):
            name = field[0] if isinstance(field, list) else field
            return _Response({"data": [{name: v, "count": 1} for v in values]})
        seen["params"] = params
        return _Response({"data": [{"count": 517}]})

    monkeypatch.setattr(cov_spectrum_tool.requests, "get", fake_get)
    return seen


def _cov(operation="aggregated"):
    return cov_spectrum_tool.CoVSpectrumTool(
        {"name": "t", "type": "CoVSpectrumTool", "fields": {"operation": operation}}
    )


def test_a_country_in_the_wrong_case_still_counts_its_sequences(monkeypatch):
    """A country in the wrong case still counts its sequences."""
    seen = _lapis(monkeypatch)
    result = _cov().run({"pango_lineage": "JN.1", "country": "switzerland"})
    assert result["status"] == "success"
    assert seen["params"]["country"] == "Switzerland"
    assert result["metadata"]["filters"]["country_as_given"] == "switzerland"


def test_an_accent_is_not_required_to_name_a_division(monkeypatch):
    """An accent is not required to name a division."""
    seen = _lapis(monkeypatch)
    _cov().run({"division": "zurich"})
    assert seen["params"]["division"] == "Zürich"


def test_a_location_the_dataset_does_not_hold_is_an_error(monkeypatch):
    """A location the dataset does not hold is an error."""
    _lapis(monkeypatch)
    result = _cov().run({"country": "Helvetia"})
    assert result["status"] == "error"
    assert result["parameter"] == "country"
