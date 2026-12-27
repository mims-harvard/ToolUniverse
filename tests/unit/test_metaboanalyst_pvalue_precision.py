"""Guard: enrichment p-values/FDR keep significant figures, not 6 decimals.

round(p, 6) collapses every p-value below 5e-7 to 0.0, so the single most
significant metabolite set in a biomarker-enrichment result was reported as
p_value = 0.0 and fdr = 0.0 -- a value a hypergeometric test never returns.
The biomarker endpoint is fully local (no network), so these are exact.
"""

import pytest

from tooluniverse.metaboanalyst_tool import BIOMARKER_SETS, MetaboAnalystTool

pytestmark = pytest.mark.unit


def _tool():
    return MetaboAnalystTool(
        {
            "name": "MetaboAnalyst_biomarker_enrichment",
            "type": "MetaboAnalystTool",
            "fields": {"endpoint": "biomarker_enrichment"},
            "parameter": {},
        }
    )


def test_tiny_pvalue_is_not_rounded_to_zero():
    # A query that is the entire glycolysis + TCA sets drives the top
    # hypergeometric p-value to ~8e-12, far below round(p, 6)'s 5e-7 floor.
    query = (
        BIOMARKER_SETS["Glycolysis and Gluconeogenesis"] + BIOMARKER_SETS["TCA Cycle"]
    )
    result = _tool().run({"metabolites": query})
    assert result["status"] == "success"
    rows = result["data"]
    assert rows, "expected at least one enriched set"

    top = rows[0]
    # The headline numbers must survive: they would both be 0.0 under round(p, 6).
    assert 0.0 < top["p_value"] < 1e-6, top["p_value"]
    assert 0.0 < top["fdr"] < 1e-6, top["fdr"]
    # Six significant figures of 8.0844065e-12.
    assert top["p_value"] == pytest.approx(8.08441e-12, rel=1e-4)

    # Every reported p-value and FDR is strictly positive (a hypergeometric
    # survival function never returns exactly 0 for an observed overlap).
    for row in rows:
        assert row["p_value"] > 0.0, row
        assert row["fdr"] > 0.0, row
