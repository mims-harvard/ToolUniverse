"""Regression guard: ReactomeAnalysisTool dropped Reactome's top-level
``warnings`` array from every analysis endpoint, reporting ``status: success``
with no hint that the service had flagged the submission.

Reactome's AnalysisResult carries a ``warnings`` list that is a caller-facing
validity signal: it records how the input's leading row was treated (e.g.
"Missing header. Using a default one.", which for expression input tells the
user whether their first data row was consumed as column names) and when
identifiers are discarded for exceeding a service limit. A run can return
``success`` with warnings present, so silently dropping the list hides a
partial or mis-parsed analysis behind a clean result.

The formatter now surfaces ``warnings`` (empty list when Reactome reports
none), and the five formatter-backed tools declare it in their return_schema.
Measured live against reactome.org/AnalysisService (TP53/BRCA1/CDH1/EGFR/KRAS
returns ``warnings: ['Missing header. Using a default one.']``), which the
wrapper previously omitted entirely.
"""

import json
from importlib import resources
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.reactome_analysis_tool import ReactomeAnalysisTool

pytestmark = pytest.mark.unit

# Copied from a live enrichment run: Reactome attaches this warning whenever the
# posted identifier block has no header row, i.e. on every call this family
# makes. It is the signal that tells a caller how their first row was parsed.
LIVE_WARNINGS = ["Missing header. Using a default one."]


def _tool(name="ReactomeAnalysis_pathway_enrichment", endpoint="pathway_enrichment"):
    return ReactomeAnalysisTool({"name": name, "fields": {"endpoint": endpoint}})


def _payload(warnings=LIVE_WARNINGS):
    payload = {
        "summary": {"token": "TOKEN123", "type": "OVERREPRESENTATION"},
        "pathwaysFound": 1,
        "identifiersNotFound": 0,
        "pathways": [
            {
                "stId": "R-HSA-3700989",
                "name": "Transcriptional Regulation by TP53",
                "species": {"name": "Homo sapiens"},
                "llp": True,
                "inDisease": False,
                "entities": {
                    "total": 487,
                    "found": 9,
                    "ratio": 0.03,
                    "pValue": 1e-9,
                    "fdr": 1e-7,
                },
                "reactions": {"total": 17, "found": 15},
            }
        ],
    }
    if warnings is not None:
        payload["warnings"] = warnings
    return payload


def _run(payload, tool=None, identifiers="TP53,BRCA1,BRCA2,ATM,CHEK2"):
    tool = tool or _tool()
    resp = MagicMock()
    resp.json.return_value = payload
    with patch(
        "tooluniverse.reactome_analysis_tool.requests.post", return_value=resp
    ) as post:
        result = tool.run({"identifiers": identifiers})
    assert post.called, "unit test must not reach the network"
    return result


def test_warnings_are_surfaced_in_data():
    data = _run(_payload())["data"]
    # present-in-parent: the raw payload carried warnings; the wrapper must too.
    assert "warnings" in data, "wrapper dropped Reactome's warnings array"
    assert data["warnings"] == LIVE_WARNINGS


def test_warnings_default_to_empty_list_when_reactome_reports_none():
    data = _run(_payload(warnings=None))["data"]
    assert data["warnings"] == []


def test_expression_analysis_also_surfaces_warnings():
    payload = _payload()
    payload["summary"]["type"] = "EXPRESSION"
    payload["expression"] = {"columnNames": ["col1"], "min": -1.8, "max": 3.1}
    tool = _tool("ReactomeAnalysis_expression_analysis", "expression_analysis")
    data = _run(payload, tool, identifiers="PTEN\t2.5")["data"]
    assert data["warnings"] == LIVE_WARNINGS


def test_every_formatter_backed_tool_declares_warnings():
    """The five pathway-returning tools share one formatter; a schema that omits
    ``warnings`` while the formatter emits it re-creates the silent drop."""
    emitted = _run(_payload())["data"]
    assert "warnings" in emitted

    config = json.loads(
        resources.files("tooluniverse.data")
        .joinpath("reactome_analysis_tools.json")
        .read_text()
    )
    formatter_backed = {
        "pathway_enrichment",
        "species_comparison",
        "token_result",
        "expression_analysis",
        "species_comparison_v2",
    }

    checked = 0
    for tool in config:
        if tool["fields"]["endpoint"] not in formatter_backed:
            continue
        checked += 1
        declared = tool["return_schema"]["oneOf"][0]["properties"]
        assert "warnings" in declared, (
            f"{tool['name']} emits warnings but does not declare it"
        )
    assert checked == len(formatter_backed)
