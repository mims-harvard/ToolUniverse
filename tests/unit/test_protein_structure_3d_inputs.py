"""visualize_protein_structure_3d takes a PDB ID or file content; it used to require both."""

import json
from pathlib import Path

import pytest
from jsonschema import ValidationError, validate

pytestmark = pytest.mark.unit

CONFIG = json.loads(
    (
        Path(__file__).parents[2]
        / "src/tooluniverse/data/protein_structure_3d_tools.json"
    ).read_text()
)[0]


@pytest.mark.parametrize("arguments", [{"pdb_id": "1CRN"}, {"pdb_content": "ATOM"}])
def test_either_input_is_enough(arguments):
    validate(arguments, CONFIG["parameter"])


def test_a_wrong_type_is_still_refused():
    with pytest.raises(ValidationError):
        validate({"pdb_id": 1}, CONFIG["parameter"])
