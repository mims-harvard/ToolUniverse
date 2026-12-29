"""A service's own field named ``error`` must not delete the success marker.

``with_success_status`` reads three top-level keys to recognise a tool's own
failure envelope: ``status``, ``success is False`` and a truthy ``error``. That
is right where the tool built the dict. Three call sites hand it a record
exactly as the service sent it, so there the top level belongs to the service:

* ``gwas_tool``'s ``_get_one`` (the three ``*_by_id`` tools) -- the Catalog's
  record, verbatim.
* ``uniprot_tool`` -- the UniProtKB entry, and a JSONPath selection from it.
* ``package_tool`` -- PyPI's metadata, or the local distribution's.

A field one of those services adds later, named ``error`` or ``success``, would
have left the answer with no ``status`` at all -- for the records carrying that
field and not for the rest, so a caller reading ``status == "success"`` would
see the key come and go with the data. These sites pass
``from_upstream=True``: only ``status`` decides there, which costs nothing
because all three report every failure of their own with ``status``.

**No field of these three services is named ``error`` today.** The GWAS
association object, read live on 2026-12-28, carries ``beta``, ``ci_lower``,
``ci_upper``, ``or_value``, ``or_per_copy_num``, ``p_value``,
``pvalue_mantissa``, ``range`` and ``risk_frequency``, and nothing whose name
contains "error"; the UniProtKB entry and PyPI's metadata carry no such field
either. The payloads below are each service's real field set with one invented
field added, so they test the shape of the rule, not a defect anybody has seen.

What was measured, and is the reason for the change, is the other half: each of
the three reports every failure of its own with ``status`` before this helper
sees it -- a UniProt accession that does not exist, a PyPI package that does not
exist and a GWAS id that does not exist each come back as
``status: "error"``. So not reading ``error`` at these three sites costs
nothing, while reading it leaves the marker hostage to a name a service may
use later.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import tooluniverse
from tooluniverse.answer_status import with_success_status
from tooluniverse.gwas_tool import GWASAssociationByID
from tooluniverse.package_tool import PackageTool
from tooluniverse.uniprot_tool import UniProtRESTTool


def _config(filename, name):
    configs = json.loads(
        (Path(tooluniverse.__file__).resolve().parent / "data" / filename).read_text()
    )
    if isinstance(configs, dict):
        configs = configs.get("tools", [])
    for config in configs:
        if config["name"] == name:
            return config
    raise AssertionError(f"{name} is not in {filename}")


# A GWAS association as the Catalog really answers it (field names read live
# on 2026-12-28), plus one invented field named "error" -- the name this rule
# is about. The Catalog has no such field today.
GWAS_RECORD = {
    "association_id": 23730,
    "risk_frequency": "0.21",
    "p_value": 3.0e-9,
    "or_per_copy_num": 1.17,
    "range": "[1.11-1.23]",
    "ci_lower": 1.11,
    "ci_upper": 1.23,
    "error": 0.034,
}

# A UniProtKB entry, with two invented fields of the names the rule is about.
UNIPROT_ENTRY = {
    "primaryAccession": "P04637",
    "uniProtkbId": "P53_HUMAN",
    "sequence": {"value": "MEEPQSDPSV", "length": 10},
    "error": "",
    "success": False,
}

# PyPI metadata, likewise with two invented fields.
PYPI_INFO = {
    "name": "tooluniverse",
    "version": "1.6.4",
    "summary": "A universe of tools",
    "success": False,
    "error": "0 of 12 checks failed",
}


def test_an_association_record_with_its_own_error_field_still_says_success():
    tool = GWASAssociationByID(_config("gwas_tools.json", "gwas_get_association_by_id"))
    with patch.object(tool, "_make_request", return_value=dict(GWAS_RECORD)):
        answer = tool.run({"association_id": "16603867"})

    assert answer["status"] == "success", (
        "a record field named error deleted the success marker: a caller "
        "checking status == 'success' would read this record as a failure, "
        "and the next record without that field as a success"
    )
    # The data itself is untouched -- the field is still the number it was.
    assert answer["error"] == 0.034
    assert answer["or_per_copy_num"] == 1.17


def test_a_failure_of_the_tools_own_is_still_a_failure():
    tool = GWASAssociationByID(_config("gwas_tools.json", "gwas_get_association_by_id"))
    failure = {"status": "error", "error": "Request failed: timed out"}
    with patch.object(tool, "_make_request", return_value=dict(failure)):
        answer = tool.run({"association_id": "16603867"})
    assert answer["status"] == "error"
    assert "timed out" in answer["error"]


def test_a_uniprot_entry_with_error_and_success_fields_still_says_success():
    tool = UniProtRESTTool(
        _config("uniprot_tools.json", "UniProt_get_entry_by_accession")
    )
    response = MagicMock(status_code=200)
    response.json.return_value = dict(UNIPROT_ENTRY)
    with patch("tooluniverse.uniprot_tool.requests.get", return_value=response):
        answer = tool.run(
            {"accession": "P04637", "include_publications": False, "compact": False}
        )

    assert answer["status"] == "success", (
        "an entry field named error or success decided the status of a call that worked"
    )
    assert answer["primaryAccession"] == "P04637"
    assert answer["success"] is False


def test_package_info_keeps_the_marker_when_pypi_data_says_error():
    tool = PackageTool(
        _config("packages/physics_astronomy_tools.json", "get_astropy_info")
    )
    with patch.object(tool, "_get_pypi_info", return_value=dict(PYPI_INFO)):
        answer = tool.run({"source": "pypi", "include_examples": False})

    assert answer["status"] == "success"
    assert answer["version"] == "1.6.4"
    assert answer["error"] == "0 of 12 checks failed"


def test_package_info_still_reports_its_own_failure():
    tool = PackageTool(
        _config("packages/physics_astronomy_tools.json", "get_astropy_info")
    )
    with patch.object(tool, "_get_pypi_info", side_effect=RuntimeError("no network")):
        with patch.object(
            tool,
            "_get_local_info",
            return_value={"status": "error", "error": "No local information"},
        ):
            answer = tool.run({"source": "auto", "include_examples": False})
    assert answer["status"] == "error"


@pytest.mark.parametrize(
    "payload", [GWAS_RECORD, UNIPROT_ENTRY, PYPI_INFO], ids=["gwas", "uniprot", "pypi"]
)
def test_the_default_still_reads_those_words_as_the_tools_own_verdict(payload):
    """The guard is unchanged where the tool built the dict itself.

    Only a call site that says ``from_upstream=True`` stops reading them, so
    the default behaviour this module was written for is not weakened.
    """
    assert "status" not in with_success_status(dict(payload))
    assert with_success_status(dict(payload), from_upstream=True)["status"] == (
        "success"
    )


def test_a_status_the_service_itself_sets_is_never_replaced():
    for payload in ({"status": "Recruiting"}, {"status": ""}, {"status": "loading"}):
        kept = with_success_status(dict(payload), from_upstream=True)
        assert kept == payload
