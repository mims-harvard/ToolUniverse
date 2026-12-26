"""Trait queries of the GWAS Catalog tools: subtypes, retired IDs, outages.

Numbers are the Catalog's own on 2026-12-25: "breast cancer" (MONDO_0007254)
has 719 associations by itself and 3,141 with its more specific terms.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from tooluniverse import gwas_tool

pytestmark = pytest.mark.unit

CONFIGS = json.loads(
    (Path(gwas_tool.__file__).parent / "data" / "gwas_tools.json").read_text("utf-8")
)
TRAIT_TYPES = {
    "GWASAssociationSearch",
    "GWASStudySearch",
    "GWASVariantsForTrait",
    "GWASAssociationsForTrait",
    "GWASStudiesForTrait",
}


def _reply(body, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _run(type_name, arguments, labels=None, fail_labels=False):
    """Run a tool against a small Catalog; returns the result and its calls."""
    calls = []

    def get(url, params=None, **_kwargs):
        calls.append((url, dict(params or {})))
        if "ols4" in url:
            return _reply(
                {
                    "_embedded": {
                        "terms": [
                            {
                                "is_obsolete": params["short_form"] == "EFO_0001645",
                                "term_replaced_by": "http://purl.obolibrary.org/obo/"
                                "MONDO_0005010",
                            }
                        ]
                    }
                }
            )
        if url.endswith("/efo-traits"):
            if fail_labels:
                raise requests.exceptions.ReadTimeout("read timed out")
            return _reply({"_embedded": {"efo_traits": labels or []}})
        kind = "studies" if url.endswith("/studies") else "associations"
        if params.get("efo_id") in ("EFO_0001645", "EFO_9999999"):
            return _reply({"page": {"totalElements": 0}})
        total = 3141 if params.get("show_child_trait") == "true" else 719
        row = {
            "accession_id": "GCST1",
            "disease_trait": "x",
            "efo_traits": [{"efo_id": "EFO_0000001", "efo_trait": "another trait"}],
        }
        return _reply({"_embedded": {kind: [row]}, "page": {"totalElements": total}})

    config = next(c for c in CONFIGS if c["type"] == type_name)
    with patch("tooluniverse.gwas_tool.requests.get", side_effect=get):
        return getattr(gwas_tool, type_name)(config).run(arguments), calls


@pytest.mark.parametrize("type_name", sorted(TRAIT_TYPES))
def test_subtypes_are_included_unless_refused(type_name):
    result, _ = _run(type_name, {"efo_id": "MONDO_0007254"})
    assert result["metadata"]["pagination"]["totalElements"] == 3141
    assert result["metadata"]["includes_subtypes"] is True

    result, _ = _run(type_name, {"efo_id": "MONDO_0007254", "show_child_trait": False})
    assert result["metadata"]["pagination"]["totalElements"] == 719
    assert result["metadata"]["includes_subtypes"] is False


@pytest.mark.parametrize("type_name", sorted(TRAIT_TYPES))
def test_a_retired_id_is_followed_to_its_successor(type_name):
    result, _ = _run(type_name, {"efo_id": "EFO:0001645"})
    assert result["data"]
    assert result["metadata"]["efo_id_replaced"] == {
        "from": "EFO_0001645",
        "to": "MONDO_0005010",
    }


def test_an_id_without_successor_stays_empty():
    result, _ = _run("GWASAssociationsForTrait", {"efo_id": "EFO_9999999"})
    assert result["data"] == []
    assert "EFO_9999999" in result["note"]


@pytest.mark.parametrize(
    "type_name",
    ["GWASAssociationSearch", "GWASVariantsForTrait", "GWASAssociationsForTrait"],
)
def test_a_failed_lookup_is_neither_another_trait_nor_no_such_trait(type_name):
    # It used to fall through to the first study that mentions the words.
    result, calls = _run(type_name, {"disease_trait": "asthma"}, fail_labels=True)
    assert result["status"] == "error"
    assert result["retryable"] is True
    assert "says nothing about" in result["error"]
    assert len(calls) == 1


def test_configs_declare_the_switch_and_name_no_retired_id():
    for config in CONFIGS:
        declared = "show_child_trait" in config["parameter"]["properties"]
        assert declared == (config["type"] in TRAIT_TYPES), config["name"]
    assert "EFO_0001645" not in json.dumps(CONFIGS)
