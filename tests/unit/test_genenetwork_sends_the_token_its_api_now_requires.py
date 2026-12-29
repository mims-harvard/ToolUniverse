"""GeneNetwork closed its API behind a bearer token, and nothing followed it.

The weekly tool health check (run 52238880971, 2026-12-28) reported all six
GeneNetwork tools as "API error (HTTP 401)". Probed from this machine, every
path under https://genenetwork.org/api -- /v_pre1/species, /v_pre1/, /v2/ --
answers:

    {"errors": [{"detail": "This endpoint needs a GeneNetwork token and none
     was sent.", "meta": {"how": "Send your token as 'Authorization: Bearer
     <token>'. Tokens are issued by the GeneNetwork auth server at
     https://auth.genenetwork.org/"}}]}

So the service did not break: it started requiring a credential, and no part
of the repository knew about it -- not the configs, not the key catalogue, not
the error the caller saw.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parent.parent.parent
DATA = ROOT / "src" / "tooluniverse" / "data"


def _tools(filename):
    return json.loads((DATA / filename).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "filename", ["genenetwork_tools.json", "genenetwork_ext_tools.json"]
)
def test_genenetwork_declares_the_token_its_api_now_requires(filename):
    for tool in _tools(filename):
        assert tool["required_api_keys"] == ["GENENETWORK_TOKEN"]
        auth = tool["fields"]["auth_header"]
        assert auth["env_var"] == "GENENETWORK_TOKEN"
        assert auth["header"] == "Authorization"
        # GeneNetwork's own 401 says "Send your token as 'Authorization:
        # Bearer <token>'", which a bare value does not satisfy.
        assert auth["value_prefix"] == "Bearer "
        assert "auth.genenetwork.org" in tool["api_key_info"]["GENENETWORK_TOKEN"][
            "register_url"
        ]


def test_the_token_is_sent_with_its_scheme(monkeypatch):
    """value_prefix is what puts "Bearer " in front of the credential."""
    from tooluniverse.base_rest_tool import BaseRESTTool

    config = next(
        t for t in _tools("genenetwork_tools.json") if t["name"] == "GeneNetwork_list_species"
    )
    monkeypatch.setenv("GENENETWORK_TOKEN", "a-token")
    tool = BaseRESTTool(config)
    captured = {}

    def fake_request(session, method, url, **kwargs):
        captured["headers"] = kwargs.get("headers") or {}
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = []
        response.text = "[]"
        response.headers = {"content-type": "application/json"}
        response.raise_for_status.return_value = None
        return response

    with patch("tooluniverse.base_rest_tool.request_with_retry", side_effect=fake_request):
        tool.run({})
    assert captured["headers"].get("Authorization") == "Bearer a-token"


