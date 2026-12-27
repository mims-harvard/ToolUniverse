"""FAERS reactions are MedDRA terms in British spelling.

"Diarrhea" returned an empty success, "Diarrhoea" thousands of reports. A date
range copied from openFDA's documentation ("[a+TO+b]") was quoted and matched
nothing. The case-report search had no timeout.
"""

import pytest
import requests

from tooluniverse.medical_spelling import british_spelling
from tooluniverse.openfda_adv_tool import (
    FDADrugAdverseEventDetailTool,
    FDADrugAdverseEventTool,
    _render_clause,
)

FIELD = "patient.reaction.reactionmeddrapt"


@pytest.mark.parametrize(
    "american, british",
    [
        ("Diarrhea", "Diarrhoea"),
        ("ANEMIA", "ANAEMIA"),
        ("Hemorrhage", "Haemorrhage"),
        ("Edema peripheral", "Oedema peripheral"),
        ("Dyspnea", "Dyspnoea"),
        ("Hyperglycemia", "Hyperglycaemia"),
        ("Hospitalization", "Hospitalisation"),
        ("Diarrhoea", "Diarrhoea"),
        ("Haemorrhage", "Haemorrhage"),
        ("Angioedema", "Angioedema"),
        ("Nausea", "Nausea"),
        ("Neutropenia", "Neutropenia"),
        ("Rhabdomyolysis", "Rhabdomyolysis"),
    ],
)
def test_british_spelling(american, british):
    assert british_spelling(american) == british


def test_clause_searches_both_spellings_of_a_reaction_only():
    assert (
        _render_clause(FIELD, "Diarrhea")
        == f'({FIELD}:"Diarrhea"+OR+{FIELD}:"Diarrhoea")'
    )
    assert _render_clause(FIELD, "Nausea") == f'{FIELD}:"Nausea"'
    assert _render_clause("x.brand_name", "Edema") == 'x.brand_name:"Edema"'


def test_range_as_the_openfda_documentation_writes_it():
    assert (
        _render_clause("receivedate", "[20141001+TO+20141231]")
        == "receivedate:[20141001 TO 20141231]"
    )


def test_british_row_answers_the_american_question():
    tool = object.__new__(FDADrugAdverseEventTool)
    tool.return_fields_mapping = None
    rows = [{"term": "DIARRHOEA", "count": 7}, {"term": "NAUSEA", "count": 9}]
    assert tool._post_process(rows, reaction_filter="Diarrhea") == [
        {"term": "DIARRHOEA", "count": 7}
    ]


def test_case_report_search_has_a_timeout_and_names_the_spelling(monkeypatch):
    seen = {}

    def get(url, **kwargs):
        seen.update(kwargs, url=url)
        raise requests.exceptions.Timeout("slow")

    monkeypatch.setattr(requests, "get", get)
    tool = FDADrugAdverseEventDetailTool(
        {
            "name": "t",
            "parameter": {"properties": {"reactionmeddrapt": {"type": "string"}}},
            "fields": {"search_fields": {"reactionmeddrapt": [FIELD]}},
        }
    )
    result = tool.run({"reactionmeddrapt": "Diarrhea"})
    assert seen["timeout"] == 30
    assert result["status"] == "error"
