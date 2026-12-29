"""A multi-drug CIViC record came back as a bare list of drug names, because
civic_search_evidence_items and civic_search_assertions never asked for
`therapyInteractionType`. Two TIER_I_LEVEL_A assertions are indistinguishable
in that answer and mean opposite things -- confirmed live against CIViC's own
GraphQL:

    assertion 180: [Abiraterone, Enzalutamide]  therapyInteractionType SUBSTITUTES
    assertion 351: [Dabrafenib, Trametinib]     therapyInteractionType COMBINATION

SUBSTITUTES means either drug; COMBINATION means both together. Of 60
assertions sampled live, 3 are multi-therapy; of 600 accepted predictive
evidence items, 159 are, splitting 105 COMBINATION / 52 SUBSTITUTES / 2
SEQUENTIAL. civic_get_evidence_item and civic_get_assertion already requested
the field, so the omission was inconsistent inside one family.

Also covered here: the enum validator accepted a lower-case value
case-insensitively and then sent it as written, so evidence_type="predictive"
passed the wrapper's own check and CIViC refused it with the opaque GraphQL
enum error the validator exists to prevent.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "civic_tools.json"
)


def _config_for(tool_name):
    for tool in json.loads(_CONFIG.read_text()):
        if tool["name"] == tool_name:
            return tool
    raise AssertionError(f"{tool_name} is not in civic_tools.json")


def _query_for(tool_name):
    fields = _config_for(tool_name).get("fields") or {}
    return fields.get("query") or fields.get("query_schema") or ""


def test_evidence_item_search_asks_how_the_therapies_relate():
    query = _query_for("civic_search_evidence_items")
    assert "therapyInteractionType" in query
    # Somatic vs germline, which decides whether cascade family testing follows.
    assert "variantOrigin" in query


def test_assertion_search_asks_how_the_therapies_relate():
    assert "therapyInteractionType" in _query_for("civic_search_assertions")


def test_molecular_profile_asks_for_the_curation_status_breakdown():
    query = _query_for("civic_get_molecular_profile")
    assert "evidenceCountsByStatus" in query


def test_a_lowercase_enum_value_is_sent_as_the_enum_civic_accepts():
    """The validator compared `str(value).upper()` against the allowed set but
    never wrote the normalised value back, so the request still carried
    "predictive" and CIViC answered 'Expected "predictive" to be one of:
    DIAGNOSTIC, PROGNOSTIC, PREDICTIVE, ...'."""
    from unittest.mock import patch

    from tooluniverse.civic_tool import CIViCTool

    sent = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": {
                    "evidenceItems": {
                        "totalCount": 0,
                        "nodes": [],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    }
                }
            }

    def fake_post(_url, json=None, **_kwargs):
        sent["body"] = json
        return FakeResponse()

    tool = CIViCTool(_config_for("civic_search_evidence_items"))
    with patch("tooluniverse.civic_tool.requests.post", side_effect=fake_post):
        tool.run(
            {
                "molecular_profile": "BRAF V600E",
                "evidence_type": "predictive",
                "limit": 1,
            }
        )

    variables = (sent["body"] or {}).get("variables") or {}
    assert variables.get("evidenceType") == "PREDICTIVE", variables
