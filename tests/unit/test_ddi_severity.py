"""The drug-interaction skill reads the sources, and only the sources.

Two faults these tests hold shut:

* DrugBank's ``interacting_drugs`` is a 25-entry window in raw database order.
  Reading that window and concluding "not listed" told a user that sildenafil
  and nitroglycerin do not interact, when DrugBank holds 1,193 interactions for
  sildenafil and names nitroglycerin among them.
* The severity used to come from a score built out of article and adverse-event
  counts, which made omeprazole with vitamin C a MODERATE interaction that "may
  be used with monitoring". It now comes from what a source states.

The answers below were recorded from the live tools.
"""

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = (
    REPO_ROOT / "skills" / "tooluniverse-drug-drug-interaction" / "ddi_severity.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("ddi_severity", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ddi = _load()


# A recorded answer for query="sildenafil", nested_contains="nitroglycerin".
SILDENAFIL_ASKED_FOR_NITROGLYCERIN = {
    "status": "success",
    "data": {
        "query": "sildenafil",
        "total_matches": 1,
        "results": [
            {
                "drug_name": "Sildenafil",
                "drugbank_id": "DB00203",
                "interacting_drugs": [
                    {
                        "id": "DB00727",
                        "name": "Nitroglycerin",
                        "description": (
                            "The risk or severity of hypotension can be increased "
                            "when Nitroglycerin is combined with Sildenafil."
                        ),
                    }
                ],
                "interacting_drugs_total_count": 1193,
                "interacting_drugs_shown_count": 1,
                "interacting_drugs_truncated": False,
            }
        ],
    },
}

# The same record without nested_contains: the first entries of 1,193, in raw
# database order. Nitroglycerin is not among them.
SILDENAFIL_FIRST_WINDOW = {
    "status": "success",
    "data": {
        "results": [
            {
                "drug_name": "Sildenafil",
                "interacting_drugs": [
                    {"id": "DB00006", "name": "Bivalirudin", "description": "..."},
                    {"id": "DB00007", "name": "Leuprolide", "description": "..."},
                ],
                "interacting_drugs_total_count": 1193,
                "interacting_drugs_shown_count": 25,
                "interacting_drugs_truncated": True,
            }
        ]
    },
}

# FDA_get_contraindications_by_drug_name(drug_name="sildenafil").
SILDENAFIL_CONTRAINDICATIONS = {
    "meta": {"total": 309},
    "results": [
        {
            "openfda.brand_name": ["SILDENAFIL CITRATE"],
            "contraindications": [
                "4 CONTRAINDICATIONS Administration of sildenafil tablets to "
                "patients using nitric oxide donors, such as organic nitrates or "
                "organic nitrites in any form, is contraindicated. Sildenafil "
                "tablets was shown to potentiate the hypotensive effects of "
                "nitrates."
            ],
        }
    ],
}

EMPTY_LABEL = {"meta": {"total": 0}, "results": []}


def test_the_window_is_not_the_list():
    """Without nested_contains the partner is simply not in the answer."""
    terms = ddi.partner_terms("nitroglycerin")
    matched, note = ddi.drugbank_matches(SILDENAFIL_FIRST_WINDOW, terms)
    assert matched == []
    # and the answer says so: 25 shown of 1,193, cut.
    assert note["truncated"] is True
    assert note["total_interactions"] == 1193
    assert note["shown"] == 25


def test_asking_for_the_partner_finds_the_pair():
    terms = ddi.partner_terms("nitroglycerin")
    matched, note = ddi.drugbank_matches(SILDENAFIL_ASKED_FOR_NITROGLYCERIN, terms)
    assert [entry["id"] for entry in matched] == ["DB00727"]
    assert note["truncated"] is False


def test_a_class_statement_in_a_label_is_found():
    """The label writes "nitric oxide donors", never "nitroglycerin"."""
    terms = ddi.partner_terms("nitroglycerin")
    hits = ddi.label_mentions(SILDENAFIL_CONTRAINDICATIONS, "contraindications", terms)
    assert hits, "the nitrate class wording must match"
    assert "nitric oxide donors" in hits[0]["sentence"]


def test_the_partner_name_alone_would_miss_the_class_statement():
    hits = ddi.label_mentions(
        SILDENAFIL_CONTRAINDICATIONS, "contraindications", ["nitroglycerin"]
    )
    assert hits == []


def test_sildenafil_with_nitroglycerin_is_contraindicated():
    terms = ddi.partner_terms("nitroglycerin")
    entries, _ = ddi.drugbank_matches(SILDENAFIL_ASKED_FOR_NITROGLYCERIN, terms)
    contraindications = [
        {"drug": "sildenafil", **hit}
        for hit in ddi.label_mentions(
            SILDENAFIL_CONTRAINDICATIONS, "contraindications", terms
        )
    ]
    finding = ddi.classify(
        "sildenafil",
        "nitroglycerin",
        drugbank_entries=entries,
        contraindications=contraindications,
    )
    assert finding["verdict"] == ddi.CONTRAINDICATED
    assert finding["severity_stated"] is True
    # The verdict quotes the label and names it.
    sentence = ddi.verdict_sentence(finding)
    assert "Contraindicated by a label" in sentence
    assert "nitric oxide donors" in sentence
    assert "Contraindications" in finding["statements"][0]["source"]


def test_silence_is_not_a_middling_severity():
    """Omeprazole with vitamin C: no source says anything about the pair."""
    finding = ddi.classify("omeprazole", "ascorbic acid")
    assert finding["verdict"] == ddi.NOT_STATED
    assert finding["statements"] == []
    sentence = ddi.verdict_sentence(finding)
    assert "Severity not stated by the sources" in sentence
    assert "not a finding of safety" in sentence
    # and nothing in the verdict invites the combination
    assert "may be used" not in sentence.lower()
    assert "monitor" not in sentence.lower()


def test_counts_cannot_raise_a_verdict():
    """classify is not given the counts at all; this is that contract."""
    with pytest.raises(TypeError):
        ddi.classify(
            "omeprazole",
            "ascorbic acid",
            literature_count=5000,
            faers_reports=10000,
        )


def test_a_mention_without_a_severity_is_reported_as_such():
    label = {
        "results": [
            {
                "openfda.brand_name": ["EXAMPLE"],
                "drug_interactions": [
                    "Drug Interactions Example was studied with metformin."
                ],
            }
        ]
    }
    hits = [
        {"drug": "example", **hit}
        for hit in ddi.label_mentions(label, "drug_interactions", ["metformin"])
    ]
    finding = ddi.classify("example", "metformin", label_interactions=hits)
    assert finding["verdict"] == ddi.DOCUMENTED
    assert finding["severity_stated"] is False


def test_a_boxed_warning_outranks_an_interaction_section():
    boxed = [{"drug": "phenelzine", "sentence": "Fatal reactions have occurred."}]
    interactions = [{"drug": "phenelzine", "sentence": "Do not combine."}]
    finding = ddi.classify(
        "phenelzine",
        "sumatriptan",
        boxed_warnings=boxed,
        label_interactions=interactions,
    )
    assert finding["verdict"] == ddi.BOXED_WARNING


def test_empty_labels_contribute_nothing():
    assert ddi.label_mentions(EMPTY_LABEL, "contraindications", ["anything"]) == []


def test_brand_names_reach_the_ingredient():
    """RxNorm answers for Viagra carry dose forms; the first word is usable."""
    terms = ddi.partner_terms(
        "Viagra", ["Viagra 100 MG Oral Tablet", "sildenafil citrate 100 MG"]
    )
    assert "viagra" in terms
    assert "sildenafil" in terms  # from the first word of the second synonym
    assert "pde5 inhibitor" in terms  # and its class
