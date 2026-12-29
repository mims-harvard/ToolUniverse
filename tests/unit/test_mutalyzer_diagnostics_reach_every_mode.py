"""Two of Mutalyzer's three modes lost the diagnostics the third reports.

Mutalyzer answers an invalid or non-retrievable description with HTTP 422 and
a ``custom`` body carrying the specific codes. #1194 surfaced those on the
normalize path only, so the other two modes still reduced them to an opaque
HTTP failure. Measured live on the same input:

    Mutalyzer_normalize_variant "not-an-hgvs"
        -> {"error": "Errors encountered. Check the 'custom' field.",
            "error_details": [{"code": "ESYNTAXUEOF",
                               "details": "Unexpected end of input."}]}
    Mutalyzer_parse_hgvs "not-an-hgvs"
        -> {"error": "Unexpected error querying Mutalyzer: 422 Client Error:
                      UNPROCESSABLE ENTITY for url: ..."}

Separately, back_translate answered a description it cannot use with HTTP 200
and an empty list, so three different things were one answer. Measured live:

    back_translate/not-an-hgvs               -> 200 []
    back_translate/NP_999999.1:p.Asp92Tyr    -> 200 []
    back_translate/NP_002993.1:p.Asp92Tyr    -> 200 ["NM_003002.4:c.(274G>T)"]

and NP_999999.1 turns out not to be a nonexistent accession at all but a RAT
one (related_references: gene Or2v1, assemblies GRCr8 and SHRSP_T2T), while
NP_002993.1 carries GRCh38.p14 / GRCh37.p13.
"""

import json

import pytest

import tooluniverse.mutalyzer_tool as module
from tooluniverse.mutalyzer_tool import MutalyzerTool

pytestmark = pytest.mark.unit

SYNTAX_422 = {
    "custom": {
        "errors": [
            {"code": "ESYNTAXUEOF", "details": "Unexpected end of input."},
        ]
    },
    "message": "Errors encountered. Check the 'custom' field.",
}


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(
                "raise_for_status() was reached, so the 422 diagnostics were "
                "dropped instead of being read out of the body"
            )


def _tool(endpoint_type, responses, monkeypatch):
    """`responses` maps a URL substring to the FakeResponse to answer with."""
    requested = []

    def fake_get(url, **kwargs):
        requested.append(url)
        for fragment, response in responses.items():
            if fragment in url:
                return response
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(module.requests, "get", fake_get)
    tool = MutalyzerTool(
        {
            "name": f"Mutalyzer_{endpoint_type}",
            "type": "MutalyzerTool",
            "parameter": {"type": "object", "properties": {}},
            "fields": {"endpoint_type": endpoint_type},
        }
    )
    return tool, requested


def test_parse_hgvs_reports_the_same_diagnostics_as_normalize(monkeypatch):
    tool, _ = _tool(
        "description_to_model",
        {"description_to_model": FakeResponse(SYNTAX_422, 422)},
        monkeypatch,
    )
    result = tool.run({"variant": "not-an-hgvs"})

    assert result["status"] == "error"
    # On origin/main this was "Unexpected error querying Mutalyzer: 422 Client
    # Error: UNPROCESSABLE ENTITY for url: ..." with no error_details key.
    assert result["error_details"] == [
        {"code": "ESYNTAXUEOF", "details": "Unexpected end of input."}
    ]
    assert "422" not in result["error"]


def test_normalize_keeps_reporting_them(monkeypatch):
    """The mode #1194 repaired must not regress while the others are brought up
    to it."""
    tool, _ = _tool(
        "normalize", {"normalize": FakeResponse(SYNTAX_422, 422)}, monkeypatch
    )
    result = tool.run({"variant": "not-an-hgvs"})

    assert result["status"] == "error"
    assert result["error_details"] == [
        {"code": "ESYNTAXUEOF", "details": "Unexpected end of input."}
    ]


def test_back_translate_refuses_a_description_that_is_not_protein_hgvs(monkeypatch):
    """A description Mutalyzer answers with an empty list because it could never
    parse it must not be reported as a successful lookup of zero results."""
    tool, requested = _tool("back_translate", {}, monkeypatch)
    result = tool.run({"variant": "not-an-hgvs"})

    # On origin/main: {"status": "success", "data": {"dna_descriptions": [],
    # "count": 0}} -- indistinguishable from a real "no DNA description".
    assert result["status"] == "error"
    assert "protein-level HGVS" in result["error"]
    # And it is refused without spending a request on an answer that cannot mean
    # anything.
    assert requested == []


def test_an_empty_back_translation_says_which_absence_it_is(monkeypatch):
    tool, requested = _tool(
        "back_translate",
        {
            "back_translate": FakeResponse([], 200),
            "related_references": FakeResponse(
                {
                    "assemblies": [
                        {"name": "GRCr8", "accession": "NC_086028.1"},
                        {"name": "SHRSP_T2T", "accession": "NC_141543.1"},
                    ],
                    "genes": [{"name": "Or2v1"}],
                },
                200,
            ),
        },
        monkeypatch,
    )
    result = tool.run({"variant": "NP_999999.1:p.Asp92Tyr"})
    data = result["data"]

    assert data["count"] == 0
    # On origin/main there was no empty_result_reason and no reference block:
    # a rat accession's empty answer read exactly like "this change has no DNA
    # description".
    assert data["reference"]["accession"] == "NP_999999.1"
    assert data["reference"]["assemblies"] == ["GRCr8", "SHRSP_T2T"]
    assert "GRCr8" in data["empty_result_reason"]
    assert "NOT evidence" in data["empty_result_reason"]
    assert any("related_references" in url for url in requested)


def test_a_real_back_translation_gains_no_excuse(monkeypatch):
    """When the service answers, nothing is added and no extra request is made."""
    tool, requested = _tool(
        "back_translate",
        {"back_translate": FakeResponse(["NM_003002.4:c.(274G>T)"], 200)},
        monkeypatch,
    )
    data = tool.run({"variant": "NP_002993.1:p.Asp92Tyr"})["data"]

    assert data["count"] == 1
    assert data["dna_descriptions"] == ["NM_003002.4:c.(274G>T)"]
    assert "empty_result_reason" not in data
    assert "reference" not in data
    assert not any("related_references" in url for url in requested)


def test_the_configs_declare_what_the_tools_now_return():
    from pathlib import Path

    config = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "data"
        / "mutalyzer_tools.json"
    )
    tools = {t["name"]: t for t in json.loads(config.read_text())}

    assert (
        "error_details" in tools["Mutalyzer_parse_hgvs"]["return_schema"]["properties"]
    )
    back = tools["Mutalyzer_back_translate"]["return_schema"]["properties"]
    assert "empty_result_reason" in back
    assert "reference" in back
