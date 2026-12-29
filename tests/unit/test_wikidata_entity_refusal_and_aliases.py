"""Two defects in Wikidata_get_entity, both offline.

MediaWiki answers HTTP 200 with ``{"error": {"code": "no-such-entity", ...}}``
for a Q-number it does not know, so reading only the HTTP status hands the
caller a refusal wrapped in ``status: success``; and the request asked for
``props=labels|descriptions|sitelinks`` while the parameter's own description
said the default included aliases.
"""

import json
import unittest
from importlib.resources import files
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

from tooluniverse.base_rest_tool import BaseRESTTool  # noqa: E402

_CONFIGS = {
    c["name"]: c
    for c in json.loads(
        (files("tooluniverse.data") / "wikidata_entity_tools.json").read_text(
            encoding="utf-8"
        )
    )
}

_NO_SUCH_ENTITY = {
    "error": {
        "code": "no-such-entity",
        "info": 'Could not find an entity with the ID "Q999999999999".',
        "id": "Q999999999999",
    },
    "servedby": "mw-api-ext.codfw.main-123",
}


def _response(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {"Content-Type": "application/json"}
    resp.text = json.dumps(payload)
    resp.json.return_value = payload
    resp.url = "https://www.wikidata.org/w/api.php"
    return resp


class UnknownQNumberIsNotASuccessTest(unittest.TestCase):
    def test_no_such_entity_is_reported_as_an_error(self):
        tool = BaseRESTTool(_CONFIGS["Wikidata_get_entity"])
        with patch(
            "tooluniverse.base_rest_tool.requests.get",
            return_value=_response(_NO_SUCH_ENTITY),
        ):
            out = tool.run({"ids": "Q999999999999", "languages": "en"})
        self.assertEqual(out["status"], "error")
        self.assertIn("Could not find an entity", out["error"])

    def test_a_real_entity_is_still_a_success(self):
        payload = {
            "entities": {
                "Q937": {
                    "id": "Q937",
                    "type": "item",
                    "labels": {"en": {"language": "en", "value": "Albert Einstein"}},
                    "aliases": {"en": [{"language": "en", "value": "Einstein"}]},
                }
            },
            "success": 1,
        }
        tool = BaseRESTTool(_CONFIGS["Wikidata_get_entity"])
        with patch(
            "tooluniverse.base_rest_tool.requests.get", return_value=_response(payload)
        ):
            out = tool.run({"ids": "Q937", "languages": "en"})
        self.assertEqual(out["status"], "success")
        self.assertIn("Q937", out["data"]["entities"])


class DefaultPropsAskForTheAliasesItPromisesTest(unittest.TestCase):
    def test_aliases_are_in_the_default_props(self):
        props = _CONFIGS["Wikidata_get_entity"]["fields"]["params"]["props"]
        self.assertIn("aliases", props.split("|"))

    def test_the_description_no_longer_promises_claims_by_default(self):
        config = _CONFIGS["Wikidata_get_entity"]
        self.assertNotIn(
            "Returns labels, descriptions, aliases, sitelinks, and claims",
            config["description"],
        )
        self.assertIn("claims", config["description"])


if __name__ == "__main__":
    unittest.main()
