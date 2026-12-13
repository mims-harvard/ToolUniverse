"""Clinical-society guideline search/listing rows must surface the fields that
tell a caller whether a hit is a practice guideline and let them cite it.

The ADA / AHA-ACC / NCCN guideline tools search PubMed and build each result
row through ``_build_article_result``. That builder returned nine keys --
``title``, ``abstract``, ``year``, ``pmid``, ``url``, ``pmc_url``, ``doi``,
``journal``, ``publication_date`` -- and dropped, on every row, the PubMed
fields that are the substance of a *guideline* finder:

* ``publication_types`` (esummary ``pubtype``): PubMed stamps each record with
  "Practice Guideline", "Guideline", "Review", "Editorial" etc. For a tool
  whose job is to find clinical practice guidelines this is the field that
  says whether a hit IS one, and it reached no caller.
* ``authors`` (esummary ``authors``): the writing committee a guideline is
  attributed to (27 named authors on the 2022 AHA/ACC/HFSA heart-failure
  guideline, PMID 35363499).
* ``volume`` / ``issue`` / ``pages``: the citation locus
  ("Circulation 2022;145(18):e895-e1032") needed to cite the guideline.

It also cut the abstract to 2000 characters in silence -- a caller could not
tell a 2000-char abstract from one that ends there. The row now discloses
``abstract_truncated`` and, when cut, ``abstract_full_length``.

Each case names the field and why it is the substance of the answer. All of
them fail against the pre-fix nine-key ``_build_article_result``. The builder
is a pure function of an esummary record, so this guard needs no network.
"""

import pytest

from tooluniverse.clinical_society_tools import _build_article_result

pytestmark = pytest.mark.unit


def _summary(abstract_len=1000):
    """One fully-populated esummary record, shaped as NCBI returns it, plus a
    separate abstract string of the requested length."""
    summary = {
        "title": "2022 AHA/ACC/HFSA Guideline for the Management of Heart Failure",
        "pubdate": "2022 May 3",
        "source": "Circulation",
        "volume": "145",
        "issue": "18",
        "pages": "e895-e1032",
        # A guideline carries several publication types; "Practice Guideline"
        # is the one that distinguishes it from a commentary on it.
        "pubtype": ["Journal Article", "Review", "Practice Guideline"],
        "authors": [
            {"name": "Heidenreich PA", "authtype": "Author"},
            {"name": "Bozkurt B", "authtype": "Author"},
            {"name": "Yancy CW", "authtype": "Author"},
        ],
        "articleids": [
            {"idtype": "pubmed", "value": "35363499"},
            {"idtype": "doi", "value": "10.1161/CIR.0000000000001063"},
        ],
    }
    return summary, "A" * abstract_len


# field -> (expected value, why it is the substance of the record)
MEASURED = {
    "publication_types": (
        ["Journal Article", "Review", "Practice Guideline"],
        "whether the hit is a Practice Guideline -- the substance of a guideline finder",
    ),
    "authors": (
        ["Heidenreich PA", "Bozkurt B", "Yancy CW"],
        "the writing committee a guideline is attributed to",
    ),
    "volume": ("145", "citation locus needed to cite the guideline"),
    "issue": ("18", "citation locus needed to cite the guideline"),
    "pages": ("e895-e1032", "citation locus needed to cite the guideline"),
}


@pytest.mark.parametrize(("field", "spec"), sorted(MEASURED.items()))
def test_row_carries_field(field, spec):
    expected, reason = spec
    summary, abstract = _summary()
    row = _build_article_result("35363499", summary, abstract)
    assert field in row, f"{field} dropped ({reason})"
    assert row[field] == expected, f"{field} wrong ({reason})"


def test_abstract_truncation_is_disclosed():
    """A 2000-char cut that is kept must say so and give the full length."""
    summary, abstract = _summary(abstract_len=2500)
    row = _build_article_result("35363499", summary, abstract)
    assert len(row["abstract"]) == 2000
    assert row["abstract_truncated"] is True
    assert row["abstract_full_length"] == 2500


def test_short_abstract_not_marked_truncated():
    summary, abstract = _summary(abstract_len=500)
    row = _build_article_result("35363499", summary, abstract)
    assert row["abstract_truncated"] is False
    assert "abstract_full_length" not in row
    assert len(row["abstract"]) == 500


def test_original_fields_are_still_present():
    """Widening must not drop what the row already carried."""
    summary, abstract = _summary()
    row = _build_article_result("35363499", summary, abstract)
    for field in ("title", "abstract", "year", "pmid", "url", "doi", "journal"):
        assert field in row
    assert row["pmid"] == "35363499"
    assert row["doi"] == "10.1161/CIR.0000000000001063"
    assert row["year"] == 2022
