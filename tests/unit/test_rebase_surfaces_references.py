"""Guard: REBASE surfaces the literature references it already downloads.

The allenz flat file carries, for every enzyme, a field <8> of reference
numbers, and the full citation list for those numbers at the tail of the same
file. The wrapper parsed fields <1>-<7> and dropped <8> and the citation list
entirely, so every enzyme record came back with no provenance even though the
papers that characterized it were in the payload already fetched.

Each assertion below names the reference provenance as the substance being
surfaced; all of them fail on the pre-fix wrapper, which has no reference
handling at all.
"""

import pytest

from tooluniverse.rebase_tool import (
    REBASETool,
    _parse_allenz,
    _parse_references,
    _resolve_references,
)

pytestmark = pytest.mark.unit

# A miniature allenz file: two enzyme blocks plus the numbered citation list.
# Reference numbers in the citation list are right-justified the way REBASE
# writes them (a leading space on the sub-1000 ids), which the parser must
# tolerate.
FIXTURE = """REBASE version 999
<ENZYME NAME>   Enzyme name.
<1>EcoRI
<2>
<3>Escherichia coli RY13
<4>R.N. Yoshimori
<5>G^AATTC
<6>3(6)
<7>BIJNQRSVXZ
<8>63,1235,9999
<1>BamHI
<2>
<3>Bacillus amyloliquefaciens H
<4>F. Young
<5>G^GATCC
<6>
<7>NRV
<8>1235
  63.  Albertsen, H.M., Le Paslier, D., (1989) Genomics, vol. 4, pp. 23.
1235.  Greene, P.J., Betlach, M.C., Boyer, H.W., (1974) Methods Mol. Biol.
"""


def _references_for(name):
    records = _parse_allenz(FIXTURE)
    return next(r for r in records if r["name"] == name)["references"]


def test_each_enzyme_record_carries_a_references_list():
    # The field axis: a record a caller is handed must expose field <8>.
    for name in ("EcoRI", "BamHI"):
        refs = _references_for(name)
        assert isinstance(refs, list) and refs, f"{name} lost its references"
        assert all({"ref_id", "citation"} <= set(r) for r in refs)


def test_reference_numbers_resolve_to_the_citation_in_the_same_file():
    # The citation text (the provenance a caller cites) must be surfaced, not
    # just the opaque reference number.
    refs = {r["ref_id"]: r["citation"] for r in _references_for("EcoRI")}
    assert refs["63"] is not None and "Albertsen" in refs["63"]
    assert refs["1235"] is not None and "Greene" in refs["1235"]


def test_right_justified_reference_numbers_are_parsed():
    # Sub-1000 ids are written with a leading space; a '^\\d' match would miss
    # them and lose the earliest (often primary) reference.
    citations = _parse_references(FIXTURE)
    assert "63" in citations and "Albertsen" in citations["63"]


def test_a_reference_number_with_no_entry_is_kept_with_a_null_citation():
    # No fabrication: an unresolved number is reported, not dropped or faked.
    refs = {r["ref_id"]: r["citation"] for r in _references_for("EcoRI")}
    assert "9999" in refs and refs["9999"] is None


def test_resolve_references_splits_the_comma_separated_field():
    resolved = _resolve_references("63,1235", {"63": "A", "1235": "B"})
    assert [r["ref_id"] for r in resolved] == ["63", "1235"]
    assert resolved[0]["citation"] == "A"


def test_tool_run_surfaces_references_to_the_caller():
    # End to end: the caller of the tool receives the references, injected
    # cache so the test does not reach the network.
    REBASETool._cache = _parse_allenz(FIXTURE)
    try:
        tool = REBASETool({"fields": {"operation": "get_enzyme"}})
        result = tool.run({"name": "EcoRI"})
        assert result["status"] == "success"
        refs = result["data"]["references"]
        assert any(r["citation"] and "Albertsen" in r["citation"] for r in refs)
    finally:
        REBASETool._cache = None
