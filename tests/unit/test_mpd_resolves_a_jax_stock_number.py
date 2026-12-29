"""A JAX stock number had no tool that could resolve it.

MPD_get_phenotype_data is named for the Mouse Phenome Database but queries
ENCODE, and its description says so. Nothing in the catalogue reached
phenome.jax.org, so '000664' in a methods section could not be turned into
C57BL/6J or into MGI:3028467. MPD_get_strain_info does that.

The both-at-once case matters: live on 2026-12-29,
/api/straininfo?stocknum=000664&name=DBA/2J answers DBA/2J, stock 000671 --
MPD ignores the stock number and the caller gets a different strain from the
one the number names. The schema refuses the pair rather than guessing.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from jsonschema import Draft7Validator, ValidationError, validate

from tooluniverse.base_rest_tool import BaseRESTTool


_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "src/tooluniverse/data/mpd_tools.json"
)


def _config():
    configs = json.loads(_CONFIG_PATH.read_text())
    return next(c for c in configs if c["name"] == "MPD_get_strain_info")


def _straininfo():
    response = Mock()
    response.status_code = 200
    response.headers = {"Content-Type": "application/json"}
    body = {
        "jaxinfo": [
            {
                "avl_status": "Readily Available",
                "nomenclature": "C57BL/6J",
                "stocknum": "000664",
            }
        ],
        "mpdinfo": [
            {
                "aname": "C57BL/6J",
                "id": 7,
                "jaxavl": "Readily Available",
                "longname": "C57BL/6J",
                "mginum": "MGI:3028467",
                "nproj": 333,
                "nsnpproj": 11,
                "panelsym": None,
                "stocknum": "000664",
                "straintype": "IN",
                "vendor": "J",
            }
        ],
    }
    response.json.return_value = body
    response.text = json.dumps(body)
    return response


def test_a_stock_number_reaches_the_mpd_strain_endpoint():
    tool = BaseRESTTool(_config())
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", return_value=_straininfo()
    ) as request:
        result = tool.run({"stocknum": "000664"})

    assert request.call_args.args[2] == "https://phenome.jax.org/api/straininfo"
    assert request.call_args.kwargs["params"] == {"stocknum": "000664"}
    assert result["status"] == "success"
    assert result["data"]["jaxinfo"][0]["nomenclature"] == "C57BL/6J"
    assert result["data"]["mpdinfo"][0]["mginum"] == "MGI:3028467"


def test_a_strain_name_is_sent_as_the_name_parameter():
    tool = BaseRESTTool(_config())
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", return_value=_straininfo()
    ) as request:
        tool.run({"name": "C57BL/6J"})

    assert request.call_args.kwargs["params"] == {"name": "C57BL/6J"}


def test_a_name_and_a_stock_number_together_are_refused():
    schema = _config()["parameter"]
    Draft7Validator.check_schema(schema)
    validate({"name": "DBA/2J"}, schema)
    validate({"stocknum": "000664"}, schema)
    with pytest.raises(ValidationError):
        validate({"name": "DBA/2J", "stocknum": "000664"}, schema)
    with pytest.raises(ValidationError):
        validate({}, schema)


def test_the_declared_return_schema_matches_what_mpd_sends():
    branch = _config()["return_schema"]["oneOf"][0]
    Draft7Validator.check_schema(branch)
    validate(_straininfo().json.return_value, branch)
