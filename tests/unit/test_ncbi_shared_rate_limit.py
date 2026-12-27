"""Every E-utilities caller waits in one line; NCBI counts requests per address."""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse import ncbi_eutils_tool
from tooluniverse.clinvar_tool import ClinVarRESTTool, ClinVarSearchByRegion
from tooluniverse.ncbi_eutils_tool import NCBIEUtilsTool
from tooluniverse.ncbi_gene_tool import NCBIGeneRESTTool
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


DATA = Path(ncbi_eutils_tool.__file__).parent / "data"


def test_no_tool_calls_the_eutilities_through_the_generic_class():
    """BaseRESTTool has no line to wait in, and the module check above cannot see it."""
    generic = [
        config["name"]
        for path in DATA.glob("*.json")
        for config in _configs(path)
        if config.get("type") == "BaseRESTTool"
        and "eutils.ncbi" in json.dumps(config.get("fields", {}))
    ]
    assert generic == []


def _configs(path):
    content = json.loads(path.read_text())
    if not isinstance(content, list):
        return []
    return [item for item in content if isinstance(item, dict)]


@pytest.mark.parametrize(
    "config", _configs(DATA / "ncbi_gene_tools.json"), ids=lambda c: c["name"]
)
def test_the_gene_and_protein_tools_wait_in_the_shared_line(config):
    with (
        patch("tooluniverse.ncbi_gene_tool.wait_for_ncbi") as wait,
        patch(
            "tooluniverse.base_rest_tool.request_with_retry", return_value=_answer()
        ) as request,
    ):
        NCBIGeneRESTTool(config).run({"term": "TP53", "id": "7157"})
    assert wait.call_count == request.call_count == 1


def _region_search(answers):
    tool = ClinVarSearchByRegion({"name": "r", "type": "ClinVarSearchByRegion"})
    with (
        patch.object(tool.session, "get", side_effect=answers) as get,
        patch("tooluniverse.clinvar_tool.wait_for_ncbi") as wait,
        patch("tooluniverse.clinvar_tool.time.sleep"),
    ):
        result = tool.run({"chrom": "7", "start": 100, "end": 200})
    assert wait.call_count == get.call_count
    return result, get.call_count


def _refusal():
    response = requests.Response()
    response.status_code = 429
    response.headers["Retry-After"] = "2"
    response._content = b'{"error":"API rate limit exceeded","count":"11"}'
    return response


def test_a_refused_region_search_is_not_a_region_without_variants():
    result, calls = _region_search([_refusal() for _ in range(3)])
    assert calls == 3
    assert result["status"] == "error"
    assert "429" in result["error"]


def test_a_region_search_waits_its_turn_and_repeats_a_refused_request():
    found = _answer()
    found.json.return_value = {"esearchresult": {"count": "0", "idlist": []}}
    result, calls = _region_search([_refusal(), found])
    assert calls == 2
    assert result["status"] == "success"
    assert result["data"]["n_candidates"] == 0
