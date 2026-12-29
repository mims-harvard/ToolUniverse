"""alphafold_get_prediction's sequence_checksum actually pins the sequence.

The parameter was forwarded to AlphaFold as a query string and AlphaFold does
nothing with it. Measured live against alphafold.ebi.ac.uk:
``/prediction/P69905`` returns the same model for the entry's own CRC64
(6077c452d1dc6151040b2b179e2294c7), for ``deadbeefdeadbeefdeadbeefdeadbeef``
and for a parameter name that does not exist -- all HTTP 200. A caller who
pinned a sequence version got whatever model AlphaFold currently holds, with
nothing saying the pin was ignored.

HTTP is mocked.
"""

import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.alphafold_tool import AlphaFoldRESTTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "alphafold_tools.json"
)

SERVED_CHECKSUM = "6077c452d1dc6151040b2b179e2294c7"
RECORD = {
    "entryId": "AF-P69905-F1",
    "uniprotAccession": "P69905",
    "sequenceChecksum": SERVED_CHECKSUM,
    "globalMetricValue": 98.06,
    "latestVersion": 6,
}


def _config() -> Dict[str, Any]:
    configs = {item["name"]: item for item in json.loads(CONFIG_PATH.read_text())}
    return configs["alphafold_get_prediction"]


def _ok() -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = [RECORD]
    response.text = "[]"
    return response


def _run(arguments: Dict[str, Any]):
    with patch("tooluniverse.alphafold_tool.requests.get", return_value=_ok()) as get:
        result = AlphaFoldRESTTool(_config()).run(arguments)
    return result, get.call_args[0][0]


def test_the_checksum_is_not_sent_to_a_service_that_ignores_it():
    _, url = _run({"qualifier": "P69905", "sequence_checksum": SERVED_CHECKSUM})
    assert "sequence_checksum" not in url


def test_a_matching_checksum_still_returns_the_model():
    result, _ = _run({"qualifier": "P69905", "sequence_checksum": SERVED_CHECKSUM})
    assert result["status"] == "success"
    assert result["data"] == [RECORD]
    assert result["metadata"]["sequence_checksum_filter"] == SERVED_CHECKSUM


def test_a_checksum_with_no_model_is_an_error_naming_what_is_held():
    result, _ = _run(
        {"qualifier": "P69905", "sequence_checksum": "deadbeefdeadbeefdeadbeefdeadbeef"}
    )
    assert result["status"] == "error"
    assert "deadbeefdeadbeefdeadbeefdeadbeef" in result["error"]
    assert SERVED_CHECKSUM in result["error"]
    assert result["served_sequence_checksums"] == [SERVED_CHECKSUM]


def test_no_checksum_leaves_the_answer_alone():
    result, _ = _run({"qualifier": "P69905"})
    assert result["status"] == "success"
    assert "sequence_checksum_filter" not in result["metadata"]


def test_the_description_does_not_promise_per_residue_plddt_values():
    """The /prediction payload carries a mean and band fractions, not per-residue
    scores; those are in the file at plddtDocUrl."""
    description = _config()["description"]
    assert "per-residue pLDDT values are NOT in this answer" in description
    assert "plddtDocUrl" in description
