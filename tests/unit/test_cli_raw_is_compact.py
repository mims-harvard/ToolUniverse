"""``tu ... --raw`` writes compact JSON, as its help says; the other outputs are unchanged."""

import json
from argparse import Namespace

import pytest

from tooluniverse.cli import _print_result

pytestmark = pytest.mark.unit

RESULT = {
    "status": "success",
    "data": [{"name": "α-synuclein, human: SNCA", "scores": [1, 2.5, None]}],
}


def _printed(capsys, result, **flags):
    _print_result(result, Namespace(**{"raw": False, "json": False, **flags}))
    return capsys.readouterr().out


@pytest.mark.parametrize("result", [RESULT, json.dumps(RESULT)])
def test_raw_has_no_spaces_between_the_parts(capsys, result):
    out = _printed(capsys, result, raw=True)

    assert out == (
        '{"status":"success","data":[{"name":"α-synuclein, human: SNCA",'
        '"scores":[1,2.5,null]}]}\n'
    )


@pytest.mark.parametrize("flags", [{"json": True}, {}])
def test_json_and_default_output_stay_indented(capsys, flags):
    out = _printed(capsys, RESULT, **flags)

    assert out == json.dumps(RESULT, indent=2, ensure_ascii=False) + "\n"
