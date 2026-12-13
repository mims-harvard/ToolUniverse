"""Regression guard: MonarchV3_get_associations must surface the evidence
codes and the human-readable qualifier labels its sibling already returns.

Both _get_associations (the generic association tool) and _mondo_get_phenotypes
read the same Monarch association rows. The sibling returned ``has_evidence``
(the ECO codes), the frequency label, the onset label and the sex label; the
generic handler returned the qualifier CURIE ids alone and dropped the
evidence entirely. So a disease-phenotype association fetched through the
generic tool arrived with:

  * no provenance -- measured live on MONDO:0007947 (Marfan), all 50 rows
    carry has_evidence (e.g. ['ECO:0006017']); the handler returned none;
  * an opaque frequency_qualifier='HP:0040284' and no 'Very rare' to read it
    by -- frequency_qualifier_label is filled on 33 of those 50 rows.

The gap between the two handlers over one endpoint is the finding.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.monarch_v3_tool import MonarchV3Tool

pytestmark = pytest.mark.unit

# One Monarch /association row in the shape the live API sends, with the
# evidence and the qualifier labels filled.
_ITEM = {
    "subject": "MONDO:0007947",
    "subject_label": "Marfan syndrome",
    "object": "HP:0032934",
    "object_label": "Spontaneous cerebrospinal fluid leak",
    "category": "biolink:DiseaseToPhenotypicFeatureAssociation",
    "predicate": "biolink:has_phenotype",
    "negated": False,
    "primary_knowledge_source": "infores:omim",
    "knowledge_level": "knowledge_assertion",
    "agent_type": "manual_agent",
    "publications": ["PMID:8530937"],
    "evidence_count": 2,
    "has_evidence": ["ECO:0006017"],
    "frequency_qualifier": "HP:0040284",
    "frequency_qualifier_label": "Very rare",
    "onset_qualifier": "HP:0011462",
    "onset_qualifier_label": "Young adult onset",
    "sex_qualifier": "PATO:0000384",
    "sex_qualifier_label": "male",
    "id": "uuid:8eacf2fc",
}


def _run():
    tool = MonarchV3Tool({"name": "m", "fields": {"endpoint": "associations"}})
    resp = MagicMock()
    resp.json.return_value = {"items": [_ITEM], "total": 1}
    resp.raise_for_status.return_value = None
    with patch(
        "tooluniverse.monarch_v3_tool.requests.get", return_value=resp
    ) as g:
        out = tool.run(
            {
                "subject": "MONDO:0007947",
                "category": "biolink:DiseaseToPhenotypicFeatureAssociation",
            }
        )
        g.assert_called()
    assert out["status"] == "success", out
    assert len(out["data"]) == 1
    return out["data"][0]


def test_evidence_codes_are_surfaced():
    row = _run()
    # The ECO provenance the sibling returns and this handler dropped.
    assert row["has_evidence"] == ["ECO:0006017"]


def test_qualifier_labels_are_surfaced():
    row = _run()
    # The CURIE id is not enough on its own; the label makes it readable.
    assert row["frequency_qualifier"] == "HP:0040284"
    assert row["frequency_qualifier_label"] == "Very rare"
    assert row["onset_qualifier_label"] == "Young adult onset"
    assert row["sex_qualifier_label"] == "male"
