"""Reactome reported an organism it does not hold as a service failure.

Reactome curates or infers pathways for 16 species (/data/species/main); the 99
in /data/species/all include 83 it only names as the source of inferred events.
Asked for one of those 83, or for any other organism, its Content Service
answers with an error that says nothing about species -- confirmed live for
Arabidopsis thaliana (taxon 3702), which is in `all` and not in `main`:

    /data/pathways/top/3702    -> HTTP 404
    /data/eventsHierarchy/3702 -> HTTP 500, "Something unexpected happened and
                                  the error has been reported."

and the wrapper passed that through as "Reactome API returned HTTP 500", which
is what a real outage looks like. Reactome's own list of the species it has
pathways for settles it; it is now consulted on an error from a request that
carried a species, and an error with no species, or for a species Reactome does
have pathways for, is reported as before.
"""

from unittest.mock import MagicMock, patch

from tooluniverse.reactome_tool import ReactomeRESTTool

_SPECIES = [
    {"displayName": "Homo sapiens", "name": ["Homo sapiens"], "taxId": "9606"},
    {"displayName": "Mus musculus", "name": ["Mus musculus"], "taxId": "10090"},
]


def _tool(name, endpoint, properties):
    return ReactomeRESTTool(
        {
            "name": name,
            "endpoint": endpoint,
            "parameter": {"type": "object", "properties": properties},
        }
    )


def _failing(status_code, body):
    response = MagicMock()
    response.status_code = status_code
    response.text = body
    response.headers = {"Content-Type": "application/json"}
    return response


def _run(tool, arguments, status_code, body, species_list=_SPECIES):
    species_calls = []

    def fake_get(url, timeout=None, **kwargs):
        species_calls.append(url)
        listed = MagicMock()
        listed.status_code = 200 if species_list is not None else 503
        listed.json.return_value = species_list
        return listed

    with patch(
        "tooluniverse.reactome_tool.request_with_retry",
        return_value=_failing(status_code, body),
    ):
        with patch("tooluniverse.reactome_tool.requests.get", side_effect=fake_get):
            result = tool.run(arguments)
    return result, species_calls


def test_a_species_reactome_does_not_hold_is_named_as_such():
    tool = _tool(
        "Reactome_get_events_hierarchy",
        "/data/eventsHierarchy/{species}",
        {"species": {"type": ["string", "integer"]}},
    )

    result, species_calls = _run(
        tool,
        {"species": "Arabidopsis thaliana"},
        500,
        '{"code":500,"reason":"INTERNAL_SERVER_ERROR"}',
    )

    assert result["status"] == "error"
    assert "no pathway data for species" in result["error"]
    assert "not a failure of the service" in result["error"]
    # /data/species/main, not /data/species/all: `all` lists 99 species, 83 of
    # which Reactome only names as the source of inferred events and holds no
    # pathways for -- Arabidopsis thaliana among them.
    assert any(url.endswith("/data/species/main") for url in species_calls)


def test_a_species_reactome_holds_keeps_the_plain_http_error():
    tool = _tool(
        "Reactome_get_events_hierarchy",
        "/data/eventsHierarchy/{species}",
        {"species": {"type": ["string", "integer"]}},
    )

    result, _ = _run(tool, {"species": "Homo sapiens"}, 500, "{}")

    assert result["status"] == "error"
    assert result["error"] == "Reactome API returned HTTP 500"


def test_an_error_without_a_species_does_not_ask_for_the_species_list():
    tool = _tool(
        "Reactome_get_pathway",
        "/data/pathway/{stId}",
        {"stId": {"type": "string"}},
    )

    result, species_calls = _run(tool, {"stId": "R-HSA-99999999"}, 404, "{}")

    assert result["error"] == "Reactome API returned HTTP 404"
    assert species_calls == []


def test_an_unreadable_species_list_leaves_the_http_error_alone():
    tool = _tool(
        "Reactome_get_events_hierarchy",
        "/data/eventsHierarchy/{species}",
        {"species": {"type": ["string", "integer"]}},
    )

    result, _ = _run(
        tool, {"species": "Arabidopsis thaliana"}, 500, "{}", species_list=None
    )

    assert result["error"] == "Reactome API returned HTTP 500"
