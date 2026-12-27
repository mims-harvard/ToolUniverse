"""Filters that could not match any record.

Proved live against both services on 2026-12-25; the counts in the comments are
the service's own.
"""

import json
from unittest.mock import patch

import pytest

from tooluniverse import bvbrc_tool, encode_tool

pytestmark = pytest.mark.unit


class _Resp:
    headers = {"Content-Range": "items 0-0/7"}
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


def _bvbrc(data_type, action="search", **arguments):
    """Run a BV-BRC tool against a recorded answer; returns the url asked."""
    asked = []

    def get(url, **kwargs):
        asked.append(url)
        return _Resp([{"genome_id": "83332.12"}])

    tool = bvbrc_tool.BVBRCTool(
        {"name": "x", "fields": {"data_type": data_type, "action": action}}
    )
    with patch.object(bvbrc_tool.requests, "get", get):
        result = tool.run({"limit": 1, **arguments})
    assert result["status"] == "success", result
    return asked[0], result


@pytest.mark.parametrize(
    "data_type,arguments,expected",
    [
        # 505,818 records of trimethoprim/sulfamethoxazole matched 0 unquoted.
        ("genome_amr", {"antibiotic": "trimethoprim/sulfamethoxazole"},
         "eq(antibiotic,%22trimethoprim%2Fsulfamethoxazole%22)"),
        # 3,109 SARS-CoV-2 X-ray structures matched 0 inside and(...).
        ("protein_structure", {"taxon_id": "2697049", "method": "X-ray diffraction"},
         "eq(method,%22X-ray%20diffraction%22)"),
        ("epitope", {"taxon_id": "11320", "epitope_type": "Linear peptide"},
         "eq(epitope_type,%22Linear%20peptide%22)"),
        # Bare, the colon is refused: HTTP 400 "Unknown converter".
        ("epitope", {"protein_name": "O157:H7"}, "eq(protein_name,%22O157%3AH7%22)"),
    ],
)
def test_a_value_rql_would_parse_is_quoted(data_type, arguments, expected):
    url, _ = _bvbrc(data_type, **arguments)
    assert expected in url


@pytest.mark.parametrize(
    "data_type,arguments,plain",
    [
        ("epitope", {"taxon_id": "11320"}, "eq(taxon_id,11320)"),
        ("genome_amr", {"genome_id": "83332.12"}, "eq(genome_id,83332.12)"),
        ("genome_feature", {"gene": "mecA"}, "eq(gene,mecA)"),
    ],
)
def test_a_value_rql_reads_as_written_is_not_quoted(data_type, arguments, plain):
    """eq(taxon_id,"1773") matches nothing: quoting is not free."""
    url, _ = _bvbrc(data_type, **arguments)
    assert plain in url


def test_a_value_with_a_comma_is_matched_whole():
    """Cut to its first word it answered 43,455 epitopes of other proteins."""
    url, _ = _bvbrc("epitope", protein_name="Intracellular growth locus, subunit C")
    assert (
        "eq(protein_name,%22Intracellular%20growth%20locus%2C%20subunit%20C%22)" in url
    )


@pytest.mark.parametrize("written", ["Metabolism", "METABOLISM", "metabolism"])
def test_a_superclass_is_matched_in_both_stored_spellings(written):
    url, _ = _bvbrc("subsystem", taxon_id="83332", superclass=written)
    assert "eq(superclass,METABOLISM)" in url
    assert "eq(superclass,Metabolism)" in url


def test_a_superclass_with_commas_is_matched_whole():
    url, _ = _bvbrc(
        "subsystem", taxon_id="83332", superclass="Stress Response, Defense, Virulence"
    )
    assert "%22Stress%20Response%2C%20Defense%2C%20Virulence%22" in url
    assert "%22STRESS%20RESPONSE%2C%20DEFENSE%2C%20VIRULENCE%22" in url


def _encode(fields, monkeypatch, answers, **arguments):
    asked = []

    def http_get(url, headers=None, timeout=30):
        asked.append(url)
        return answers[min(len(asked), len(answers)) - 1]

    monkeypatch.setattr(encode_tool, "_http_get", http_get)
    tool = encode_tool.ENCODESearchTool({"name": "x", "fields": fields, "settings": {}})
    return asked, tool.run(arguments)


def test_a_biosample_is_searched_by_its_own_organism_field(monkeypatch):
    """ENCODE_search_biosamples answered 0 for Homo sapiens; there are 21,416.

    `replicates.library.biosample.donor.organism.scientific_name` is a field of
    an Experiment, not of a Biosample.
    """
    asked, _ = _encode(
        {"search_type": "Biosample"},
        monkeypatch,
        [{"total": 1, "@graph": [{"accession": "ENCBS997DQU"}]}],
        organism="Homo sapiens",
        treatment="ethanol",
    )
    assert "organism.scientific_name=Homo+sapiens" in asked[0]
    assert "replicates" not in asked[0]
    assert "treatments.treatment_term_name=ethanol" in asked[0]


def test_an_experiment_keeps_the_organism_field_it_had(monkeypatch):
    asked, _ = _encode(
        {"search_type": "Experiment"},
        monkeypatch,
        [{"total": 1, "@graph": [{}]}],
        organism="Homo sapiens",
    )
    assert "replicates.library.biosample.donor.organism" in asked[0]


def test_a_plain_file_format_is_asked_for_as_a_format(monkeypatch):
    """file_type=bed matched 0 files; file_format=bed matches 737,668."""
    asked, _ = _encode(
        {"search_type": "File"},
        monkeypatch,
        [{"total": 1, "@graph": [{}]}],
        file_type="bed",
    )
    assert "file_format=bed" in asked[0]
    asked, _ = _encode(
        {"search_type": "File"},
        monkeypatch,
        [{"total": 1, "@graph": [{}]}],
        file_type="bed narrowPeak",
    )
    assert "file_type=bed+narrowPeak" in asked[0]


def test_an_assay_family_is_asked_of_the_field_that_holds_it(monkeypatch):
    """assay_title='ChIP-seq' matched 0 experiments; the family name is in
    assay_term_name, where it matches 12,569."""
    asked, result = _encode(
        {"search_type": "Experiment"},
        monkeypatch,
        [{"total": 0, "@graph": []}, {"total": 12569, "@graph": [{}]}],
        assay_title="ChIP-seq",
    )
    assert "assay_title=ChIP-seq" in asked[0]
    assert "assay_term_name=ChIP-seq" in asked[1]
    assert result["data"]["total"] == 12569
    assert "assay_term_name" in result["note"]


def test_a_name_neither_field_knows_stays_empty(monkeypatch):
    asked, result = _encode(
        {"search_type": "Experiment"},
        monkeypatch,
        [{"total": 0, "@graph": []}],
        assay_title="nonsense-seq",
    )
    assert result["data"]["total"] == 0
    assert "note" not in result
