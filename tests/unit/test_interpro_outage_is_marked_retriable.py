"""An InterPro outage is told apart from a request the service rejected.

The InterPro REST API sheds load with 408 and 503 as well as 404 -- the note
already in ``interpro_api`` records that, and both halves were measured again
on 2026-12-29: ``InterPro_get_structures_for_domain(PF00870)`` and
``Pfam_get_family_proteomes(PF00001)`` each answered "HTTP error: 408" after
about thirty seconds and both succeeded minutes later.

Only one of the six tool families reading that API marked a non-404 failure
retriable, and its test was ``code >= 500``, which misses the 408. Everywhere
else an outage came back as a bare "InterPro API HTTP error: 408" with no
marker, so a caller could not tell it from a 400.

HTTP is mocked.
"""

from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.interpro_domain_arch_tool import InterProDomainArchTool
from tooluniverse.interpro_entry_tool import InterProEntryTool
from tooluniverse.interpro_ext_tool import InterProExtTool
from tooluniverse.interpro_member_db_tool import InterProMemberDBTool
from tooluniverse.pfam_tool import PfamTool

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("code", [408, 425, 429, 500, 502, 503])
def test_statuses_the_api_sheds_load_with_are_transient(code):
    from tooluniverse.interpro_api import is_transient_status, upstream_error

    assert is_transient_status(code) is True
    assert upstream_error(code)["retriable"] is True
    assert "often succeeds a minute later" in upstream_error(code)["error"]


@pytest.mark.parametrize("code", [400, 401, 403, 422, "unknown", None])
def test_a_rejected_request_is_not_transient(code):
    from tooluniverse.interpro_api import is_transient_status, upstream_error

    assert is_transient_status(code) is False
    assert upstream_error(code)["retriable"] is False


def _http_error(code: int) -> requests.exceptions.HTTPError:
    response = MagicMock()
    response.status_code = code
    response.url = "https://www.ebi.ac.uk/interpro/api/entry/pfam/PF00001"
    response.json.return_value = {}
    error = requests.exceptions.HTTPError("408 Request Timeout")
    error.response = response
    return error


def _raising(code: int):
    response = MagicMock()
    response.status_code = code
    response.url = "https://www.ebi.ac.uk/interpro/api/entry/pfam/PF00001"
    response.content = b""
    response.raise_for_status.side_effect = _http_error(code)
    return response


CASES = [
    (
        "tooluniverse.interpro_entry_tool.requests.get",
        InterProEntryTool,
        {"fields": {"endpoint": "entries_for_protein"}},
        {"accession": "P04637"},
    ),
    (
        "tooluniverse.interpro_ext_tool.requests.get",
        InterProExtTool,
        {"fields": {"endpoint": "proteins_by_domain"}},
        {"domain_id": "PF00870"},
    ),
    (
        "tooluniverse.interpro_domain_arch_tool.requests.get",
        InterProDomainArchTool,
        {"fields": {"endpoint": "structures_for_domain"}},
        {"pfam_accession": "PF00870"},
    ),
    (
        "tooluniverse.pfam_tool.requests.get",
        PfamTool,
        {"fields": {"endpoint": "get_family_proteomes"}},
        {"pfam_accession": "PF00001"},
    ),
    (
        "tooluniverse.interpro_member_db_tool.requests.get",
        InterProMemberDBTool,
        {"fields": {"endpoint": "get_member_entry"}},
        {"member_database": "pfam", "accession": "PF00001"},
    ),
]


@pytest.mark.parametrize("target,cls,config,arguments", CASES)
def test_every_interpro_family_marks_a_408_retriable(
    target: str, cls: Any, config: Dict[str, Any], arguments: Dict[str, Any]
):
    with patch(target, return_value=_raising(408)):
        result = cls({"name": "t", **config}).run(arguments)

    assert result["status"] == "error", result
    assert result.get("retriable") is True, result
    assert "408" in result["error"]
