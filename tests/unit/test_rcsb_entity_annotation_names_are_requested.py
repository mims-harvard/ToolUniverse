"""RCSBGraphQL polymer-entity annotations ask RCSB for the readable label.

The GraphQL selection requested only ``description`` for each
``rcsb_polymer_entity_annotation``. RCSB leaves that field null on these
records and puts the label in ``name``: measured live, all 27 GO / Pfam /
InterPro annotations of 4HHB_1 carry a name ("hemoglobin complex" for
GO:0005833, "Globin (Globin)" for PF00042) and none carries a description.
A tool whose own description promises "annotations, descriptions" therefore
answered with a list of bare accessions.

HTTP is mocked.
"""

from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.rcsb_graphql_tool import RCSBGraphQLTool

pytestmark = pytest.mark.unit


ANNOTATIONS = [
    {
        "annotation_id": "PF00042",
        "type": "Pfam",
        "name": "Globin (Globin)",
        "description": None,
        "provenance_source": "Pfam",
    },
    {
        "annotation_id": "GO:0005833",
        "type": "GO",
        "name": "hemoglobin complex",
        "description": None,
        "provenance_source": "UNIPROT",
    },
]


def _tool() -> RCSBGraphQLTool:
    return RCSBGraphQLTool(
        {
            "name": "RCSBGraphQL_get_polymer_entity",
            "fields": {"endpoint": "polymer_entity"},
        }
    )


def _response() -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "data": {
            "polymer_entities": [
                {
                    "rcsb_id": "4HHB_1",
                    "rcsb_polymer_entity": {"pdbx_description": "Hemoglobin alpha"},
                    "entity_poly": {
                        "pdbx_strand_id": "A,C",
                        "rcsb_entity_polymer_type": "Protein",
                        "type": "polypeptide(L)",
                        "pdbx_seq_one_letter_code_can": "VLSPADK",
                    },
                    "rcsb_polymer_entity_annotation": ANNOTATIONS,
                    "rcsb_entity_source_organism": [],
                }
            ]
        }
    }
    return response


def _run() -> Dict[str, Any]:
    with patch(
        "tooluniverse.rcsb_graphql_tool.requests.post", return_value=_response()
    ) as post:
        result = _tool().run({"entity_ids": "4HHB_1"})
    body = post.call_args.kwargs["json"]["query"]
    return result, body


def test_graphql_selection_asks_for_the_annotation_name():
    _, body = _run()
    selection = body.split("rcsb_polymer_entity_annotation", 1)[1]
    selection = selection.split("}", 1)[0]
    assert "name" in selection.split()


def test_annotation_label_reaches_the_caller():
    result, _ = _run()
    assert result["status"] == "success"
    annotations = result["data"][0]["annotations"]
    labels = {item["id"]: item.get("name") for item in annotations}
    assert labels == {
        "PF00042": "Globin (Globin)",
        "GO:0005833": "hemoglobin complex",
    }
    assert all(item.get("provenance_source") for item in annotations)
