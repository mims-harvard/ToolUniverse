"""OLS: EFO and Orphanet short ids, and terms similar to a retired one.

``ols_get_term_children`` answered 0 children for EFO:0004298, which has 26: the
id was turned into an OBO address, where EFO's terms are not. And
``ols_find_similar_terms`` searched for the text "obsolete_asthma" and found
nothing, although EFO names the MONDO term that replaces it.
"""

from unittest.mock import patch

import pytest
import requests

from tooluniverse.ols_tool import OLSTool, _expand_short_term_id

pytestmark = pytest.mark.unit

MONDO_ASTHMA = "http://purl.obolibrary.org/obo/MONDO_0004979"
RETIRED = {
    "label": ["obsolete_asthma"],
    "curie": "EFO:0000270",
    "isObsolete": True,
    "http://purl.obolibrary.org/obo/IAO_0100001": MONDO_ASTHMA,
}
NEAREST = {
    "elements": [
        {"iri": "http://www.ebi.ac.uk/efo/EFO_0000270", "label": ["obsolete_asthma"]},
        {"iri": "x:1", "label": ["obsolete_wheeze"], "isObsolete": True},
        {"iri": MONDO_ASTHMA, "label": ["asthma"], "curie": "MONDO:0004979"},
    ]
}


@pytest.mark.parametrize(
    ("short", "iri"),
    [
        ("EFO:0000408", "http://www.ebi.ac.uk/efo/EFO_0000408"),
        ("efo_0000408", "http://www.ebi.ac.uk/efo/EFO_0000408"),
        ("Orphanet:586", "http://www.orpha.net/ORDO/Orphanet_586"),
        ("ORDO:586", "http://www.orpha.net/ORDO/Orphanet_586"),
        ("hp:0002099", "http://purl.obolibrary.org/obo/HP_0002099"),
    ],
)
def test_a_short_id_becomes_the_address_its_ontology_uses(short, iri):
    assert _expand_short_term_id(short) == iri


def _similar(*replies):
    tool = OLSTool({"name": "ols_find_similar_terms"})
    with patch.object(tool, "_get_json", side_effect=replies) as get:
        result = tool._handle_find_similar_terms(
            {"term_id": "EFO:0000270", "ontology": "efo"}
        )
    return result["data"], get.call_args


def test_a_retired_term_is_searched_by_its_name_and_its_replacement_is_given():
    data, call = _similar(RETIRED, NEAREST)
    assert call.args[0] == "/api/v2/ontologies/efo/classes/llm_search"
    assert call.kwargs["params"]["q"] == "asthma"
    assert [t["label"] for t in data["similar_terms"]] == ["asthma"]
    assert data["source_term"]["replaced_by"] == MONDO_ASTHMA
    assert MONDO_ASTHMA in data["note"]


def test_the_text_search_that_steps_in_is_named_as_one():
    docs = {"response": {"docs": [{"iri": MONDO_ASTHMA, "label": "asthma"}]}}
    failed = requests.RequestException("timed out")
    data, call = _similar(RETIRED, failed, docs)
    assert call.args[0] == "/api/search"
    assert data["total"] == 1
    assert "Text search for 'asthma', not similarity" in data["note"]
