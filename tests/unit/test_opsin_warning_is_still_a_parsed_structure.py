"""OPSIN_name_to_structure threw away a structure whenever OPSIN said WARNING.

OPSIN answers with one of three statuses, and WARNING is a parse: the body
carries the SMILES/InChI/InChIKey plus a note about what OPSIN had to decide for
itself. The wrapper accepted only SUCCESS, so a WARNING came back as
``parsed: false`` with every structure field null -- confirmed live against
https://www.ebi.ac.uk/opsin/ws/dichloroethane.json, which answers HTTP 200,
``{"status": "WARNING", "message": "APPEARS_AMBIGUOUS: Connection of chloro to
eth", "smiles": "ClC(C)Cl", ...}``, and was reported as an unparseable name.
A genuinely unparseable name is a separate answer: HTTP 404, status FAILURE.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.opsin_tool import OPSINNameToStructureTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"

# Bodies as the EBI service sends them, trimmed of the "cml" field.
WARNING_BODY = {
    "status": "WARNING",
    "message": "APPEARS_AMBIGUOUS: Connection of chloro to eth",
    "inchi": "InChI=1/C2H4Cl2/c1-2(3)4/h2H,1H3",
    "stdinchi": "InChI=1S/C2H4Cl2/c1-2(3)4/h2H,1H3",
    "stdinchikey": "SCYULBFZEHDVBN-UHFFFAOYSA-N",
    "smiles": "ClC(C)Cl",
    "warnings": ["APPEARS_AMBIGUOUS"],
}
FAILURE_BODY = {
    "status": "FAILURE",
    "message": "zzzqqqnotachemical was uninterpretable due to the following "
    "section of the name: zzzqqqnotachemical",
}
SUCCESS_BODY = {
    "status": "SUCCESS",
    "stdinchi": "InChI=1S/C9H8O4/c1-6(10)13-8-5-3-2-4-7(8)9(11)12/h2-5H,1H3,(H,11,12)",
    "stdinchikey": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N",
    "smiles": "C(C)(=O)OC1=C(C(=O)O)C=CC=C1",
}


def _config():
    tools = json.loads((DATA / "opsin_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == "OPSIN_name_to_structure")


def _run(name, status_code, body):
    response = MagicMock(status_code=status_code)
    response.json.return_value = body
    tool = OPSINNameToStructureTool(_config())
    with patch("tooluniverse.opsin_tool.requests.get", return_value=response):
        return tool.run({"name": name})


def test_warning_keeps_the_structure_opsin_returned():
    result = _run("dichloroethane", 200, WARNING_BODY)
    assert result["data"]["parsed"] is True
    assert result["data"]["smiles"] == "ClC(C)Cl"
    assert result["data"]["inchi"] == "InChI=1S/C2H4Cl2/c1-2(3)4/h2H,1H3"
    assert result["data"]["inchikey"] == "SCYULBFZEHDVBN-UHFFFAOYSA-N"


def test_warning_is_carried_through_so_the_ambiguity_is_not_hidden():
    result = _run("dichloroethane", 200, WARNING_BODY)
    assert result["data"]["warnings"] == ["APPEARS_AMBIGUOUS"]
    assert result["metadata"]["warnings"] == ["APPEARS_AMBIGUOUS"]
    assert (
        result["metadata"]["note"] == "APPEARS_AMBIGUOUS: Connection of chloro to eth"
    )


def test_failure_is_still_a_different_answer_from_a_warning():
    result = _run("zzzqqqnotachemical", 404, FAILURE_BODY)
    assert result["data"]["parsed"] is False
    assert result["data"]["smiles"] is None
    assert result["metadata"]["parsed"] is False
    assert "warnings" not in result["data"]


def test_a_clean_parse_carries_no_warning():
    result = _run("2-acetoxybenzoic acid", 200, SUCCESS_BODY)
    assert result["data"]["parsed"] is True
    assert "warnings" not in result["data"]
    assert "warnings" not in result["metadata"]
    assert "note" not in result["metadata"]


def test_the_declared_schema_names_the_warnings_field():
    record = _config()["return_schema"]["oneOf"][0]
    assert "warnings" in record["properties"]
