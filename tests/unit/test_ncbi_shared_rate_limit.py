"""Every E-utilities caller waits in one line; NCBI counts requests per address."""

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import ncbi_eutils_tool
from tooluniverse.clinvar_tool import ClinVarRESTTool
from tooluniverse.ncbi_eutils_tool import NCBIEUtilsTool
from tooluniverse.provider_rate_limit import ProviderRateLimiter
from tooluniverse.sra_tool import SRATool

pytestmark = pytest.mark.unit


def _answer():
    response = MagicMock(status_code=200, headers={}, url="u", text="{}")
    response.json.return_value = {}
    return response


def test_different_tools_share_one_line_without_a_key():
    seen = []
    with (
        patch.object(
            ncbi_eutils_tool,
            "enforce_provider_rate_limit",
            lambda *args: seen.append(args),
        ),
        patch("tooluniverse.sra_tool.requests.get", return_value=_answer()),
    ):
        for tool in (
            ClinVarRESTTool({"name": "a", "type": "ClinVarRESTTool"}),
            NCBIEUtilsTool({"name": "b", "type": "NCBIEUtilsTool"}),
        ):
            with patch.object(tool.session, "get", return_value=_answer()):
                tool._make_request("/esearch.fcgi", {"db": "x", "retmode": "json"})
        SRATool({"name": "c", "type": "SRATool"})._get_with_retry("u", {})
    assert seen == [("ncbi", "", 3.0)] * 3


def test_a_key_has_its_own_faster_line():
    with patch.object(ncbi_eutils_tool, "enforce_provider_rate_limit") as limit:
        ncbi_eutils_tool.wait_for_ncbi("mine")
    limit.assert_called_once_with("ncbi", "mine", 10.0)


def test_a_module_that_calls_the_eutilities_uses_the_shared_line():
    # These name the host without sending it a request of their own.
    no_request = {"vsd_tool.py"}
    package = Path(ncbi_eutils_tool.__file__).parent
    missing = [
        path.name
        for path in package.glob("*.py")
        if "eutils.ncbi.nlm.nih.gov/entrez/eutils" in (text := path.read_text())
        and path.name not in no_request
        and not re.search(
            r"wait_for_ncbi|enforce_provider_rate_limit|NCBIEUtilsTool", text
        )
    ]
    assert missing == []


def test_three_requests_go_at_once_and_the_fourth_waits_for_the_window():
    now = [100.0]
    limiter = ProviderRateLimiter(
        clock=lambda: now[0], sleep=lambda delay: now.__setitem__(0, now[0] + delay)
    )
    sent = []
    for _ in range(7):
        limiter.wait("ncbi", "", 3.0)
        sent.append(round(now[0] - 100.0, 3))
    assert sent == [0, 0, 0, 1.2, 1.2, 1.2, 2.4]
