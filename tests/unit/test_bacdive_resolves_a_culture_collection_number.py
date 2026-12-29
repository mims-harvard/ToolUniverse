"""BacDive_get_strain confused catalogue numbers with BacDive IDs.

A BacDive strain ID and a culture collection number are different numbering
systems over the same strains, and only the collection number is what a
methods section cites or a freezer box carries. Measured live 2026-12-29:

    /fetch/962   -> Bacillus subtilis, DSM-Number 1088
    /fetch/1088  -> Sutcliffiella cohnii, DSM-Number 6356

So a caller holding "DSM 1088" who passed ``bacdive_id=1088`` was answered,
as a success, with a different organism -- and a caller who passed the number
as written got nothing at all:

    {"bacdive_id": "DSM 1088"}  -> "No BacDive strain with ID 'DSM 1088'."
    {"bacdive_id": "ATCC 6051"} -> "No BacDive strain with ID 'ATCC 6051'."

BacDive resolves collection numbers itself at ``/culturecollectionno/``, and
the tool now uses it: 'DSM 1088' -> 962 (Bacillus subtilis), 'ATCC 6051' and
'JCM 1465' -> 1172 (also Bacillus subtilis). A bare number is still read as a
BacDive ID, which is what the parameter has always meant.

Two details the endpoint forces and the tests pin:
  * it wants 'PREFIX NUMBER' with a space -- 'DSM1088' returns an empty result
    where 'DSM 1088' returns 962 -- so the input is normalised;
  * it answers HTTP 200 with ``"results": []`` for a number it does not hold,
    which must be an error and not a successful lookup of nothing.

On current origin/main every test below fails: the wrapper sends the text
straight to ``/fetch/`` and there is no ``/culturecollectionno/`` request.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.bacdive_tool import BacDiveTool

pytestmark = pytest.mark.unit


def _tool():
    return BacDiveTool(
        {
            "name": "BacDive_get_strain",
            "type": "BacDiveTool",
            "fields": {"operation": "get_strain"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _response(payload, status_code=200):
    response = MagicMock(status_code=status_code)
    response.json.return_value = payload
    return response


# The live /culturecollectionno/DSM 1088 answer.
_RESOLVED = {"count": 1, "next": None, "previous": None, "results": [962]}
_NOT_HELD = {"count": 0, "next": None, "previous": None, "results": []}

# A shortened /fetch/962 record.
_STRAIN_962 = {
    "results": {
        "962": {
            "General": {"BacDive-ID": 962, "DSM-Number": 1088},
            "Name and taxonomic classification": {
                "genus": "Bacillus",
                "species": "Bacillus subtilis",
            },
            "Morphology": {},
            "Culture and growth conditions": {},
        }
    }
}


def test_a_dsm_number_resolves_to_the_strain_it_names():
    with patch(
        "tooluniverse.bacdive_tool.requests.get",
        side_effect=[_response(_RESOLVED), _response(_STRAIN_962)],
    ) as get:
        result = _tool().run({"bacdive_id": "DSM 1088"})

    assert result["status"] == "success"
    assert result["data"]["bacdive_id"] == 962
    assert result["data"]["species"] == "Bacillus subtilis"
    assert result["metadata"]["resolved_from_collection_number"] == "DSM 1088"
    # First the resolution, then the fetch of the id it named.
    first_url, second_url = get.call_args_list[0][0][0], get.call_args_list[1][0][0]
    assert first_url.endswith("/culturecollectionno/DSM 1088")
    assert second_url.endswith("/fetch/962")


def test_a_collection_number_without_a_space_is_normalised():
    with patch(
        "tooluniverse.bacdive_tool.requests.get",
        side_effect=[_response(_RESOLVED), _response(_STRAIN_962)],
    ) as get:
        _tool().run({"bacdive_id": "dsm1088"})

    assert get.call_args_list[0][0][0].endswith("/culturecollectionno/DSM 1088")


def test_a_bare_number_is_still_a_bacdive_id():
    with patch(
        "tooluniverse.bacdive_tool.requests.get", return_value=_response(_STRAIN_962)
    ) as get:
        result = _tool().run({"bacdive_id": 962})

    assert get.call_count == 1
    assert get.call_args_list[0][0][0].endswith("/fetch/962")
    assert result["metadata"]["resolved_from_collection_number"] is None


def test_a_collection_number_bacdive_does_not_hold_is_an_error():
    with patch(
        "tooluniverse.bacdive_tool.requests.get", return_value=_response(_NOT_HELD)
    ) as get:
        result = _tool().run({"bacdive_id": "DSM 999999"})

    assert result["status"] == "error"
    assert "collection number 'DSM 999999'" in result["error"]
    # The 200-with-no-results came from the resolver, not from /fetch/.
    assert get.call_args_list[0][0][0].endswith("/culturecollectionno/DSM 999999")
    assert get.call_count == 1


def test_an_ambiguous_collection_number_is_not_silently_narrowed_to_one():
    with patch(
        "tooluniverse.bacdive_tool.requests.get",
        return_value=_response({"count": 2, "results": [962, 1172]}),
    ):
        result = _tool().run({"bacdive_id": "DSM 1088"})

    assert result["status"] == "error"
    assert "962" in result["error"] and "1172" in result["error"]


def test_text_that_is_no_identifier_at_all_is_refused_without_a_request():
    with patch("tooluniverse.bacdive_tool.requests.get") as get:
        result = _tool().run({"bacdive_id": "Bacillus subtilis"})
    assert result["status"] == "error"
    get.assert_not_called()
