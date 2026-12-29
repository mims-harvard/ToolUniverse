"""coding_variant_fraction answered 0.0 twice for an annotation it never counts.

Two defects in one computation:

1. `naive_fraction` is documented as the fraction "over all VAF-filtered
   records", but its numerator was counted over the CODING subset only -- a
   coding-restricted numerator over an unrestricted denominator.
2. An annotation outside the coding allowlist cannot be found in a search of the
   coding subset, so `fraction` is 0.0 by construction. Reported bare, with an
   empty `notes` list and status success, it reads as "this annotation does not
   occur in the data".

Measured on the table this test rebuilds: annotation=intron_variant returned
``{"matching_annotation": 0, "fraction": 0.0, "naive_fraction": 0.0,
"notes": []}`` for a table in which 3 of 6 VAF-filtered records ARE
intron_variant.
"""

import pytest

from tooluniverse.variant_fraction_tool import CodingVariantFractionTool

# 3 intron_variant, 1 synonymous_variant, 1 missense_variant, 1 3'UTR,
# every VAF below the 0.3 default threshold.
TABLE = """Sequence Ontology,variant allele frequency
synonymous_variant,0.10
missense_variant,0.12
intron_variant,0.05
intron_variant,0.06
intron_variant,0.07
3_prime_UTR_variant,0.08
"""


@pytest.fixture
def table(tmp_path):
    path = tmp_path / "variants.csv"
    path.write_text(TABLE, encoding="utf-8")
    return str(path)


def _run(table_path, annotation):
    tool = CodingVariantFractionTool(
        {
            "name": "coding_variant_fraction",
            "type": "CodingVariantFractionTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )
    result = tool.run({"file": table_path, "annotation": annotation})
    assert result["status"] == "success", result
    return result["data"]


def test_the_naive_fraction_counts_over_all_vaf_filtered_records(table):
    out = _run(table, "intron_variant")

    # 3 of the 6 VAF-filtered records are intron_variant. The old numerator was
    # counted over the 2 coding records, giving 0/6 = 0.0.
    assert out["matching_annotation_all_records"] == 3
    assert out["naive_fraction"] == pytest.approx(3 / 6)


def test_an_annotation_outside_the_coding_allowlist_says_so(table):
    out = _run(table, "intron_variant")

    # The coding-denominator numbers are still 0 -- that is what the tool
    # computes -- but the answer must not leave them to be read as an absence.
    assert out["matching_annotation"] == 0
    assert out["fraction"] == 0.0
    assert out["annotation_is_coding"] is False
    note = " ".join(out["notes"])
    assert "intron_variant" in note
    assert "by construction" in note


def test_a_coding_annotation_is_unaffected(table):
    out = _run(table, "synonymous_variant")

    assert out["annotation_is_coding"] is True
    assert out["coding_variants_below_vaf"] == 2
    assert out["matching_annotation"] == 1
    assert out["fraction"] == pytest.approx(0.5)
    # Only 1 record in the whole table is synonymous_variant, coding or not.
    assert out["matching_annotation_all_records"] == 1
    assert out["naive_fraction"] == pytest.approx(1 / 6)
    assert out["notes"] == []


def test_the_tool_writes_nothing_to_stdout(table, capsys):
    """A tool that prints corrupts every caller that parses stdout."""
    _run(table, "synonymous_variant")
    assert capsys.readouterr().out == ""
