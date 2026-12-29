"""Two cell-line lookups answered a wrong-namespace id with a crash or a blank.

``api.cellmodelpassports.sanger.ac.uk/models/{id}`` answers HTTP 200 with
``{"data": null}`` for an id it does not hold -- it never sends 404. Both
wrappers read that with ``body.get("data", {})``, whose default can never
apply because the key is present with the value ``null``:

    DepMap_get_cell_line(model_id="ACH-000001")
      -> {"status": "error",
          "error": "Unexpected error: 'NoneType' object has no attribute 'get'"}
    DepMap_get_cell_line(model_id="SIDM99999999")      -> the same
    CellModelPassports_get_sample_annotation(model_id="ACH-000001")
      -> {"status": "success",
          "data": {"model_id": null, "model_names": [], "tissue": null,
                   "cancer_type": null, "sample": {}, "patient": {}}}

The first is a Python error message where the tool's own return schema promises
``data: null`` plus a reason ("Without it an empty result and a failed lookup
are the same answer"), and it is indistinguishable from this host's frequent
stalls. The second is worse: a success whose every field is null and whose
``model_id`` is echoed back as ``null``, so an agent that asked for a model's
TNM stage reads "the annotation is blank" instead of "no such model". Both ids
are the ordinary mistake here -- ACH- is DepMap's namespace, SIDM is Sanger's,
and the DepMap-branded tool takes the Sanger one.

``CellModelPassports_get_model_datafiles``, in the same file, already answered
``{"data": null, "message": "Model not found: ACH-000001"}``, so the two
siblings disagreed about the same input.

Also pinned here: the datafile rows carry ``used for annotation`` with spaces
on some files -- HeLa (SIDM00846) file 7857 does -- and the wrapper read only
the underscored spelling, reporting null for a row that records a value.

On current origin/main the first test fails with the ``NoneType`` message, the
second with ``status == "success"`` and a null-filled record, and the last with
``used_for_annotation is None``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.cell_model_passports_tool import CellModelPassportsTool
from tooluniverse.depmap_tool import DepMapTool

pytestmark = pytest.mark.unit

# What the service sends for an id it does not hold.
_NO_SUCH_MODEL = {"data": None}


def _response(payload, status_code=200):
    response = MagicMock(status_code=status_code)
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _depmap(operation):
    return DepMapTool(
        {
            "name": f"DepMap_{operation}",
            "type": "DepMapTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _passports(operation):
    return CellModelPassportsTool(
        {
            "name": f"CellModelPassports_{operation}",
            "type": "CellModelPassportsTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def test_depmap_reports_an_unknown_model_id_as_not_found():
    with patch(
        "tooluniverse.depmap_tool.requests.get",
        return_value=_response(_NO_SUCH_MODEL),
    ):
        result = _depmap("get_cell_line").run({"model_id": "ACH-000001"})

    assert result["status"] == "success"
    assert result["data"] is None
    assert "ACH-000001" in result["message"]
    assert "NoneType" not in result["message"]
    # The caller is told which namespace this tool actually takes.
    assert "SIDM" in result["message"]


def test_passports_reports_an_unknown_model_id_as_not_found():
    with patch(
        "tooluniverse.cell_model_passports_tool.requests.get",
        return_value=_response(_NO_SUCH_MODEL),
    ):
        result = _passports("get_sample_annotation").run({"model_id": "ACH-000001"})

    assert result["data"] is None
    assert "ACH-000001" in result["message"]
    # Not a record of nulls presented as the model's annotation.
    assert not isinstance(result["data"], dict)


def test_a_real_model_is_still_returned_whole():
    payload = {
        "data": {
            "id": "SIDM00846",
            "attributes": {"names": ["HeLa"], "model_type": "Cell Line"},
        },
        "included": [],
    }
    with patch(
        "tooluniverse.cell_model_passports_tool.requests.get",
        return_value=_response(payload),
    ):
        result = _passports("get_sample_annotation").run({"model_id": "SIDM00846"})

    assert result["status"] == "success"
    assert result["data"]["model_id"] == "SIDM00846"
    assert result["data"]["model_names"] == ["HeLa"]


def test_a_datafile_row_that_spells_the_key_with_spaces_is_not_dropped():
    payload = {
        "data": [
            {
                "id": 7857,
                "attributes": {
                    "category": "dataset",
                    "meta": {
                        "data_type": "RNASeq",
                        "level": "raw",
                        "used for annotation": "0",
                    },
                },
            },
            {
                "id": 67509,
                "attributes": {
                    "category": "dataset",
                    "meta": {"data_type": "RNASeq", "used_for_annotation": "1"},
                },
            },
        ]
    }
    with patch(
        "tooluniverse.cell_model_passports_tool.requests.get",
        return_value=_response(payload),
    ):
        result = _passports("get_model_datafiles").run({"model_id": "SIDM00846"})

    values = {f["file_id"]: f["used_for_annotation"] for f in result["data"]["files"]}
    assert values == {7857: "0", 67509: "1"}
