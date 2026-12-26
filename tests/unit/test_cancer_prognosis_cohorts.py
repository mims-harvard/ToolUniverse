"""CancerPrognosis: what a cohort holds, and what cBioPortal failed to say.

Live: ESR1 in TCGA-BRCA was summarised over 500 of 1108 samples; 20 studies name
their expression profile *_mrna_seq_tpm and were reported as having none; 15 studies
have PFS or DSS only and answered 0 patients; "follicular lymphoma" returned the
diffuse large B-cell cohort.
"""

from unittest.mock import patch

import pytest
import requests

from tooluniverse import cancer_prognosis_tool
from tooluniverse.cancer_prognosis_tool import CancerPrognosisTool

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, body, status=200):
        self._body = body
        self.status_code = status

    def json(self):
        return self._body


def _run(operation, arguments, get, post=None):
    tool = CancerPrognosisTool(
        {"parameter": {"properties": {"operation": {"enum": [operation]}}}}
    )
    with (
        patch.object(tool.session, "get", get),
        patch.object(tool.session, "post", post),
        patch.object(cancer_prognosis_tool.time, "sleep", lambda _s: None),
    ):
        return tool.run(arguments)


def _clinical(rows):
    def get(url, params=None, timeout=None):
        assert "clinical-data" in url
        return _Response(
            [{"patientId": p, "clinicalAttributeId": a, "value": v} for p, a, v in rows]
        )

    return get


def _broken(url, **_kwargs):
    return _Response({}, status=503)


def _unreachable(url, **_kwargs):
    raise requests.exceptions.ConnectionError("no route")


@pytest.mark.parametrize("get", [_broken, _unreachable])
@pytest.mark.parametrize(
    "operation,arguments",
    [
        ("get_survival_data", {"cancer": "BRCA"}),
        ("get_gene_expression", {"cancer": "BRCA", "gene": "ESR1"}),
        ("search_studies", {"keyword": "breast"}),
        ("get_study_summary", {"cancer": "BRCA"}),
    ],
)
def test_an_outage_is_not_a_missing_study(operation, arguments, get):
    out = _run(operation, arguments, get)
    assert out["status"] == "error"
    assert "did not answer" in out["error"]
    assert "not found" not in out["error"].lower()


def _expression(samples, profiles):
    def get(url, params=None, timeout=None):
        if "molecular-profiles" in url:
            return _Response(profiles)
        if "/genes/" in url:
            return _Response({"entrezGeneId": 2099})
        return _Response(
            [{"sampleId": f"S{i}"} for i in range(samples)][: params["pageSize"]]
        )

    def post(url, json=None, params=None, timeout=None):
        return _Response(
            [
                {"sampleId": r["sampleId"], "patientId": r["sampleId"], "value": i}
                for i, r in enumerate(json["sampleMolecularIdentifiers"])
            ]
        )

    return get, post


def _profile(name, datatype="CONTINUOUS"):
    return {
        "molecularProfileId": name,
        "name": name,
        "molecularAlterationType": "MRNA_EXPRESSION",
        "datatype": datatype,
    }


def test_the_summary_describes_the_cohort_whatever_the_page_size():
    get, post = _expression(1100, [_profile("brca_tcga_rna_seq_v2_mrna")])
    small, large = (
        _run(
            "get_gene_expression",
            {"cancer": "BRCA", "gene": "ESR1", "max_samples": n},
            get,
            post,
        )
        for n in (5, 2000)
    )
    assert small["data"]["n_samples_with_expression_data"] == 1100
    assert small["data"]["expression_summary"] == large["data"]["expression_summary"]
    assert len(small["data"]["samples"]) == 5
    assert "5 of 1100" in small["truncation_note"]


def test_a_profile_named_by_its_unit_is_found():
    get, post = _expression(
        3,
        [
            _profile("cll_broad_2022_mrna_seq_tpm_all_sample_Zscores", "Z-SCORE"),
            _profile("cll_broad_2022_mrna_seq_tpm"),
        ],
    )
    out = _run(
        "get_gene_expression", {"study_id": "cll_broad_2022", "gene": "ESR1"}, get, post
    )
    assert out["data"]["profile_id"] == "cll_broad_2022_mrna_seq_tpm"


def test_a_mirna_profile_is_not_taken_for_gene_expression():
    """pancan_pcawg_2020 lists its miRNA profile first; it holds no genes."""
    get, post = _expression(
        3, [_profile("x_2020_mirna"), _profile("x_2020_mrna_seq_fpkm_capture")]
    )
    out = _run("get_gene_expression", {"study_id": "x_2020", "gene": "TP53"}, get, post)
    assert out["data"]["profile_id"] == "x_2020_mrna_seq_fpkm_capture"


PFS_ONLY = [
    ("P1", "PFS_MONTHS", "3.5"),
    ("P1", "PFS_STATUS", "1:PROGRESSION"),
    ("P2", "PFS_MONTHS", "9"),
    ("P2", "PFS_STATUS", "0:CENSORED"),
    ("P3", "PFS_MONTHS", "NA"),
    ("P3", "PFS_STATUS", "0:CENSORED"),
]


def test_a_study_with_only_pfs_returns_it():
    out = _run("get_survival_data", {"cancer": "x_2020"}, _clinical(PFS_ONLY))
    assert out["data"]["patients_by_endpoint"] == {"PFS": 2}
    pfs = out["data"]["other_endpoints"]["PFS"]
    assert (pfs["n_patients"], pfs["n_events"]) == (2, 1)


def test_pfs_can_be_asked_for_and_is_otherwise_only_counted():
    rows = [*PFS_ONLY, ("P1", "OS_MONTHS", "5"), ("P1", "OS_STATUS", "0:LIVING")]
    plain = _run("get_survival_data", {"cancer": "x"}, _clinical(rows))["data"]
    assert plain["patients_by_endpoint"] == {"OS": 1, "PFS": 2}
    assert "other_endpoints" not in plain
    asked = _run(
        "get_survival_data", {"cancer": "x", "endpoint": "pfs"}, _clinical(rows)
    )
    assert asked["data"]["other_endpoints"]["PFS"]["total_patients"] == 2
    none = _run(
        "get_survival_data", {"cancer": "x", "endpoint": "DSS"}, _clinical(rows)
    )
    assert none["status"] == "error" and "OS, PFS" in none["error"]


@pytest.mark.parametrize(
    "asked,said", [("lung", "Squamous"), ("COAD", "rectal"), ("LUAD", None)]
)
def test_a_name_wider_than_the_cohort_is_noted(asked, said):
    rows = [("P1", "OS_MONTHS", "5"), ("P1", "OS_STATUS", "0:LIVING")]
    out = _run("get_survival_data", {"cancer": asked}, _clinical(rows))["data"]
    if said:
        assert said in out["cohort_note"]
    else:
        assert "cohort_note" not in out


def test_follicular_lymphoma_is_not_answered_with_another_lymphoma():
    asked = []

    def get(url, params=None, timeout=None):
        asked.append(url)
        return _Response(None, status=404)

    out = _run("get_survival_data", {"cancer": "Follicular lymphoma"}, get)
    assert out["status"] == "error" and "search_studies" in out["error"]
    assert "dlbc" not in asked[0]


def test_a_study_search_says_how_many_matched():
    def get(url, params=None, timeout=None):
        return _Response(
            [{"studyId": f"brca_{i}", "name": "Breast"} for i in range(30)]
        )

    out = _run("search_studies", {"keyword": "breast", "limit": 4}, get)["data"]
    assert (out["n_results"], out["total_matches"], out["truncated"]) == (4, 30, True)
