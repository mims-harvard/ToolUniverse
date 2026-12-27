"""Regression guard: a GenCC submission must carry the evidence behind its
gene-disease validity classification, not only the harmonised labels.

GenCC's whole value is *curated* gene-disease validity calls, and the two
search tools returned eight harmonised fields (gene, disease, classification,
mode of inheritance, submitter, date) while dropping, on every submission, the
evidence that lets a caller read or cite the call:

    submitted_as_pmids                   filled on 24,659 / 31,868 submissions (77%)
    submitted_as_public_report_url       filled on 14,439 / 31,868           (45%)
    submitted_as_assertion_criteria_url  filled on 30,621 / 31,868           (96%)
    disease_original_curie               filled on 31,868 / 31,868          (100%)

Measured live against the GenCC bulk TSV export. A "Definitive" classification
arrived with no PMIDs, no report link and no criteria -- a success envelope the
caller could not verify. The submitter's own disease target
(``disease_original_curie``) was also dropped although the matcher already read
it, so an OMIM/Orphanet assertion was reported only as the harmonised MONDO.

The row is built by one shared ``_submission_row`` so a gene search and a
disease search carry the identical record.
"""

import pytest

from helpers.bulk_table import publish
from tooluniverse.gencc_tool import GenCCTool

pytestmark = pytest.mark.unit


# One GenCC TSV row, with the evidence fields filled the way a real curated
# submission fills them (BRCA2 / ClinGen, abbreviated).
_FIXTURE = [
    {
        "uuid": "GENCC_000101-HGNC_1101-OMIM_612555-HP_0000006-GENCC_100001",
        "gene_curie": "HGNC:1101",
        "gene_symbol": "BRCA2",
        "disease_curie": "MONDO:0012933",
        "disease_title": "breast-ovarian cancer, familial, susceptibility to, 2",
        "disease_original_curie": "OMIM:612555",
        "disease_original_title": "BREAST-OVARIAN CANCER, FAMILIAL, 2",
        "classification_curie": "GENCC:100001",
        "classification_title": "Definitive",
        "moi_curie": "HP:0000006",
        "moi_title": "Autosomal dominant",
        "submitter_curie": "GENCC:000101",
        "submitter_title": "Ambry Genetics",
        "submitted_as_hgnc_symbol": "BRCA2",
        "submitted_as_date": "2018-08-30 13:33:18",
        "submitted_as_public_report_url": "https://search.clinicalgenome.org/kb/gene-validity/CGGV:assertion_051bd795",
        "submitted_as_notes": "",
        "submitted_as_pmids": "11861370, 12065746, 14670928",
        "submitted_as_assertion_criteria_url": "PMID:\xa028106320",
    }
]


def _tool(name):
    return GenCCTool({"name": name, "parameter": {}})


def _publish(monkeypatch, tmp_path, row):
    lines = ["\t".join(row), "\t".join(row.values())]
    publish(monkeypatch, tmp_path, "\n".join(lines) + "\n")


@pytest.fixture
def _row(monkeypatch, tmp_path):
    _publish(monkeypatch, tmp_path, _FIXTURE[0])
    return _one_submission


def _one_submission(operation, args):
    out = _tool(f"gencc_{operation}").run({"operation": operation, **args})
    assert out["status"] == "success", out
    subs = out["data"]["submissions"]
    assert len(subs) == 1, subs
    return subs[0]


@pytest.mark.parametrize(
    "operation,args",
    [
        ("search_gene", {"gene_symbol": "BRCA2"}),
        ("search_disease", {"disease": "breast-ovarian cancer"}),
    ],
)
def test_submission_carries_the_evidence(_row, operation, args):
    row = _row(operation, args)

    # The PMIDs the classification rests on, parsed to a list.
    assert row["pmids"] == ["11861370", "12065746", "14670928"]

    # The curator's full public report, and the assertion-criteria framework
    # (non-breaking space normalised away).
    assert row["public_report_url"].startswith("https://search.clinicalgenome.org")
    assert row["assertion_criteria_url"] == "PMID: 28106320"

    # The submitter's own disease target, kept beside the harmonised MONDO.
    assert row["disease_curie"] == "MONDO:0012933"
    assert row["disease_original_curie"] == "OMIM:612555"

    # The identifying curies needed to join or follow up.
    assert row["uuid"].startswith("GENCC_000101")
    assert row["classification_curie"] == "GENCC:100001"
    assert row["mode_of_inheritance_curie"] == "HP:0000006"
    assert row["submitter_curie"] == "GENCC:000101"


def test_absent_evidence_is_empty_not_missing(monkeypatch, tmp_path):
    """A submission with no cited PMIDs yields [] / None, not a dropped key."""
    bare = dict(_FIXTURE[0])
    bare["submitted_as_pmids"] = ""
    bare["submitted_as_public_report_url"] = ""
    _publish(monkeypatch, tmp_path, bare)
    out = _tool("gencc_search_gene").run(
        {"operation": "search_gene", "gene_symbol": "BRCA2"}
    )
    row = out["data"]["submissions"][0]
    assert row["pmids"] == []
    assert row["public_report_url"] is None
