"""The hyphen in a PubMed field tag is part of its name.

Fix-R9C-1 replaces hyphens with spaces so NCBI's term-mapping decomposes a
hyphenated compound instead of matching it as one phrase, but it was applied to
the whole query -- including PubMed's own tag names, which contain a hyphen.
Measured live against eutils (db=pubmed, retmax=0) on 2026-12-29:

    malaria vaccine AND ("2020/01/01"[Date - Publication]
                         : "2021/12/31"[Date - Publication])       1096
    the same with "[Date   Publication]"                               0
    malaria vaccine AND ("2020"[Date - Entry] : "2021"[Date - Entry]) 1039
    the same with "[Date   Entry]"                                   117

A misspelt tag does not fail: PubMed drops the restriction and matches the
date strings as free text, and says nothing about it -- ``errorlist`` came back
with an empty ``fieldsnotfound`` in both rewritten cases -- so the caller got
no results, or a different result set, with no sign why.
"""

import pytest

from tooluniverse.pubmed_tool import PubMedRESTTool

pytestmark = pytest.mark.unit


def _tool():
    return PubMedRESTTool(
        {
            "name": "PubMed_search_articles",
            "fields": {
                "endpoint": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                "db": "pubmed",
                "retmode": "json",
            },
        }
    )


@pytest.mark.parametrize(
    "tag",
    [
        "[Date - Publication]",
        "[Date - Entry]",
        "[Date - Create]",
        "[Author - First]",
        "[Author - Corporate]",
    ],
)
def test_a_field_tag_reaches_ncbi_spelled_as_pubmed_spells_it(tag):
    params = _tool()._build_params({"query": f'"2020/01/01"{tag}'})
    assert tag in params["term"]


def test_free_text_around_a_field_tag_is_still_decomposed():
    params = _tool()._build_params(
        {
            "query": (
                'CYP3A5-guided tacrolimus AND ("2020/01/01"[Date - Publication] '
                ': "2021/12/31"[Date - Publication])'
            )
        }
    )
    assert params["term"] == (
        'CYP3A5 guided tacrolimus AND ("2020/01/01"[Date - Publication] '
        ': "2021/12/31"[Date - Publication])'
    )


def test_hyphenated_compound_without_a_tag_is_unchanged_by_this_fix():
    params = _tool()._build_params(
        {"query": "CYP3A5-guided tacrolimus dosing kidney transplant"}
    )
    assert params["term"] == "CYP3A5 guided tacrolimus dosing kidney transplant"
