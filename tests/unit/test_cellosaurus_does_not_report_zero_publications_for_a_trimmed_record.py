"""A trimmed Cellosaurus request said the cell line had no publications.

``publication_count`` was computed from ``cell_line_data["reference-list"]``.
A ``fields`` selection without a reference tag removes that key from the
service's reply, so the answer stated, as a fact about the cell line:

    {"accession": "CVCL_0030", "format": "json", "fields": ["id", "ac"]}
    -> {"success": true, ..., "publications": [],
        "publication_count": 0, "publications_truncated": false}

HeLa carries 83 references -- the same call with ``fields: ["id","ac","ref"]``
returns all 83 resolved. The caller's own field selection was reported back as
a property of the record, and ``publications_truncated: false`` asserted the
zero was complete. The return schema even names the right number
("83 for CVCL_0030"), so nothing in the answer hinted that the count was an
artefact of the request.

The count is now ``None`` with ``publications_requested: false`` when no
reference tag was asked for, and unchanged otherwise.

On current origin/main ``test_a_record_without_reference_fields_states_no_count``
fails: the answer carries ``publication_count == 0``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.cellosaurus_tool import CellosaurusGetCellLineInfoTool

pytestmark = pytest.mark.unit


def _tool():
    return CellosaurusGetCellLineInfoTool(
        {
            "name": "cellosaurus_get_cell_line_info",
            "type": "CellosaurusGetCellLineInfoTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _response(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


# What the service sends for fields=id,ac: no reference-list at all.
TRIMMED = {
    "Cellosaurus": {
        "cell-line-list": [
            {
                "accession-list": [{"type": "primary", "value": "CVCL_0030"}],
                "name-list": [{"type": "identifier", "value": "HeLa"}],
            }
        ]
    }
}

# What it sends when a reference tag is asked for (two references, shortened).
WITH_REFERENCES = {
    "Cellosaurus": {
        "cell-line-list": [
            {
                "accession-list": [{"type": "primary", "value": "CVCL_0030"}],
                "reference-list": [
                    {"resource-internal-ref": "PubMed=1234567"},
                    {"resource-internal-ref": "PubMed=7654321"},
                ],
            }
        ],
        "publication-list": [],
    }
}


def test_a_record_without_reference_fields_states_no_count():
    with patch(
        "tooluniverse.cellosaurus_tool.requests.get", return_value=_response(TRIMMED)
    ):
        result = _tool().run(
            {"accession": "CVCL_0030", "format": "json", "fields": ["id", "ac"]}
        )

    assert result["success"] is True
    assert result["publication_count"] is None
    assert result["publications_requested"] is False
    # Nothing may assert that the empty list is the whole truth.
    assert result.get("publications_truncated") is None


def test_a_record_with_reference_fields_still_counts_them():
    with patch(
        "tooluniverse.cellosaurus_tool.requests.get",
        return_value=_response(WITH_REFERENCES),
    ):
        result = _tool().run(
            {"accession": "CVCL_0030", "format": "json", "fields": ["id", "ac", "ref"]}
        )

    assert result["publication_count"] == 2
    assert result["publications_requested"] is True


def test_a_full_record_request_counts_references_as_before():
    with patch(
        "tooluniverse.cellosaurus_tool.requests.get",
        return_value=_response(WITH_REFERENCES),
    ):
        result = _tool().run({"accession": "CVCL_0030", "format": "json"})

    assert result["publication_count"] == 2
    assert result["publications_requested"] is True
