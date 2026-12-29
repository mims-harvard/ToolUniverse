"""openFDA tools must not promise a field the endpoint never returns.

Issue #1539 was one instance: OpenFDA_search_device_recalls offered a recall
classification that /device/recall.json does not carry. A sweep of the live
endpoints found two more, both in return_schema rather than in prose, which is
worse because an agent reads a schema as a contract.

Measured against the live API with _exists_ queries, which report real totals
even for sparse fields, so NOT_FOUND means the field is absent rather than rare:

  /drug/event.json  seriousnessoutcomes        -> NOT_FOUND
                    seriousnessdeath           -> 8,209,877
                    seriousnesshospitalization -> 10,040,186
  /drug/ndc.json    marketing_status           -> NOT_FOUND
                    marketing_category         -> 139,090
                    product_type               -> 139,090

These are config assertions on purpose: they need no network, so they keep
holding in CI, where the live sweep that found them cannot run.
"""

import json
from pathlib import Path

import pytest

import tooluniverse

CONFIG = Path(tooluniverse.__file__).parent / "data" / "openfda_tools.json"


def _tool(name):
    for entry in json.loads(CONFIG.read_text()):
        if entry.get("name") == name:
            return entry
    raise AssertionError(f"{name} is not in {CONFIG.name}")


def _schema_text(name):
    return json.dumps(_tool(name).get("return_schema", {}))


@pytest.mark.unit
def test_drug_events_does_not_promise_seriousnessoutcomes():
    """openFDA has no such field; it has five separate outcome flags."""
    schema = _schema_text("OpenFDA_search_drug_events")
    assert "seriousnessoutcomes" not in schema, (
        "/drug/event.json answers NOT_FOUND for _exists_:seriousnessoutcomes"
    )
    for real in (
        "seriousnessdeath",
        "seriousnessdisabling",
        "seriousnesshospitalization",
        "seriousnesslifethreatening",
        "seriousnessother",
    ):
        assert real in schema, f"{real} is returned by the endpoint and undeclared"


@pytest.mark.unit
def test_drug_ndc_does_not_promise_marketing_status():
    """The real field is marketing_category; product_type carries Rx or OTC."""
    schema = _schema_text("OpenFDA_search_drug_ndc")
    assert "marketing_status" not in schema, (
        "/drug/ndc.json answers NOT_FOUND for _exists_:marketing_status"
    )
    assert "marketing_category" in schema
    assert "product_type" in schema


@pytest.mark.unit
def test_device_recalls_sends_the_class_question_to_the_enforcement_tool():
    """The recall endpoint carries no classification, so it must say where it is."""
    description = _tool("OpenFDA_search_device_recalls")["description"]
    assert "does not return recall classification" in description
    assert "OpenFDA_search_device_enforcement" in description
    # openfda.device_class is the device's regulatory class and is the field an
    # agent would otherwise mistake for the recall class.
    assert "not the recall class" in description


@pytest.mark.unit
def test_the_recall_class_gap_is_dated_rather_than_incidental():
    """Measured 0/10 for recalls initiated before 2012, 10/10 after.

    15,797 of the 60,094 recalls were initiated before 2012, and the newest
    enforcement row trailed the newest recall by about a month, so a caller
    must not read a missing row as "this recall had no class".
    """
    description = _tool("OpenFDA_search_device_recalls")["description"]
    assert "2012" in description
    assert "absence is not evidence" in description


@pytest.mark.unit
def test_the_enforcement_tool_says_it_is_the_one_holding_the_class():
    """It is the tool the recalls description points at; its own summary must say so."""
    description = _tool("OpenFDA_search_device_enforcement")["description"]
    assert "enforcement reports" in description.lower()
    assert "classification" in description
    assert "recall_number" in description
    assert "product_res_number" in description
