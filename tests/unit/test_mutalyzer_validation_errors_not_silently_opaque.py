"""Regression guard for Mutalyzer_normalize_variant swallowing the validation
diagnostics it exists to report.

WHY: Mutalyzer is an HGVS nomenclature *validator*. When a description is
invalid or its reference cannot be retrieved, the API answers HTTP 422 with a
`custom` body carrying the specific diagnostics, e.g. (confirmed live):

    GET https://mutalyzer.nl/api/normalize/NM_003002.4:c.274G>X   -> 422
      {"custom": {"errors": [{"code": "ESYNTAXUEOF",
                              "details": "Unexpected end of input.", ...}]},
       "message": "Errors encountered. Check the 'custom' field."}
    GET https://mutalyzer.nl/api/normalize/NM_000000.0:c.1A>T     -> 422
      {"custom": {"errors": [{"code": "ERETR",
                              "details": "`NM_000000.0` could not be retrieved;
                                          it may be an invalid reference ..."}]}}

The old wrapper called `resp.raise_for_status()` before reading the body, so
every 422 became the opaque string "Unexpected error querying Mutalyzer: 422
Client Error: UNPROCESSABLE ENTITY for url: ..." -- the code (ESYNTAXUEOF /
ERETR) and the human-readable reason were dropped. The success-path
`data.get("custom")` read that was supposed to catch them was dead code: a 200
response never carries a `custom` key.

The fix reads the 422 body and returns the diagnostics under `error_details`.
Restoring `raise_for_status()` before the body is read turns these assertions
red again.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.mutalyzer_tool import MutalyzerTool

pytestmark = pytest.mark.unit


def _tool():
    return MutalyzerTool(
        {
            "name": "Mutalyzer_normalize_variant",
            "type": "MutalyzerTool",
            "fields": {"endpoint_type": "normalize"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _resp(status, payload):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload

    def _raise():
        if status >= 400:
            import requests

            raise requests.exceptions.HTTPError(f"{status} Client Error")

    r.raise_for_status.side_effect = _raise
    return r


_SYNTAX_422 = {
    "custom": {
        "errors": [
            {
                "code": "ESYNTAXUEOF",
                "details": "Unexpected end of input.",
            }
        ],
        "input_description": "NM_003002.4:c.274G>X",
    },
    "message": "Errors encountered. Check the 'custom' field.",
}

_RETRIEVAL_422 = {
    "custom": {
        "corrected_description": "NM_000000.0:c.1A>T",
        "errors": [
            {
                "code": "ERETR",
                "details": "`NM_000000.0` could not be retrieved; it may be an "
                "invalid reference identifier.",
            }
        ],
    },
    "message": "Errors encountered. Check the 'custom' field.",
}


class TestValidationDiagnosticsSurface:
    def test_syntax_error_code_and_details_are_surfaced(self):
        tool = _tool()
        with patch(
            "tooluniverse.mutalyzer_tool.requests.get",
            return_value=_resp(422, _SYNTAX_422),
        ):
            result = tool.run({"variant": "NM_003002.4:c.274G>X"})

        assert result["status"] == "error"
        # The specific diagnostic -- not an opaque "422 Client Error".
        assert "422 Client Error" not in result["error"]
        details = result.get("error_details")
        assert details, "validation diagnostics were dropped"
        assert details[0]["code"] == "ESYNTAXUEOF"
        assert "Unexpected end of input" in details[0]["details"]

    def test_unretrievable_reference_code_is_surfaced(self):
        tool = _tool()
        with patch(
            "tooluniverse.mutalyzer_tool.requests.get",
            return_value=_resp(422, _RETRIEVAL_422),
        ):
            result = tool.run({"variant": "NM_000000.0:c.1A>T"})

        assert result["status"] == "error"
        details = result.get("error_details")
        assert details and details[0]["code"] == "ERETR"
        assert "could not be retrieved" in details[0]["details"]


class TestValidDescriptionUnchanged:
    def test_success_still_returns_normalized_description(self):
        tool = _tool()
        ok = {
            "input_description": "NM_003002.4:c.274G>T",
            "corrected_description": "NM_003002.4:c.274G>T",
            "normalized_description": "NM_003002.4:c.274G>T",
            "gene_id": "SDHD",
            "protein": {
                "description": "NM_003002.4(NP_002993.1):p.(Asp92Tyr)",
                "reference": "MKSEE",
                "predicted": "MKSYE",
            },
            "rna": {"description": "NM_003002.4:r.(274g>u)"},
            "infos": [],
        }
        with patch(
            "tooluniverse.mutalyzer_tool.requests.get",
            return_value=_resp(200, ok),
        ):
            result = tool.run({"variant": "NM_003002.4:c.274G>T"})

        assert result["status"] == "success"
        assert result["data"]["normalized_description"] == "NM_003002.4:c.274G>T"
        assert result["data"]["gene_id"] == "SDHD"
        assert "error_details" not in result
