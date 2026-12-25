"""ClinVar tools take every identifier a ClinVar record is known by.

A VCV accession, what ClinVar's own pages show, was "Invalid uid"; an rsID in
variant_id was a success with 0 records; "BRAF V600E" listed MLH1 first.
"""

import pytest

from tooluniverse.clinvar_tool import (
    ClinVarGetVariantDetails,
    ClinVarSearchVariants,
)

pytestmark = pytest.mark.unit


def _tool(cls, ids=()):
    """A tool whose requests are recorded; esearch answers with ``ids``."""
    tool = cls({"name": "t", "fields": {}})
    tool.sent = []

    def request(endpoint, params=None, **_):
        tool.sent.append((endpoint, params))
        if endpoint == "/esearch.fcgi":
            data = {"esearchresult": {"idlist": list(ids), "count": str(len(ids))}}
        else:
            data = {"result": {i: {"title": i} for i in params["id"].split(",")}}
        return {"status": "success", "data": data, "url": "u"}

    tool._make_request = request
    return tool


@pytest.mark.parametrize("given", ["13961", "VCV000013961", "vcv000013961.123"])
def test_a_vcv_accession_is_its_variation_id(given):
    tool = _tool(ClinVarGetVariantDetails)
    result = tool.run({"variant_id": given})
    assert result["data"]["variant_id"] == "13961"
    assert [e for e, _ in tool.sent] == ["/esummary.fcgi"]


@pytest.mark.parametrize("given", ["RCV000014992", "RCV000014992.30"])
def test_an_rcv_accession_is_looked_up_without_its_version(given):
    tool = _tool(ClinVarGetVariantDetails, ids=["13961"])
    result = tool.run({"variant_id": given})
    assert result["data"]["variant_id"] == "13961"
    # ClinVar indexes accessions without the version.
    assert tool.sent[0][1]["term"] == "RCV000014992"
    # An RCV is one condition; the answer is the whole variation's aggregate.
    assert "aggregate" in result["data"]["identifier_note"]


def test_a_variation_id_needs_no_identifier_note():
    result = _tool(ClinVarGetVariantDetails).run({"variant_id": "VCV000013961"})
    assert "identifier_note" not in result["data"]


def test_an_rsid_of_several_records_names_them():
    tool = _tool(ClinVarGetVariantDetails, ids=["40389", "13961"])
    result = tool.run({"variant_id": "rs113488022"})
    assert result["status"] == "error"
    assert "40389, 13961" in result["error"]


@pytest.mark.parametrize(
    "arguments,term",
    [
        ({"variant_id": "rs80359550"}, "rs80359550"),
        ({"variant_id": "VCV000009325.7"}, "VCV000009325"),
        ({"variant_id": "9325"}, "9325[uid]"),
        ({"query": "BRAF V600E"}, 'BRAF[gene] AND "V600E"[Variant name]'),
        ({"query": "braf v600e"}, 'braf[gene] AND "v600e"[Variant name]'),
        ({"query": "diabetes type 2"}, '"diabetes type 2"[dis]'),
    ],
)
def test_the_search_term(arguments, term):
    tool = _tool(ClinVarSearchVariants, ids=["9325"])
    tool.run(arguments)
    assert tool.sent[0][1]["term"] == term


def test_a_change_the_name_index_lacks_is_searched_as_text():
    """ClinVar names MTHFR C677T c.665C>T; only the free text finds it."""
    tool = _tool(ClinVarSearchVariants)
    tool.run({"query": "MTHFR C677T"})
    terms = [params.get("term") for _, params in tool.sent]
    assert terms[0] == 'MTHFR[gene] AND "C677T"[Variant name]'
    assert "MTHFR C677T[All Fields]" in terms or "MTHFR C677T" in terms[-1]
