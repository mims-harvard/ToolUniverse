"""PubChem_get_compound_synonyms_by_CID handed back thousands of names at once.

The tool's own description promised "complete list of synonyms" and it kept
that promise literally: measured live on 2026-12-29, CID 702 (ethanol) has
9,523 synonyms and all 9,523 came back in one answer, with no count, no limit
and no offset. Its siblings over the same InformationList shape
(PubChem_get_compound_xrefs_by_CID and the assay-id lists) have been paged with
``fields.page_mode: "lists"`` since the round that found PubChem lists coming
"whole or cut at 10 without saying so"; the synonym list was left out of it.

It now uses the same pager with a page of 200 -- a list of names is far more
expensive to read than a list of identifiers, so it sets its own default
through ``fields.page_size_default`` rather than the 5,000 the identifier lists
use. ``metadata.total_results`` still gives the full count.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pubchem_tool import PubChemRESTTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"
SYNONYMS = "PubChem_get_compound_synonyms_by_CID"
XREFS = "PubChem_get_compound_xrefs_by_CID"


def _config(name):
    tools = json.loads((DATA / "pubchem_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == name)


def _run(name, arguments, body):
    resp = MagicMock(status_code=200, text=json.dumps(body))
    resp.json.return_value = body
    resp.headers = {"content-type": "application/json"}
    resp.url = ""
    tool = PubChemRESTTool(_config(name))
    with patch("tooluniverse.pubchem_tool.requests.get", return_value=resp):
        return tool.run(arguments)


def _synonym_body(count, cid=702):
    return {
        "InformationList": {
            "Information": [
                {"CID": cid, "Synonym": [f"name-{i}" for i in range(count)]}
            ]
        }
    }


def _names(result):
    return result["data"]["InformationList"]["Information"][0]["Synonym"]


def test_a_long_synonym_list_comes_back_as_one_page_with_the_total():
    result = _run(SYNONYMS, {"cid": 702}, _synonym_body(9523))
    assert result["status"] == "success"
    assert len(_names(result)) == 200
    assert result["metadata"]["total_results"] == 9523
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["next_offset"] == 200


def test_the_caller_can_ask_for_a_later_page():
    result = _run(
        SYNONYMS, {"cid": 702, "limit": 5, "offset": 200}, _synonym_body(9523)
    )
    assert _names(result) == [f"name-{i}" for i in range(200, 205)]
    assert result["metadata"]["offset"] == 200
    assert result["metadata"]["next_offset"] == 205


def test_a_short_list_is_returned_whole_and_says_so():
    result = _run(SYNONYMS, {"cid": 2244}, _synonym_body(172, cid=2244))
    assert len(_names(result)) == 172
    assert result["metadata"]["total_results"] == 172
    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["next_offset"] is None


def test_the_identifier_lists_keep_their_own_larger_page():
    """page_size_default is per-config: xrefs must not drop to 200."""
    body = {
        "InformationList": {
            "Information": [
                {"CID": 2244, "RegistryID": [f"id-{i}" for i in range(467)]}
            ]
        }
    }
    result = _run(XREFS, {"cid": 2244, "xref_types": ["RegistryID"]}, body)
    assert result["metadata"]["limit"] == 5000
    assert len(result["data"]["InformationList"]["Information"][0]["RegistryID"]) == 467


def test_the_config_declares_the_paging_it_does():
    config = _config(SYNONYMS)
    assert config["fields"]["page_mode"] == "lists"
    assert config["fields"]["page_size_default"] == 200
    assert set(config["parameter"]["properties"]) >= {"cid", "limit", "offset"}
