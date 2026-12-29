"""A service that refuses every request has not told us there is nothing.

With every request answered HTTP 500, three tools still reported success with an
empty answer: no acute toxicity for a compound, no package for a requirement, and
an InterProScan job "not finished yet" whose status was the server's own error
page. ``test_a_dead_service_is_never_an_empty_answer`` measures the whole
package; these are the three it still named, each from its own seam.
"""

import requests

import pytest

from tooluniverse.interproscan_tool import InterProScanTool
from tooluniverse.package_discovery_tool import DynamicPackageDiscovery
from tooluniverse.pubchem_tox_tool import PubChemToxTool

pytestmark = pytest.mark.unit

PAGE = "<html><head><title>Down</title></head><body>Down</body></html>"


class _Down:
    """What a refusing service sends: its error page under an error code."""

    status_code = 500
    text = PAGE

    def raise_for_status(self):
        raise requests.exceptions.HTTPError("500 Server Error", response=self)

    def json(self):
        raise ValueError("not json")


class _PageWithTwoHundred:
    """A maintenance page that arrives with HTTP 200."""

    status_code = 200
    text = PAGE

    def raise_for_status(self):
        return None

    def json(self):
        raise ValueError("not json")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("tooluniverse.interproscan_tool.time.sleep", lambda s: None)


@pytest.mark.parametrize("answer", [_Down, _PageWithTwoHundred])
def test_an_interproscan_job_whose_status_cannot_be_read_is_not_running(
    monkeypatch, answer
):
    monkeypatch.setattr(
        "tooluniverse.interproscan_tool.requests.get", lambda *a, **k: answer()
    )
    tool = InterProScanTool(
        {"name": "InterProScan_get_job_results", "fields": {"operation": "get_job_results"}}
    )
    result = tool.run({"job_id": "iprscan5-R20240101-123456-0001-12345678"})
    assert result["status"] == "error"
    assert "not finished" not in result["error"]
    # The page may be quoted as the reason, but never served as a job status.
    assert "data" not in result


@pytest.mark.parametrize(
    "status, finished",
    [("FAILURE", False), ("ERROR", False), ("NOT_FOUND", False), ("RUNNING", True)],
)
def test_a_job_that_will_never_finish_is_not_called_unfinished(
    monkeypatch, status, finished
):
    class _Status:
        status_code = 200
        text = status

        def raise_for_status(self):
            return None

    monkeypatch.setattr(
        "tooluniverse.interproscan_tool.requests.get", lambda *a, **k: _Status()
    )
    tool = InterProScanTool(
        {"name": "InterProScan_get_job_results", "fields": {"operation": "get_job_results"}}
    )
    result = tool.run({"job_id": "job-1"})
    if finished:
        assert result["status"] == "success"
        assert "not finished yet" in result["data"]["message"]
    else:
        assert result["status"] == "error"
        assert status in result["error"]


def test_no_acute_effects_from_a_refused_server_is_not_no_acute_effects(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.pubchem_tox_tool.requests.get", lambda *a, **k: _Down()
    )
    tool = PubChemToxTool(
        {"name": "PubChemTox_get_acute_effects", "fields": {"endpoint": "acute_effects"}}
    )
    result = tool.run({"cid": 5359596})
    assert result["status"] == "error"
    assert "not known from this answer" in result["error"]


def test_a_heading_pubchem_does_not_hold_is_still_an_answer(monkeypatch):
    class _NoData:
        status_code = 404

        def raise_for_status(self):
            raise requests.exceptions.HTTPError("404", response=self)

        def json(self):
            return {"Fault": {"Message": "No data found"}}

    monkeypatch.setattr(
        "tooluniverse.pubchem_tox_tool.requests.get", lambda *a, **k: _NoData()
    )
    tool = PubChemToxTool(
        {"name": "PubChemTox_get_acute_effects", "fields": {"endpoint": "acute_effects"}}
    )
    result = tool.run({"cid": 5359596})
    assert result["status"] == "success"
    assert result["data"]["total_acute_effects"] == 0


def test_one_unread_heading_is_disclosed(monkeypatch):
    seen = []

    def get(url, params=None, **kwargs):
        seen.append((params or {}).get("heading"))
        if (params or {}).get("heading") == "Exposure Routes":
            return _Down()

        class _Empty:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"Record": {"RecordTitle": "Aspirin", "Section": []}}

        return _Empty()

    monkeypatch.setattr("tooluniverse.pubchem_tox_tool.requests.get", get)
    tool = PubChemToxTool(
        {"name": "PubChemTox_get_acute_effects", "fields": {"endpoint": "acute_effects"}}
    )
    result = tool.run({"cid": 2244})
    assert result["status"] == "success"
    assert "INCOMPLETE" in result["metadata"]["warning"]
    assert "Exposure Routes" in result["metadata"]["headings_not_read"]


def test_a_package_search_that_never_ran_found_no_packages_of_nothing(monkeypatch):
    class _Search:
        def __init__(self, config):
            pass

        def run(self, arguments):
            return {"status": "error", "error": "search engine returned HTTP 500"}

    monkeypatch.setattr("tooluniverse.web_search_tool.WebSearchTool", _Search)
    tool = DynamicPackageDiscovery({"name": "dynamic_package_discovery"})
    result = tool.run({"requirements": "read a PDB file"})
    assert result["status"] == "error"
    assert "No package search was carried out" in result["error"]
    assert "HTTP 500" in result["error"]


def test_a_search_that_ran_and_found_nothing_still_says_so(monkeypatch):
    class _Search:
        def __init__(self, config):
            pass

        def run(self, arguments):
            return {"status": "success", "results": []}

    monkeypatch.setattr("tooluniverse.web_search_tool.WebSearchTool", _Search)
    tool = DynamicPackageDiscovery({"name": "dynamic_package_discovery"})
    result = tool.run({"requirements": "a package that does not exist"})
    assert result["status"] == "success"
    assert result["data"]["message"] == "No packages found"


def test_a_search_whose_providers_all_failed_is_not_a_search(monkeypatch):
    """WebSearchTool reports that as success with a warning, not as an error."""

    class _Search:
        def __init__(self, config):
            pass

        def run(self, arguments):
            return {
                "status": "success",
                "warning": "all search providers failed",
                "data": {
                    "status": "success",
                    "results": [],
                    "all_providers_failed": True,
                    "provider_errors": {"ddgs": "HTTP 500"},
                },
            }

    monkeypatch.setattr("tooluniverse.web_search_tool.WebSearchTool", _Search)
    tool = DynamicPackageDiscovery({"name": "dynamic_package_discovery"})
    result = tool.run({"requirements": "read a PDB file"})
    assert result["status"] == "error"
    assert "no search provider answered" in result["error"]


def test_the_hits_are_read_from_where_the_search_tool_puts_them(monkeypatch):
    """They are under data["results"]; the top level was read, and is empty."""

    class _Search:
        def __init__(self, config):
            pass

        def run(self, arguments):
            return {
                "status": "success",
                "data": {
                    "status": "success",
                    "results": [
                        {
                            "url": "https://pypi.org/project/biopython/",
                            "title": "biopython",
                            "snippet": "Tools for biological computation",
                        }
                    ],
                },
            }

    monkeypatch.setattr("tooluniverse.web_search_tool.WebSearchTool", _Search)
    tool = DynamicPackageDiscovery({"name": "dynamic_package_discovery"})
    found, failed = tool._search_pypi_via_web("read a PDB file")
    assert failed is None
    assert [p["name"] for p in found] == ["biopython"]


def test_code_that_was_never_run_is_not_a_plain_success():
    """A caller who reads `status` must see that the code did not run.

    The executor returns its own answer when a dependency needs installing,
    and it used to carry only ``success: False``. The engine adds a status
    where there is an ``error`` to go with it, and this answer had none, so
    nothing anywhere said the request failed.
    """
    from tooluniverse.python_executor_tool import PythonCodeExecutor

    tool = PythonCodeExecutor(
        {
            "name": "python_code_executor",
            "fields": {"allowed_imports": ["numpy"]},
        }
    )
    answer = tool.run(
        {
            "code": "result = 1",
            "dependencies": ["definitely-not-installed-xyz"],
            "require_confirmation": True,
        }
    )
    assert answer["status"] == "error", answer
    assert "was not run" in answer["error"]
    assert "definitely-not-installed-xyz" in answer["error"]
    assert "pip install" in answer["error"]
    # The payload the old answer carried is still there for anyone reading it.
    assert answer["data"]["requires_confirmation"] is True
    assert answer["data"]["missing_packages"] == ["definitely-not-installed-xyz"]


def test_code_that_did_run_is_still_a_success():
    """The guard above must not turn a working call into a failure."""
    from tooluniverse.python_executor_tool import PythonCodeExecutor

    tool = PythonCodeExecutor(
        {"name": "python_code_executor", "fields": {"allowed_imports": []}}
    )
    answer = tool.run({"code": "result = 6 * 7", "return_variable": "result"})
    assert answer.get("status") != "error", answer
