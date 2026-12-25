"""GDC tools: parameters that did nothing, a wrong denominator, empty fields.

`FakeGDC` answers like the service does where it matters: it refuses an
unknown `expand`, answers an unknown name with an empty success, and leaves a
filter on the counted field out of a facet.
"""

import io
import json
from urllib.parse import parse_qs, urlparse

import pytest

import tooluniverse.gdc_tool as gdc

pytestmark = pytest.mark.unit


def _conditions(node):
    if not node:
        return {}
    if node["op"] == "and":
        out = {}
        for child in node["content"]:
            out.update(_conditions(child))
        return out
    if node["op"] == "NOT":
        return {node["content"]["field"]: "present"}
    return {node["content"]["field"]: node["content"]["value"]}


def _page(hits=(), total=None):
    total = len(hits) if total is None else total
    return {"data": {"hits": list(hits), "pagination": {"total": total}}}


def _buckets(field, counts):
    buckets = [{"key": k, "doc_count": n} for k, n in counts.items()]
    return {"data": {"hits": [], "aggregations": {field: {"buckets": buckets}}}}


class FakeGDC:
    projects = {"TCGA-OV": 608, "TCGA-GBM": 617}
    genes = {"TP53": "ENSG00000141510"}

    def __init__(self):
        self.asked = []

    def post(self, url, payload, headers=None, timeout=30):
        self.asked.append((urlparse(url).path, payload, {}))
        gene = payload["gene_ids"][0]
        return {"raw": f"gene_id\tc1\tc2\tc3\n{gene}\t1.0\t4.0\t2.0\n"}

    def projects_(self, cond):
        wanted = cond.get("project_id") or list(self.projects)
        return [p for p in self.projects if p in wanted]

    def genes_(self, cond):
        wanted = (cond.get("symbol") or []) + (cond.get("gene_id") or [])
        return [
            {"symbol": s, "gene_id": g}
            for s, g in self.genes.items()
            if s in wanted or g in wanted
        ]


def _route(fake):
    def projects(query, cond):
        return _page(
            [
                {"project_id": p, "summary": {"case_count": fake.projects[p]}}
                for p in fake.projects_(cond)
            ]
        )

    def ssm_occurrences(query, cond):
        if cond.get("genes.symbol") != ["TP53"]:
            return _page()
        ids = [("TCGA-OV", n) for n in range(367)] + [("TCGA-GBM", 0)]
        return _page(
            [
                {"case": {"case_id": f"{p}{n}", "project": {"project_id": p}}}
                for p, n in ids
            ]
        )

    def cnv_occurrences(query, cond):
        if cond.get("cnv.consequence.gene.symbol") != ["TP53"]:
            return _page()
        changes = ["Loss", "Loss", "Loss", "Amplification"]
        cases = ["a", "a", "b", "c"]  # one case is reported twice
        return _page(
            [
                {"cnv": {"cnv_change_5_category": c}, "case": {"case_id": i}}
                for c, i in zip(changes, cases)
            ]
        )

    def cases(query, cond):
        field = query.get("facets")
        if field == "project.project_id":
            return _buckets(field, {"TCGA-OV": 419, "TCGA-LGG": 512})
        if field == "primary_site":
            return _buckets(field, {"bronchus and lung": 5, "lung base": 1, "brain": 3})
        if "files.data_type" in cond:
            return _page(total=10)
        if cond.get("project.project_id", ["TCGA-OV"])[0] not in fake.projects:
            return _page()
        case = {"case_id": "c", "diagnoses": [{"primary_diagnosis": "Serous"}]}
        expand = query.get("expand", "").split(",")
        assert "treatments" not in expand, "GDC: unrecognized values: [treatments]"
        if "diagnoses.treatments" in expand:
            case["diagnoses"][0]["treatments"] = [{"therapeutic_agents": "Carboplatin"}]
        if "follow_ups" in expand:
            case["follow_ups"] = [
                {"days_to_follow_up": 200, "disease_response": "TF-Tumor Free"},
                {
                    "days_to_follow_up": 900,
                    "disease_response": "WT-With Tumor",
                    "progression_or_recurrence": "Yes",
                    "days_to_recurrence": 511,
                },
                {"days_to_follow_up": None},
            ]
        return _page([case])

    def survival(query, cond):
        gene, only_ssm = cond.get("gene.symbol"), any("ssm" in k for k in cond)
        n = 0 if cond["project.project_id"] not in fake.projects else 4
        if gene:
            n = 0 if gene != ["TP53"] else (3 if only_ssm else 4)
        donors = [
            {"time": 10 * k, "censored": k == 1, "survivalEstimate": 1 - k / 4}
            for k in range(1, n + 1)
        ]
        return {"results": [{"donors": donors}]}

    routes = {
        "projects": projects,
        "genes": lambda query, cond: _page(fake.genes_(cond)),
        "ssm_occurrences": ssm_occurrences,
        "cnv_occurrences": cnv_occurrences,
        "cases": cases,
        "files": lambda query, cond: _page([{"file_id": "f"}]),
        "ssms": lambda query, cond: _page(),
        "analysis/survival": survival,
    }

    def get(url, headers=None, timeout=30):
        parsed = urlparse(url)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        cond = _conditions(json.loads(query.get("filters", "null")))
        fake.asked.append((parsed.path, query, cond))
        return routes[parsed.path.strip("/")](query, cond)

    fake.get = get
    return fake


@pytest.fixture
def service(monkeypatch):
    fake = _route(FakeGDC())
    monkeypatch.setattr(gdc, "_http_get", fake.get)
    monkeypatch.setattr(gdc, "_http_post", fake.post)
    return fake


def _run(cls, **args):
    return getattr(gdc, cls)({}).run(args)


def test_frequency_is_over_the_sequenced_cases(service):
    """TP53 in TCGA-OV: 367 of 419 sequenced cases, 88%. It said 60%."""
    data = _run("GDCMutationFreqByProjectTool", gene_symbol="TP53")["data"]
    ovary = data["projects"][0]
    assert ovary["project_id"] == "TCGA-OV"
    assert ovary["frequency"] == round(367 / 419, 4)
    assert (ovary["sequenced_case_count"], ovary["total_case_count"]) == (419, 608)
    assert data["sequenced_projects_without_mutation"] == ["TCGA-LGG"]


def test_a_frequency_over_all_cases_says_so(service):
    data = _run("GDCMutationFreqByProjectTool", gene_symbol="TP53")["data"]
    brain = data["projects"][1]
    assert brain["sequenced_case_count"] is None
    assert brain["frequency_denominator"] == "total_case_count"
    assert "lower bound" in data["frequency_note"]


def test_copy_number_answers_for_the_gene(service):
    out = _run("GDCCNVTool", project_id="TCGA-OV", gene_symbol="TP53")
    assert out["gene_cnv"]["cases_with_gene_level_copy_number"] == 10
    assert out["gene_cnv"]["changes"] == [
        {"change": "Loss", "case_count": 2, "frequency": 0.2},
        {"change": "Amplification", "case_count": 1, "frequency": 0.1},
    ]
    assert "gene_cnv" not in _run("GDCCNVTool", project_id="TCGA-OV")


@pytest.mark.parametrize(
    "gene", [{"gene_id": "ENSG00000141510.18"}, {"gene_symbol": "TP53"}]
)
def test_expression_answers_for_the_gene(service, gene):
    out = _run("GDCGeneExpressionTool", project_id="TCGA-OV", max_cases=2, **gene)
    expression = out["gene_expression"]
    assert expression["cases_with_values"] == 3
    assert (expression["median"], expression["max"]) == (2.0, 4.0)
    assert expression["values"][1] == {"case_id": "c2", "value": 4.0}
    assert expression["truncated"] and "max_cases=3" in expression["note"]


def test_survival_with_a_gene_takes_only_mutated_cases(service):
    data = _run("GDCSurvivalTool", project_id="TCGA-OV", gene_symbol="TP53")["data"]
    assert data["total_donors"] == 3  # 4 with the copy-number-only case
    assert data["median_survival_days"] == 20


def test_clinical_data_has_treatments_and_follow_up(service):
    case = _run("GDCClinicalDataTool", project_id="TCGA-OV")["data"]["cases"][0]
    assert case["treatments"][0]["therapeutic_agents"] == "Carboplatin"
    assert case["days_to_last_follow_up"] == 900
    assert case["progression_or_recurrence"] == "yes"
    assert case["days_to_recurrence"] == 511
    assert case["last_known_disease_status"] == "WT-With Tumor"


def test_a_site_is_found_by_a_word_of_it(service):
    data = _run("GDCClinicalDataTool", primary_site="Lung")["data"]
    assert data["filter_values_used"] == {
        "primary_site": ["bronchus and lung", "lung base"]
    }
    asked = [cond for path, _, cond in service.asked if "primary_site" in cond]
    assert asked == [{"primary_site": ["bronchus and lung", "lung base"]}]
    exact = _run("GDCClinicalDataTool", primary_site="Brain")["data"]
    assert "filter_values_used" not in exact
    unknown = _run("GDCClinicalDataTool", primary_site="Lunge")
    assert unknown["status"] == "error" and "bronchus and lung" in unknown["error"]


@pytest.mark.parametrize(
    "cls,args",
    [
        ("GDCCasesTool", {"project_id": "TCGA-NOPE"}),
        ("GDCClinicalDataTool", {"project_id": "TCGA-NOPE"}),
        ("GDCSurvivalTool", {"project_id": "TCGA-NOPE"}),
        ("GDCSurvivalTool", {"project_id": "TCGA-OV", "gene_symbol": "P53"}),
        ("GDCSSMTool", {"gene_symbol": "P53"}),
        ("GDCMutationFreqByProjectTool", {"gene_symbol": "P53"}),
        ("GDCMutationFrequencyTool", {"gene_symbol": "P53"}),
        ("GDCCNVTool", {"project_id": "TCGA-OV", "gene_symbol": "P53"}),
    ],
)
def test_an_unknown_name_is_not_an_empty_answer(service, cls, args):
    out = _run(cls, **args)
    assert out["status"] == "error", out
    assert list(args.values())[-1] in out["error"]


def test_a_known_gene_without_data_stays_an_empty_success(service):
    assert _run("GDCSSMTool", gene_symbol="TP53")["status"] == "success"


@pytest.mark.parametrize(
    "cls,args",
    [
        ("GDCCasesTool", {"project_id": "TCGA-OV"}),
        ("GDCFilesTool", {"data_type": "Aligned Reads"}),
        ("GDCProjectsTool", {}),
        ("GDCSSMTool", {"gene_symbol": "TP53"}),
        ("GDCGeneExpressionTool", {"project_id": "TCGA-OV"}),
        ("GDCCNVTool", {"project_id": "TCGA-OV"}),
        ("GDCMutationFrequencyTool", {"gene_symbol": "TP53"}),
        ("GDCMutationFreqByProjectTool", {"gene_symbol": "TP53"}),
        ("GDCClinicalDataTool", {"project_id": "TCGA-OV"}),
        ("GDCSurvivalTool", {"project_id": "TCGA-OV"}),
    ],
)
def test_a_web_page_is_not_data(monkeypatch, cls, args):
    monkeypatch.setattr(
        gdc, "urlopen", lambda *a, **k: io.BytesIO(b"<!DOCTYPE html><html>Down</html>")
    )
    out = _run(cls, **args)
    assert out["status"] == "error", out
    assert "web page" in str(out)
