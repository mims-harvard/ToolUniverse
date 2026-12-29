"""A validation refusal must not be classified from the schema it echoes back.

``ToolValidationError`` puts the tool's whole declared parameter schema into
``error_details.details.schema``. ``problem_report.classify`` flattened the
entire payload and matched its tables against that, so a ``"maximum": 500`` in
a page-size parameter was read as "the service returned a server-side error"
and a parameter described as "No API key required" as a missing credential.

On origin/main, every test here fails: ``test_missing_argument_is_the_callers``
says ``upstream``, ``test_a_tool_that_needs_no_key_is_not_blamed_on_a_key``
says ``configuration`` with ``worth_reporting`` False, and the corpus test
counts 143 misplaced tools instead of 0.
"""

import json

import pytest

from tooluniverse.problem_report import (
    VERDICT_CALLER,
    VERDICT_UNKNOWN,
    VERDICT_UPSTREAM,
    classify,
)


def _validation_failure(required_name, schema):
    """The payload ToolUniverse itself builds for a missing required argument."""
    message = (
        f"Parameter validation failed for 'root': '{required_name}' "
        "is a required property."
    )
    return {
        "status": "error",
        "error": message,
        "error_details": {
            "type": "ToolValidationError",
            "message": message,
            "retriable": False,
            "next_steps": [
                "Check parameter types and values",
                "Review tool documentation",
                "Verify required parameters are provided",
            ],
            "details": {
                "validation_error": f"'{required_name}' is a required property",
                "path": [],
                "schema": schema,
                "parameter": "root",
                "expected": f"['{required_name}']",
            },
        },
    }


def test_missing_argument_is_the_callers_even_when_a_limit_says_500():
    failure = _validation_failure(
        "gene_list",
        {
            "type": "object",
            "properties": {
                "gene_list": {"type": "array", "items": {"type": "string"}},
                "feature_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "default": 100,
                    "description": "Maximum features to return.",
                },
            },
            "required": ["gene_list"],
        },
    )
    verdict = classify(failure, tool_name="enrichr_gene_enrichment_analysis")
    assert verdict["verdict"] == VERDICT_CALLER, verdict
    assert verdict["worth_reporting"] is True


def test_a_tool_that_needs_no_key_is_not_blamed_on_a_missing_key():
    failure = _validation_failure(
        "medicinalproduct",
        {
            "type": "object",
            "properties": {
                "medicinalproduct": {"type": "string", "description": "Drug name."},
                "note": {
                    "type": "string",
                    "description": "openFDA is public. No API key required.",
                },
            },
            "required": ["medicinalproduct"],
        },
    )
    verdict = classify(failure, tool_name="FAERS_count_reactions_by_drug_event")
    assert verdict["verdict"] == VERDICT_CALLER, verdict
    assert verdict["worth_reporting"] is True


def test_a_required_parameter_called_token_is_not_a_credential():
    """Reactome's analysis-session id is called ``token``; it is not a key."""
    failure = _validation_failure(
        "token",
        {
            "type": "object",
            "properties": {"token": {"type": "string"}},
            "required": ["token"],
        },
    )
    verdict = classify(failure, tool_name="ReactomeAnalysis_token_result")
    assert verdict["verdict"] == VERDICT_CALLER, verdict


def test_an_undeclared_argument_is_placed_and_reportable():
    """base_tool's other refusal: a name the tool does not declare."""
    message = (
        "Unrecognized parameter(s): 'drug_name'. This tool accepts: "
        "limit, max_phase, molecule_chembl_id, offset, query."
    )
    verdict = classify(
        {"status": "error", "error": message}, tool_name="ChEMBL_search_drugs"
    )
    assert verdict["verdict"] == VERDICT_CALLER, verdict
    assert verdict["worth_reporting"] is True


def test_a_successful_answer_is_not_read_as_an_outage():
    """A wrong-but-successful answer carries no cause; its data is not evidence."""
    answer = {
        "status": "success",
        "tools": [
            {
                "name": "WormBase_get_gene",
                "description": (
                    "NOTE: rest.wormbase.org currently serves a Cloudflare bot "
                    "challenge to automated clients."
                ),
            }
        ],
    }
    verdict = classify(answer, tool_name="grep_tools")
    assert verdict["verdict"] == VERDICT_UNKNOWN, verdict
    assert verdict["worth_reporting"] is False


def test_a_real_outage_is_still_an_outage():
    verdict = classify(
        {
            "status": "error",
            "error": (
                "HTTPSConnectionPool(host='rest.uniprot.org', port=443): "
                "Read timed out. (read timeout=30)"
            ),
        },
        tool_name="UniProt_get_entry_by_accession",
    )
    assert verdict["verdict"] == VERDICT_UPSTREAM, verdict
    assert verdict["worth_reporting"] is True


def test_no_shipped_tool_misplaces_its_own_missing_argument():
    """Over the whole catalogue, not one of these may land anywhere but caller."""
    tooluniverse = pytest.importorskip("tooluniverse")
    universe = tooluniverse.ToolUniverse()
    universe.load_tools()

    misplaced = []
    checked = 0
    for config in universe.all_tools:
        if not isinstance(config, dict) or not config.get("parameter"):
            continue
        schema = json.loads(json.dumps(config["parameter"], default=str))
        required = schema.get("required") or [
            name
            for name, prop in (schema.get("properties") or {}).items()
            if isinstance(prop, dict) and prop.get("required")
        ]
        if not required:
            continue
        checked += 1
        verdict = classify(
            _validation_failure(required[0], schema), tool_name=config["name"]
        )
        if verdict["verdict"] != VERDICT_CALLER:
            misplaced.append((config["name"], verdict["verdict"], verdict["why"]))

    assert checked > 1000, f"only {checked} tools declare a required parameter"
    assert not misplaced, (
        f"{len(misplaced)} of {checked} tools report a forgotten argument as "
        f"something else, e.g. {misplaced[:5]}"
    )
