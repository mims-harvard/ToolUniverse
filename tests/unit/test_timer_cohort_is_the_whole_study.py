"""TIMER's survival and correlation ran on a cut, mixed cohort.

Measured live against cBioPortal, 2026-12-24: brca_tcga has 1108 samples --
1101 primary tumours (-01) and 7 metastases (-06), 7 patients carrying both.

* `_get_samples` asked for one page of 1000, so the survival test ran on 984
  patients of the 1092 that have both expression and survival, and said
  nothing about the cut.
* Expression was keyed by patient id, so for those 7 patients whichever record
  arrived last won: a metastasis could replace the primary tumour value in an
  analysis about primary tumours.
* The log-rank p was `round(p, 6)`, so every p below 5e-7 was reported as 0.0
  -- while the module's own `_p_value` helper already rounded the correlation
  p to six significant figures.
"""

from unittest.mock import patch

import pytest

from tooluniverse.timer_tool import TIMERTool, _p_value

pytestmark = pytest.mark.unit


def _tool():
    return TIMERTool({"name": "TIMER2_survival_association", "type": "TIMERTool"})


def test_samples_are_paged_rather_than_one_page_read_as_the_cohort():
    """1108 samples must arrive as 1108, not as the first page."""
    pages = [
        [{"sampleId": "TCGA-A-%04d-01" % i} for i in range(1000)],
        [{"sampleId": "TCGA-B-%04d-01" % i} for i in range(108)],
    ]
    calls = []

    class _Resp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    def fake_get(url, params=None, timeout=None):
        calls.append(params)
        return _Resp(pages[params["pageNumber"]])

    with patch("tooluniverse.timer_tool.requests.get", side_effect=fake_get):
        samples = _tool()._get_samples("brca_tcga", n=5000)

    assert len(samples) == 1108
    assert [c["pageNumber"] for c in calls] == [0, 1]


def test_a_metastasis_does_not_replace_the_primary_tumour_value():
    """-06 is set aside, and two primaries for one patient are averaged."""
    records = [
        {"sampleId": "TCGA-AA-1111-01", "value": 10.0},
        {"sampleId": "TCGA-AA-1111-06", "value": 900.0},
        {"sampleId": "TCGA-BB-2222-01", "value": 20.0},
        {"sampleId": "TCGA-BB-2222-01B", "value": 30.0},
        {"sampleId": "TCGA-CC-3333-01", "value": None},
    ]

    by_patient, counts = TIMERTool._primary_tumour_expression(records)

    assert by_patient == {"TCGA-AA-1111": 10.0, "TCGA-BB-2222": 25.0}
    assert counts["non_primary"] == 1
    assert counts["no_value"] == 1
    assert counts["primary"] == 3


def test_a_tiny_log_rank_p_is_not_reported_as_zero():
    """round(p, 6) made 1.2e-20 into 0.0; six significant figures keeps it."""
    scipy_stats = pytest.importorskip("scipy.stats")

    class _Result:
        statistic = -9.87654321
        pvalue = 1.234567e-20

    patients = ["TCGA-ZZ-%04d" % i for i in range(40)]
    expression = [
        {"sampleId": patient + "-01", "value": float(index)}
        for index, patient in enumerate(patients)
    ]
    os_months = {patient: 10.0 + index for index, patient in enumerate(patients)}
    os_status = {patient: "1:DECEASED" for patient in patients}

    tool = _tool()
    with (
        patch.object(TIMERTool, "_resolve_study", return_value=("brca_tcga", None)),
        patch.object(
            TIMERTool, "_get_mrna_profile", return_value="brca_tcga_rna_seq_v2_mrna"
        ),
        patch.object(TIMERTool, "_get_gene_id", return_value=925),
        patch.object(TIMERTool, "_get_os_data", return_value=(os_months, os_status)),
        patch.object(
            TIMERTool, "_get_samples", return_value=[r["sampleId"] for r in expression]
        ),
        patch.object(TIMERTool, "_get_expression", return_value=expression),
        patch.object(scipy_stats, "logrank", return_value=_Result()),
    ):
        result = tool.run(
            {"operation": "survival_association", "cancer": "BRCA", "gene": "CD8A"}
        )

    assert result["status"] == "success"
    assert result["data"]["log_rank_p_value"] == 1.23457e-20
    assert result["data"]["cohort"]["primary_tumour_samples_used"] == 40


def test_p_value_helper_keeps_six_significant_figures():
    """The helper the correlation already used, now used by survival too."""
    assert _p_value(1.234567e-20) == 1.23457e-20
    assert _p_value(0.0314159265) == 0.0314159
