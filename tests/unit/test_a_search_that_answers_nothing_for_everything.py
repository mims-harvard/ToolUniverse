"""Two searches that answered "nothing found" whatever they were asked.

Same shape as the ZINC structure search (#1485): the service accepts the query,
answers 200 with no hits for every input, and the wrapper reports that as a
successful empty answer -- which a caller reads as "the database holds no such
thing", the one thing it does not mean. Found by asking 436 search tools for
their own declared example and keeping the ones that answered success with no
records.

Measured 2026-12-27, against the services themselves:

``SCXA_search_gene``
    ``GET /gxa/sc/json/search?symbol=TP53`` -> ``{"results": [], "reason":
    "Gene unknown"}``, HTTP 200. The same for ACTB, CD19, ``ensgene=
    ENSG00000141510``, and with ``species`` both given and omitted, while
    ``/gxa/sc/json/experiments`` lists experiments normally. The wrapper
    dropped ``reason`` and answered ``{"status": "success", "data": [],
    "metadata": {"total_experiments": 0}}``.

``MetabolomicsWorkbench_find_studies_by_phenotype``
    ``/rest/metstat/;;;Human;Blood;Diabetes`` -> ``[]``, and so do the six
    METSTAT examples on Metabolomics Workbench's own REST documentation page
    (``;;;;;;C00632``, ``;;;;;;;Desmosterol``, ``LCMS;POSITIVE;HILIC;Human;
    Blood;Diabetes``, ``;;;Mouse;Brain;Metabolic``, ``;;;Human;Blood;;;
    Tyrosine``) and the widest filter ``;;;Human;;;;``. Meanwhile
    ``/rest/study/study_title/diabetes/summary`` returns 41 studies, 26 of them
    human, so the service holds what the query asked for. The tool's own
    description promised "28 studies including ST003897".

Two further faults of the same family, found while measuring these:

* the empty answer carried RefMet's "use an exact metabolite name" advice in
  every context, so a phenotype query that found nothing was told to spell its
  metabolite differently;
* METSTAT answers a filter combination it will not take with a plain sentence
  and HTTP 200 ("You must specify at least one of: ANALYSIS_TYPE;..."), which
  was passed through as the answer, under status success.

Offline: the HTTP layer is mocked with the bodies the services returned.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import tooluniverse
from tooluniverse.metabolomics_workbench_tool import MetabolomicsWorkbenchTool
from tooluniverse.scxa_tool import SCExpressionAtlasTool

pytestmark = pytest.mark.unit

DATA = Path(tooluniverse.__file__).parent / "data"


def _configs(filename):
    return {
        tool["name"]: tool
        for tool in json.loads((DATA / filename).read_text("utf-8"))
    }


def _response(body, *, text=None, status=200):
    response = MagicMock()
    response.status_code = status
    response.text = json.dumps(body) if text is None else text
    response.json.return_value = body
    response.raise_for_status.return_value = None
    return response


# --------------------------------------------------------------------------
# EBI Single Cell Expression Atlas
# --------------------------------------------------------------------------
GENE_UNKNOWN = {"results": [], "reason": "Gene unknown"}


def _scxa():
    config = _configs("scxa_tools.json")["SCXA_search_gene"]
    return SCExpressionAtlasTool(config)


@pytest.mark.parametrize("gene", ["TP53", "ENSG00000141510"])
def test_the_atlas_saying_gene_unknown_is_not_an_empty_hit_list(gene):
    with patch("tooluniverse.scxa_tool.requests.get") as get:
        get.return_value = _response(GENE_UNKNOWN)
        result = _scxa().run({"gene": gene, "species": "Homo sapiens"})

    assert result["status"] == "error", result
    assert "Gene unknown" in result["error"]
    assert result["upstream_reason"] == "Gene unknown"
    # It must not read as an answer about this gene's expression.
    assert "SCXA_list_experiments" in result["error"]
    assert "total_experiments" not in json.dumps(result)


def test_a_real_hit_list_is_still_a_success():
    """The error must not swallow the answer if the endpoint starts working."""
    body = {
        "matchingGeneId": "ENSG00000141510",
        "results": [
            {
                "element": {
                    "experimentAccession": "E-MTAB-5061",
                    "experimentDescription": "Human pancreas",
                    "species": "Homo sapiens",
                    "numberOfAssays": 3514,
                    "type": "Single-cell RNA-Seq mRNA baseline",
                    "factors": ["disease"],
                }
            }
        ],
    }
    with patch("tooluniverse.scxa_tool.requests.get") as get:
        get.return_value = _response(body)
        result = _scxa().run({"gene": "TP53"})

    assert result["status"] == "success", result
    assert result["data"][0]["accession"] == "E-MTAB-5061"
    assert result["metadata"]["total_experiments"] == 1


def test_an_empty_answer_with_no_reason_stays_a_success():
    """A genuine zero from a working endpoint is not turned into an error."""
    with patch("tooluniverse.scxa_tool.requests.get") as get:
        get.return_value = _response({"results": [], "matchingGeneId": "ENSG0"})
        result = _scxa().run({"gene": "TP53"})

    assert result["status"] == "success", result
    assert result["data"] == []


# --------------------------------------------------------------------------
# Metabolomics Workbench
# --------------------------------------------------------------------------
TITLE_HITS = {
    "1": {
        "study_id": "ST004967",
        "study_title": "Enhanced Stem Cell-Derived Pancreatic Beta Cells in diabetes",
        "species": "Homo sapiens",
    },
    "2": {
        "study_id": "ST005405",
        "study_title": "Glucosidase inhibitor in type 2 diabetes",
        "species": "Mus musculus",
    },
}


def _workbench():
    config = _configs("metabolomics_workbench_tools.json")[
        "MetabolomicsWorkbench_find_studies_by_phenotype"
    ]
    return MetabolomicsWorkbenchTool(config)


def _answers(metstat_body, *, metstat_text=None, title_body=TITLE_HITS):
    """METSTAT answers first, the study-title search second."""

    def get(url, timeout=None):
        if "metstat" in url:
            return _response(metstat_body, text=metstat_text)
        return _response(title_body)

    return get


def test_an_empty_metstat_answer_becomes_the_title_search_and_says_so():
    with patch("tooluniverse.metabolomics_workbench_tool.requests.get") as get:
        get.side_effect = _answers([])
        result = _workbench().run(
            {"species": "Human", "source": "Blood", "disease": "Diabetes"}
        )

    assert result["status"] == "success", result
    assert result["matched_by"] == "study_title"
    assert result["searched_word"] == "Diabetes"
    # Only the species asked for, and the mouse study is not it.
    assert [s["study_id"] for s in result["data"]] == ["ST004967"]
    note = result["note"]
    assert "answers that way for every filter" in note
    assert "A title is not the curated phenotype annotation" in note
    # The filters a title search cannot honour are named, not silently dropped.
    assert "source" in note


def test_a_filter_the_service_refuses_is_not_a_successful_answer():
    """METSTAT's plain-sentence refusal used to be returned as `data`."""
    refusal = "You must specify at least one of: ANALYSIS_TYPE;POLARITY;\nexiting"
    with patch("tooluniverse.metabolomics_workbench_tool.requests.get") as get:
        get.side_effect = _answers(refusal, metstat_text=refusal)
        result = _workbench().run({"disease": "zzzznotadisease"})

    assert result["status"] == "error", result
    assert "refused this METSTAT filter" in result["error"]
    assert "ANALYSIS_TYPE" in result["error"]


def test_nothing_in_the_titles_either_is_an_error_about_titles():
    with patch("tooluniverse.metabolomics_workbench_tool.requests.get") as get:
        get.side_effect = _answers([], title_body=[])
        result = _workbench().run({"disease": "Diabetes"})

    assert result["status"] == "error", result
    assert "answer about titles" in result["error"]


def test_a_filter_no_title_search_can_use_is_an_error():
    with patch("tooluniverse.metabolomics_workbench_tool.requests.get") as get:
        get.side_effect = _answers([])
        result = _workbench().run({"polarity": "POSITIVE"})

    assert result["status"] == "error", result
    assert "Nothing was left to search study titles with" in result["error"]


def test_the_empty_answer_does_not_hand_refmet_advice_to_every_context():
    """A phenotype query was told to spell its metabolite differently."""
    phenotype = _workbench()
    refmet = MetabolomicsWorkbenchTool(
        _configs("metabolomics_workbench_tools.json")[
            "MetabolomicsWorkbench_get_refmet_info"
        ]
    )

    assert "RefMet requires exact metabolite names" in refmet._nothing_found_advice()
    assert "RefMet" not in phenotype._nothing_found_advice()
    assert "metstat" in phenotype._nothing_found_advice()


def test_the_descriptions_say_what_answers_and_what_does_not():
    phenotype = _configs("metabolomics_workbench_tools.json")[
        "MetabolomicsWorkbench_find_studies_by_phenotype"
    ]
    gene = _configs("scxa_tools.json")["SCXA_search_gene"]

    assert "measured 2026-12-27" in phenotype["description"]
    assert "study_title" in phenotype["description"]
    # The promise that METSTAT itself answers is gone.
    assert "-> 28 studies" not in phenotype["description"]
    assert "Gene unknown" in gene["description"]
    assert "SCXA_list_experiments" in gene["description"]
