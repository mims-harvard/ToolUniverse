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


def _allen(monkeypatch, payload=None, exact_rows=None, il_rows=None):
    """Record every criteria sent. exact_rows: what the $eq query returns."""
    seen = {"criteria": None, "all": []}

    def fake_get(url, params=None, timeout=None):
        criteria = (params or {}).get("criteria")
        seen["criteria"] = criteria
        seen["all"].append(criteria)
        if payload is not None:
            return _Response(payload)
        if "$eq" in (criteria or "") and exact_rows is not None:
            return _Response(
                {"success": True, "msg": exact_rows, "total_rows": len(exact_rows)}
            )
        if "$il" in (criteria or "") and il_rows is not None:
            return _Response(
                {"success": True, "msg": il_rows, "total_rows": len(il_rows)}
            )
        return _Response({"success": True, "msg": [], "total_rows": 0})

    monkeypatch.setattr(allen_brain_tool.requests, "get", fake_get)
    return seen


def _tool(query_type):
    return allen_brain_tool.AllenBrainTool(
        {"name": "t", "type": "AllenBrainTool", "fields": {"query_type": query_type}}
    )


def test_gene_acronym_is_matched_without_regard_to_case(monkeypatch):
    """Gene acronym is matched without regard to case when nothing matches exactly."""
    seen = _allen(monkeypatch, il_rows=[{"acronym": "GAD1"}])
    result = _tool("gene_search").run({"gene_acronym": "gad1"})
    assert "acronym$eq'gad1'" in seen["all"][0]
    assert "acronym$il'gad1'" in seen["criteria"]
    assert result["metadata"]["matched_case_insensitively"] is True


def test_an_exactly_spelt_acronym_keeps_its_exact_answer(monkeypatch):
    """An exactly spelt acronym keeps its exact answer.

    Case carries meaning: structure 'IC' is the inferior colliculus and 'ic'
    the internal capsule, so a value that matches exactly must not be widened.
    """
    rows = [{"acronym": "IC", "name": "Inferior colliculus"}]
    seen = _allen(monkeypatch, exact_rows=rows)
    result = _tool("structure_search").run({"acronym": "IC"})
    assert result["data"] == rows
    assert len(seen["all"]) == 1
    assert "$il" not in seen["all"][0]
    assert result["metadata"]["acronym_match"] == "exact"


def test_expression_datasets_keep_an_exact_acronym(monkeypatch):
    """Expression datasets keep an exact acronym."""
    rows = [{"id": 1, "failed": False}]
    seen = _allen(monkeypatch, exact_rows=rows)
    result = _tool("expression_data").run({"gene_acronym": "Gad1"})
    assert result["data"] == rows
    assert all("$il" not in c for c in seen["all"])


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
    assert "genes[acronym$eq'gad1']" in seen["all"][0]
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


def test_a_species_name_that_fits_several_taxa_is_refused(monkeypatch):
    """A species name that fits several taxa is refused, naming them."""
    searched = []

    def fake_get(url, params=None, timeout=None):
        if "ena/taxonomy" in url:
            return _Response(
                [
                    {
                        "taxId": "9479",
                        "scientificName": "Platyrrhini",
                        "rank": "parvorder",
                    },
                    {
                        "taxId": "9527",
                        "scientificName": "Cercopithecidae",
                        "rank": "family",
                    },
                ]
            )
        searched.append(url)
        return _Response({"hitCount": 0, "entries": []})

    monkeypatch.setattr(mirna_tool.requests, "get", fake_get)
    mirna_tool._RESOLVED_TAXIDS.clear()
    tool = mirna_tool.miRNASearchTool({"name": "t", "type": "miRNASearchTool"})
    result = tool.run({"query": "HOTAIR", "species": "monkey"})
    assert result["status"] == "error"
    assert "Platyrrhini" in result["error"] and "Cercopithecidae" in result["error"]
    assert not searched


def test_the_answer_names_the_taxon_the_filter_used(monkeypatch):
    """The answer names the taxon the filter used."""

    def fake_get(url, params=None, timeout=None):
        if "ena/taxonomy" in url:
            return _Response(
                [{"taxId": "9913", "scientificName": "Bos taurus", "rank": "species"}]
            )
        return _Response({"hitCount": 0, "entries": []})

    monkeypatch.setattr(mirna_tool.requests, "get", fake_get)
    mirna_tool._RESOLVED_TAXIDS.clear()
    tool = mirna_tool.miRNASearchTool({"name": "t", "type": "miRNASearchTool"})
    metadata = tool.run({"query": "HOTAIR", "species": "cow"})["metadata"]
    assert metadata["species_taxid"] == "9913"
    assert metadata["species_scientific_name"] == "Bos taurus"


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


def _lapis(monkeypatch, values=(("Switzerland", 517), ("Zürich", 86))):
    getattr(cov_spectrum_tool.CoVSpectrumTool, "_FIELD_VALUES", {}).clear()
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        field = (params or {}).get("fields")
        if field and not params.get("pangoLineage"):
            name = field[0] if isinstance(field, list) else field
            return _Response({"data": [{name: v, "count": c} for v, c in values]})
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


def test_an_exactly_spelt_location_wins_over_a_folded_one(monkeypatch):
    """An exactly spelt location wins over a folded one.

    LAPIS holds both "USA" (65,981 sequences) and "Usa" (1): folding alone
    would answer one of them for the other.
    """
    seen = _lapis(monkeypatch, values=(("USA", 65981), ("Usa", 1)))
    _cov().run({"division": "Usa"})
    assert seen["params"]["division"] == "Usa"
    seen = _lapis(monkeypatch, values=(("USA", 65981), ("Usa", 1)))
    _cov().run({"division": "usa"})
    assert seen["params"]["division"] == "USA"


def test_a_taxon_above_species_is_refused(monkeypatch):
    """A taxon above species is refused.

    RNAcentral files each sequence under its own species or strain and does not
    roll taxa up: TAXONOMY:7227 has 43,675 lncRNAs and its genus 7215 has none,
    so a genus filter would answer "0 hits" as a success.
    """
    searched = []

    def fake_get(url, params=None, timeout=None):
        if "ena/taxonomy" in url:
            return _Response(
                [{"taxId": "7215", "scientificName": "Drosophila", "rank": "genus"}]
            )
        searched.append(url)
        return _Response({"hitCount": 0, "entries": []})

    monkeypatch.setattr(mirna_tool.requests, "get", fake_get)
    mirna_tool._RESOLVED_TAXIDS.clear()
    tool = mirna_tool.miRNASearchTool({"name": "t", "type": "miRNASearchTool"})
    result = tool.run({"query": "let-7", "species": "Drosophila"})
    assert result["status"] == "error"
    assert "genus" in result["error"] and "7227" in result["error"]
    assert not searched


def test_a_strain_below_species_is_accepted(monkeypatch):
    """A strain below species is accepted."""

    def fake_get(url, params=None, timeout=None):
        if "ena/taxonomy" in url:
            return _Response(
                [
                    {
                        "taxId": "381124",
                        "scientificName": "Mus musculus molossinus",
                        "rank": "subspecies",
                    }
                ]
            )
        return _Response({"hitCount": 3, "entries": []})

    monkeypatch.setattr(mirna_tool.requests, "get", fake_get)
    mirna_tool._RESOLVED_TAXIDS.clear()
    tool = mirna_tool.miRNASearchTool({"name": "t", "type": "miRNASearchTool"})
    result = tool.run({"query": "let-7", "species": "Mus musculus molossinus"})
    assert result["status"] == "success"
    assert result["metadata"]["species_taxid"] == "381124"


def test_the_apostrophe_refusal_suggests_the_longest_part(monkeypatch):
    """The apostrophe refusal suggests the longest part of the name."""
    _allen(monkeypatch)
    result = _tool("gene_search").run({"gene_name": "5'-nucleotidase"})
    assert result["status"] == "error"
    assert "'-nucleotidase'" in result["error"]
