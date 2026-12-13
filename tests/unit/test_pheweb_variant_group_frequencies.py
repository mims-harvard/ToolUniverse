"""PheWeb variant PheWAS rows carry the per-group frequencies and imputation
quality the instance answered.

Each PheWeb phenotype row carries, besides the pooled allele frequency `af`
the wrapper already returned, the case- and control-specific allele frequencies
(UKB-TOPMed binary phenotypes), the association test statistic `tstat`, the
imputation-quality `r2` (BioBank Japan), and the pre-harmonisation
`original_phenocode`. Measured live 2026-12-12 on rs7903146 (TCF7L2) in
UKB-TOPMed: case_af 0.35 vs control_af 0.29 -- the per-group difference that IS
the association signal and is not recoverable from the pooled af -- and all of
case_af / control_af / tstat were dropped on every row. BioBank Japan rows
carry r2 and original_phenocode, also dropped.

Network is mocked; an explicit variant skips rsID resolution.
"""

from unittest.mock import MagicMock, patch

from tooluniverse.pheweb_phewas_tool import PheWebPheWASTool


def _cfg(biobank="ukb_topmed"):
    return {
        "name": f"{biobank}_phewas",
        "type": "PheWebPheWASTool",
        "fields": {"biobank": biobank},
        "parameter": {"type": "object", "properties": {}},
    }


def _resp(json_body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_body
    r.raise_for_status.return_value = None
    return r


def test_ukb_topmed_row_carries_case_and_control_af():
    body = {
        "phenos": [
            {
                "phenocode": "250.2",
                "phenostring": "Type 2 diabetes",
                "pval": 1e-20,
                "af": 0.29,
                "case_af": 0.35,
                "control_af": 0.29,
                "tstat": 2100.0,
            }
        ]
    }
    tool = PheWebPheWASTool(_cfg("ukb_topmed"))
    with patch.object(tool, "_get", return_value=_resp(body)):
        out = tool.run({"variant": "10:112998590:C:T"})
    row = out["data"]["associations"][0]
    assert row["case_af"] == 0.35
    assert row["control_af"] == 0.29
    assert row["tstat"] == 2100.0
    # the pooled af is not the per-group signal
    assert row["af"] == 0.29


def test_biobank_japan_row_carries_imputation_r2_and_original_phenocode():
    body = {
        "phenos": [
            {
                "phenocode": "T2D",
                "phenostring": "Type 2 diabetes",
                "pval": 1e-9,
                "af": 0.2,
                "r2": 0.98,
                "original_phenocode": "Type2Diabetes",
            }
        ]
    }
    tool = PheWebPheWASTool(_cfg("bbj"))
    with patch.object(tool, "_get", return_value=_resp(body)):
        out = tool.run({"variant": "12:112241766:G:A"})
    row = out["data"]["associations"][0]
    assert row["r2"] == 0.98
    assert row["original_phenocode"] == "Type2Diabetes"
