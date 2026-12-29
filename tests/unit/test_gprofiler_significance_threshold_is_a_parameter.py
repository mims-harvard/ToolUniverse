"""gProfiler_enrichment fixed everyone's statistical test and never said which.

``user_threshold`` (0.05), ``significance_threshold_method`` ('g_SCS') and
``no_iea`` (false) were hardcoded in the request and reported nowhere, and no
parameter let a caller change them. The choice is the answer, not a detail --
measured live against g:Profiler for TP53, BRCA1, EGFR, KRAS, PTEN:

    g_SCS, 0.05        -> 229 terms   (what every call got)
    fdr,   0.05        -> 1746 terms
    g_SCS, 0.000001    -> 7 terms
    g_SCS, 0.05, no_iea-> 199 terms

So a caller reading "229 enriched terms" could not tell whether that was the
conservative g:SCS correction or a permissive FDR, nor whether 30 of the terms
rest on electronic annotation alone. The three are parameters now, and the
values in force come back in metadata.
"""

import json
import os
from unittest.mock import MagicMock, patch

from tooluniverse.gprofiler_tool import GProfilerTool

_CONFIG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src",
    "tooluniverse",
    "data",
    "gprofiler_tools.json",
)


def _enrichment_config():
    with open(_CONFIG) as fh:
        for tool in json.load(fh):
            if tool["name"] == "gProfiler_enrichment":
                return tool
    raise AssertionError("gProfiler_enrichment is not in gprofiler_tools.json")


def _tool():
    return GProfilerTool(
        {"name": "gProfiler_enrichment", "fields": {"endpoint": "enrichment"}}
    )


def _run(arguments):
    captured = {}

    def fake_post(url, json=None, timeout=None):
        captured["payload"] = json
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "result": [
                {
                    "source": "GO:BP",
                    "native": "GO:0006915",
                    "name": "apoptotic process",
                    "p_value": 1e-10,
                    "significant": True,
                }
            ],
            "meta": {"genes_metadata": {"query": {}, "failed": []}},
        }
        return response

    with patch("tooluniverse.gprofiler_tool.requests.post", side_effect=fake_post):
        return _tool().run(arguments), captured.get("payload", {})


def test_the_threshold_and_method_reach_the_service():
    result, payload = _run(
        {
            "gene_list": "TP53,BRCA1",
            "user_threshold": 1e-06,
            "significance_threshold_method": "fdr",
            "no_iea": True,
        }
    )

    assert result["status"] == "success"
    assert payload["user_threshold"] == 1e-06
    assert payload["significance_threshold_method"] == "fdr"
    assert payload["no_iea"] is True


def test_the_defaults_are_unchanged_and_reported():
    result, payload = _run({"gene_list": "TP53,BRCA1"})

    assert payload["user_threshold"] == 0.05
    assert payload["significance_threshold_method"] == "g_SCS"
    assert payload["no_iea"] is False
    metadata = result["metadata"]
    assert metadata["user_threshold"] == 0.05
    assert metadata["significance_threshold_method"] == "g_SCS"
    assert metadata["no_iea"] is False


def test_the_answer_says_only_significant_terms_are_in_it():
    result, _ = _run({"gene_list": "TP53,BRCA1"})

    note = result["metadata"]["significance_note"]
    assert "not the number of terms tested" in note
    assert "g_SCS" in note


def test_a_cut_off_outside_zero_to_one_is_refused():
    result, payload = _run({"gene_list": "TP53", "user_threshold": 5})

    assert result["status"] == "error"
    assert "corrected p-value cut-off" in result["error"]
    assert payload == {}


def test_a_correction_gprofiler_does_not_offer_is_refused():
    result, payload = _run(
        {"gene_list": "TP53", "significance_threshold_method": "holm"}
    )

    assert result["status"] == "error"
    assert "g_SCS" in result["error"]
    assert payload == {}


def test_the_schema_declares_the_three_knobs():
    props = _enrichment_config()["parameter"]["properties"]

    assert props["user_threshold"]["default"] == 0.05
    assert props["significance_threshold_method"]["default"] == "g_SCS"
    assert props["no_iea"]["default"] is False
