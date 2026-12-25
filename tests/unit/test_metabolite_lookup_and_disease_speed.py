"""Metabolite tools: unknown names, PubChem failures, and cheap disease pages."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.metabolite_tool import MetaboliteTool

pytestmark = pytest.mark.unit

GET = "tooluniverse.metabolite_tool.requests.get"


def _tool(operation):
    return MetaboliteTool(
        {
            "name": "m",
            "parameter": {"properties": {"operation": {"const": operation}}},
        }
    )


def _run(operation, arguments, server):
    with patch(GET, side_effect=server) as get:
        result = _tool(operation).run({"operation": operation, **arguments})
    return result, [call.args[0] for call in get.call_args_list], get


def _response(payload, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = payload
    return response


def _pubchem(names, suggestions=()):
    """A PubChem that knows ``names`` ({name: cid}) and suggests ``suggestions``."""

    def server(url, **_):
        if "/autocomplete/" in url:
            return _response({"dictionary_terms": {"compound": list(suggestions)}})
        if "/xref/RegistryID/" in url:
            known = "HMDB0000122" in url
            return _response(
                {"IdentifierList": {"CID": [64689]}}, 200 if known else 404
            )
        if "/compound/name/" in url:
            name = url.split("/compound/name/")[1].split("/")[0]
            if name not in names:
                return _response({}, 404)
            return _response({"IdentifierList": {"CID": [names[name]]}})
        cid = int(url.split("/cid/")[1].split("/")[0])
        row = {"CID": cid}
        if cid in names.values() or cid == 64689:
            row["Title"] = "known"
        return _response({"PropertyTable": {"Properties": [row]}})

    return server


def test_a_nonsense_name_is_not_answered_with_another_compound():
    """'zzznotachemical' returned magnesium trichloroacetate as a success."""
    server = _pubchem({"EPA": 13685609}, ["EPA"])
    result, *_ = _run("get_info", {"compound_name": "zzznotachemical"}, server)
    assert result["status"] == "error"
    assert "EPA" in result["error"]
    result, *_ = _run("search", {"query": "zzznotachemical"}, server)
    assert result["data"]["results"] == []


def test_a_close_name_is_used_and_said():
    """Lipid classes such as glucocerebroside still resolve, with a note."""
    server = _pubchem({"Glucocerebrosides": 7}, ["Glucocerebrosides"])
    result, *_ = _run("get_info", {"compound_name": "glucocerebroside"}, server)
    assert result["data"]["pubchem_cid"] == 7
    assert result["metadata"]["matched_name"] == "Glucocerebrosides"


def test_an_unknown_cid_is_an_error():
    """It returned a success in which every field was null."""
    result, *_ = _run("get_info", {"pubchem_cid": 999999999}, _pubchem({}))
    assert result["status"] == "error" and "999999999" in result["error"]


def test_five_digit_hmdb_ids_resolve():
    """HMDB00122 is the pre-2017 spelling of HMDB0000122."""
    result, *_ = _run("get_info", {"hmdb_id": "HMDB00122"}, _pubchem({}))
    assert result["data"]["pubchem_cid"] == 64689


@pytest.mark.parametrize("operation", ["get_info", "get_diseases", "search"])
def test_a_busy_pubchem_is_not_an_unknown_compound(operation):
    """HTTP 503 read as 'could not resolve' or as no results."""
    arguments = {"query" if operation == "search" else "compound_name": "glucose"}
    result, *_ = _run(operation, arguments, lambda *a, **k: _response({}, 503))
    assert result["status"] == "error"
    assert "503" in result["error"]


def _disease_hits(entries):
    return {"total": len(entries), "hits": entries}


def test_only_the_returned_page_is_named():
    """One disease of cholesterol took minutes: every unnamed row was looked up."""
    hits = [
        {
            "_id": f"EFO:{i}",
            "ctd": {"chemical_related_to_disease": [{"chemical_name": "Cholesterol"}]},
        }
        for i in range(30)
    ]
    tool = _tool("get_diseases")
    resolver = MagicMock(return_value=("a disease", "EBI OLS (efo)"))
    tool._ctd_label_resolver._resolve_ontology_label = resolver
    with (
        patch.object(tool, "_resolve_to_cid", return_value=1),
        patch.object(tool, "_get_properties", return_value={"Title": "Cholesterol"}),
        patch.object(tool, "_get_synonyms", return_value=[]),
        patch(GET, return_value=_response(_disease_hits(hits))),
    ):
        result = tool.run({"operation": "get_diseases", "pubchem_cid": 1, "limit": 2})
    assert result["data"]["disease_count"] == 30
    assert [d["disease_name"] for d in result["data"]["diseases"]] == ["a disease"] * 2
    assert resolver.call_count == 2


def test_only_the_entries_of_this_chemical_are_downloaded():
    """The filter is sent upstream, with a full retry if its spelling misses."""
    entry = {"chemical_name": "cHoLesterol"}
    full = [{"_id": "MONDO:1", "mondo": {"label": "x"}}]
    sent = []

    def server(url, params=None, **_):
        sent.append(params)
        entries = [] if "jmespath" in params else [entry]
        full[0]["ctd"] = {"chemical_related_to_disease": entries}
        return _response(_disease_hits(full))

    with patch(GET, side_effect=server):
        rows = _tool("get_diseases")._ctd_diseases("cholesterol")
    assert "chemical_name=='Cholesterol'" in sent[0]["jmespath"]
    assert "jmespath" not in sent[1]
    assert len(rows) == 1
