"""PharmGKB answers a gene-only question; both tools used to refuse it.

`PharmGKB_get_clinical_annotations` and `PharmGKB_get_dosing_guidelines` each
returned a hard error for a gene-only call, saying the API cannot list by gene.
Each claim was true of one endpoint and generalised to the whole API. Measured
2026-12-28 against the base URL the tool already uses:

    /data/clinicalAnnotation?relatedGenes.symbol=CYP2C19 -> HTTP 400
        {"message": "No such property: 'relatedGenes'"}
    /data/guideline?relatedGenes.symbol=CYP2C19          -> HTTP 400, the same

    /data/summaryAnnotation?location.genes.symbol=CYP2C19&view=min
        -> HTTP 200, 77 annotations
    /data/guidelineAnnotation?relatedGenes.symbol=CYP2C19
        -> HTTP 200, 37 annotations (12 CPIC, 20 DPWG)

So the gene axis exists on a neighbouring endpoint in both cases, and the ids
a clinical-annotation listing returns resolve on the annotation_id path this
tool already had (/data/clinicalAnnotation/1451905420 answers 200).
"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from tooluniverse.pharmgkb_tool import PharmGKBTool

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "pharmgkb_tools.json"
)

# One record as /data/summaryAnnotation?location.genes.symbol=CYP2C19&view=min
# returned it on 2026-12-28, trimmed to the keys the view carries.
MIN_ANNOTATION = {
    "id": 1451905420,
    "accessionId": "PA166280001",
    "levelOfEvidence": {"id": 827923056, "resource": "Level of Evidence", "term": "3"},
    "location": {
        "displayName": "CYP2C19*1, CYP2C19*2, CYP2C19*3",
        "genes": [{"objCls": "Gene", "id": "PA124", "symbol": "CYP2C19"}],
        "type": "haplotype",
    },
    "name": (
        "CYP2C19*1, CYP2C19*2, CYP2C19*3; sulfonamides, urea derivatives; "
        "Diabetes Mellitus, Type 2 (level 3 Efficacy)"
    ),
    "relatedChemicals": [
        {
            "objCls": "Chemical",
            "id": "PA10390",
            "name": "sulfonamides, urea derivatives",
        }
    ],
    "relatedChemicalsLogic": "And",
    "relatedGuidelines": [],
    "relatedLabels": [],
    "types": ["Efficacy"],
}

# One record as /data/guidelineAnnotation?relatedGenes.symbol=CYP2C19 returned
# it, with the long markdown bodies shortened.
GUIDELINE_ANNOTATION = {
    "objCls": "GuidelineAnnotation",
    "id": "PA166104999",
    "name": (
        "Annotation of CPIC Clinical Guideline for imipramine and CYP2C19, CYP2D6"
    ),
    "source": "CPIC",
    "dosingInformation": True,
    "recommendation": True,
    "summaryMarkdown": {"id": 1, "html": "<p>CPIC recommends ...</p>"},
    "textMarkdown": {"id": 2, "html": "<p>Full guideline text ...</p>"},
    "relatedChemicals": [
        {"objCls": "Chemical", "id": "PA449969", "name": "imipramine"}
    ],
    "relatedGenes": [{"objCls": "Gene", "id": "PA124", "symbol": "CYP2C19"}],
    "literature": [{"id": 1, "title": "CPIC Guideline ..."}],
    "history": [],
    "crossReferences": [],
}


def _config(name):
    for entry in json.loads(CONFIG.read_text(encoding="utf-8")):
        if entry.get("name") == name:
            return entry
    raise AssertionError(f"{name} is not declared in {CONFIG.name}")


def _tool(operation, payload):
    tool = PharmGKBTool({"fields": {"operation": operation}})
    tool._request_json = Mock(return_value=(200, {"data": payload}, None))
    return tool


def test_a_gene_lists_clinical_annotations_instead_of_erroring():
    """The gene branch makes the request PharmGKB answers, and returns rows."""
    tool = _tool("clinical_annotations", [MIN_ANNOTATION] * 77)
    result = tool.run({"gene": "CYP2C19", "limit": 2})

    assert result["status"] == "success", result.get("error")
    url, params = tool._request_json.call_args[0]
    assert url.endswith("/data/summaryAnnotation"), url
    assert params["location.genes.symbol"] == "CYP2C19"
    assert len(result["data"]) == 2


def test_a_gene_accession_lists_clinical_annotations():
    """gene_id is a PA accession; summaryAnnotation filters on it directly."""
    tool = _tool("clinical_annotations", [MIN_ANNOTATION])
    result = tool.run({"gene_id": "PA124"})

    assert result["status"] == "success", result.get("error")
    _, params = tool._request_json.call_args[0]
    assert params["location.genes.accessionId"] == "PA124"


def test_the_clinical_annotation_listing_discloses_its_cut_and_its_view():
    """77 rows is a lot: the count, the page and the projection are all said."""
    result = _tool("clinical_annotations", [MIN_ANNOTATION] * 77).run(
        {"gene": "CYP2C19", "limit": 2}
    )

    metadata = result["metadata"]
    assert metadata["total_results"] == 77
    assert metadata["returned"] == 2
    assert metadata["has_more"] is True
    assert metadata["next_offset"] == 2
    assert metadata["view"] == "min"
    # The `min` projection drops the annotation's prose. Saying so is the
    # difference between a narrow answer and a silent one.
    assert "allelePhenotypes" in metadata["omitted_fields"]
    assert "relatedDiseases" in metadata["omitted_fields"]
    assert "annotation_id" in result["note"]


def test_a_gene_lists_dosing_guidelines_instead_of_erroring():
    """The guideline gene branch asks /data/guidelineAnnotation."""
    tool = _tool("dosing_guidelines", [GUIDELINE_ANNOTATION] * 37)
    result = tool.run({"gene": "CYP2C19", "limit": 1})

    assert result["status"] == "success", result.get("error")
    url, params = tool._request_json.call_args[0]
    assert url.endswith("/data/guidelineAnnotation"), url
    assert params["relatedGenes.symbol"] == "CYP2C19"
    assert len(result["data"]) == 1
    assert result["metadata"]["total_results"] == 37
    assert result["metadata"]["has_more"] is True


def test_a_guideline_listing_can_be_narrowed_to_one_source():
    """CPIC and DPWG disagree, so which body issued it is a real filter."""
    tool = _tool("dosing_guidelines", [GUIDELINE_ANNOTATION] * 12)
    result = tool.run({"gene": "CYP2C19", "source": "CPIC"})

    _, params = tool._request_json.call_args[0]
    assert params["source"] == "CPIC"
    assert result["metadata"]["source_filter"] == "CPIC"
    assert result["metadata"]["sources_available"] == ["CPIC"]


def test_neither_tool_still_claims_the_api_cannot_list_by_gene():
    """The two refusal strings, and the parameter docs that echoed them."""
    for name in (
        "PharmGKB_get_clinical_annotations",
        "PharmGKB_get_dosing_guidelines",
    ):
        declared = json.dumps(_config(name)).lower()
        for claim in ("not supported", "does not support", "is unreliable"):
            assert claim not in declared, f"{name} still declares '{claim}'"


def test_a_gene_only_guideline_call_passes_parameter_validation():
    """`required: [guideline_id]` rejected a gene-only call before the tool ran."""
    assert _config("PharmGKB_get_dosing_guidelines")["parameter"]["required"] == []


def test_both_shapes_the_tools_return_are_declared():
    """A gene listing is a list; the id path is one object. Both, exactly once."""
    jsonschema = pytest.importorskip("jsonschema")
    for name, listing, single in (
        ("PharmGKB_get_clinical_annotations", [MIN_ANNOTATION], {"id": 1183618159}),
        (
            "PharmGKB_get_dosing_guidelines",
            [GUIDELINE_ANNOTATION],
            {"id": "PA166251465", "level": "A"},
        ),
    ):
        branches = _config(name)["return_schema"]["oneOf"]
        for payload in (listing, [], single, {"status": "error", "error": "no"}):
            matched = [
                index
                for index, branch in enumerate(branches)
                if jsonschema.Draft7Validator(branch).is_valid(payload)
            ]
            assert len(matched) == 1, (
                f"{name}: {len(matched)} of {len(branches)} branches match "
                f"{type(payload).__name__} payload {str(payload)[:60]}"
            )
