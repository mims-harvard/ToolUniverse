"""What the client is handed when NVIDIA has retired a hosted NIM function.

NVIDIA retires an endpoint by answering 410 with the end-of-life date in the
body, while a path that never existed answers a plain "404 page not found".
Probed on 2026-12-23 with no credentials in the environment: 13 of the 17 NIM
tools answered 401, these four answered 410, and none answered 404.
"""

import json
from pathlib import Path

import pytest
from requests import Response

from tooluniverse.nvidia_nim_tool import NvidiaNIMTool


pytestmark = pytest.mark.unit


CONFIGS = {
    item["name"]: item
    for item in json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src/tooluniverse/data/nvidia_nim_tools.json"
        ).read_text()
    )
}

# Endpoint, with the end-of-life date NVIDIA reports for it.
RETIRED = {
    "NvidiaNIM_alphafold2": "2026-09-24",
    "NvidiaNIM_alphafold2_multimer": "2026-09-24",
    "NvidiaNIM_esm2_650m": "2026-08-25",
    "NvidiaNIM_vista3d": "2026-08-25",
}


def gone_response(body, content_type="application/json"):
    result = Response()
    result.status_code = 410
    result.headers["Content-Type"] = content_type
    result._content = body.encode("utf-8")
    return result


@pytest.mark.parametrize("name,eol", sorted(RETIRED.items()))
def test_a_retired_endpoint_explains_itself_instead_of_reporting_a_bare_410(name, eol):
    """The end-of-life date and the futility of a retry have to reach the caller.

    Without this branch the answer was "API returned status 410", which reads
    like an outage and invites a retry that can never succeed.
    """
    response = gone_response(
        json.dumps(
            {
                "type": "about:blank",
                "title": "Gone",
                "status": 410,
                "detail": (
                    f"This endpoint has reached its end of life on {eol}T08:00:00Z "
                    "and is no longer available."
                ),
            }
        )
    )
    result = NvidiaNIMTool(CONFIGS[name])._parse_response(response)
    assert result["status"] == "error"
    assert result["status_code"] == 410
    assert result["error"] == "Endpoint retired by NVIDIA"
    assert eol in result["detail"]
    assert "no API key restores it" in result["detail"]


def test_a_410_without_a_json_body_still_names_the_retirement():
    """Some gateways answer 410 with no body at all; the verdict must survive."""
    result = NvidiaNIMTool(CONFIGS["NvidiaNIM_vista3d"])._parse_response(
        gone_response("", content_type="text/plain")
    )
    assert result["error"] == "Endpoint retired by NVIDIA"
    assert "no response body" in result["detail"]
