"""A terminal-group NAME is not a terminal-group formula.

Pep-Calc parses N_term / C_term as chemistry, so the tool's own advice to
"use 'Ac' for N-terminal acetylation" asked for the element actinium.
Measured live 2026-12-28 for ACDW with C_term=NH2:

    N_term='Ac'     -> formula C21H27AcN6O6S, 718.1990 Da, nName null
    N_term='CH3CO'  -> formula C23H30N6O7S,   534.1897 Da, nName "Acetyl"

The first answer came back as a success, with a mass 184 Da out, for a
molecule containing actinium. The tool now translates the names chemists
write into the formulae Pep-Calc means by them, and refuses any answer whose
terminal group Pep-Calc did not recognise as a modification.
"""

from unittest.mock import patch

import pytest

from tooluniverse.pepcalc_tool import PepCalcTool

pytestmark = pytest.mark.unit

_ACETYL = {
    "seqString": "ACDW",
    "seqList": ["A", "C", "D", "W"],
    "seqLength": 4,
    "nString": "CH3CO",
    "cString": "NH2",
    "nName": "Acetyl",
    "cName": "Amide",
    "nModified": True,
    "cModified": True,
    "formula": "C23H30N6O7S",
    "molecularWeight": "534.1897",
    "molecularWeightAverage": "534.5880",
}
# What Pep-Calc really answers for N_term=Ac: actinium, and no group name.
_ACTINIUM = dict(
    _ACETYL,
    nString="Ac",
    nName=None,
    formula="C21H27AcN6O6S",
    molecularWeight="718.1990",
    molecularWeightAverage="718.5708",
)


def _tool():
    return PepCalcTool({"name": "PepCalc_peptide_properties", "fields": {}})


class _Resp:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload
        self.text = ""

    def json(self):
        return self._payload


def _run(arguments, core):
    def fake(_session, _method, url, **kwargs):
        if url.endswith("/peptide"):
            return _Resp(core)
        if url.endswith("/iso"):
            return _Resp({"pI": 3.8})
        return _Resp({"oxidized": 5500, "reduced": 5500})

    with patch("tooluniverse.pepcalc_tool.request_with_retry", side_effect=fake) as rq:
        result = _tool().run(arguments)
    sent = [c.kwargs["params"] for c in rq.call_args_list if "N_term" in c.kwargs["params"]]
    return result, sent[0]


def test_the_name_ac_is_sent_as_the_acetyl_formula():
    result, params = _run({"seq": "ACDW", "N_term": "Ac", "C_term": "NH2"}, _ACETYL)
    assert params["N_term"] == "CH3CO", "'Ac' went out as actinium"
    assert result["status"] == "success"
    assert result["data"]["formula"] == "C23H30N6O7S"
    assert result["data"]["nName"] == "Acetyl"
    assert result["metadata"]["group_names_resolved"] == {"N_term": "Ac -> CH3CO"}


def test_an_unrecognised_group_is_an_error_not_a_result():
    """A group Pep-Calc could only read as elements is refused."""
    result, _ = _run({"seq": "ACDW", "N_term": "Zz", "C_term": "NH2"}, _ACTINIUM)
    assert result["status"] == "error"
    assert "C21H27AcN6O6S" in result["error"]


def test_unmodified_termini_are_still_accepted():
    core = dict(_ACETYL, nString="H", nName="Unmodified", cString="OH", cName="Acid")
    result, params = _run({"seq": "ACDW"}, core)
    assert params == {"seq": "ACDW", "N_term": "H", "C_term": "OH"}
    assert result["status"] == "success"
    assert "group_names_resolved" not in result["metadata"]


@pytest.mark.parametrize("group", ["CH3CH2CO", "HCO", "C6H5CO"])
def test_a_formula_without_a_name_is_still_answered(group):
    """Pep-Calc names a few groups only; it counts the atoms of the others."""
    core = dict(_ACETYL, nString=group, nName=None, formula="C24H32N6O7S")
    result, _ = _run({"seq": "ACDW", "N_term": group, "C_term": "NH2"}, core)
    assert result["status"] == "success"
    assert group in result["metadata"]["note"]


def test_a_salt_is_a_group_and_a_bare_metal_is_not():
    core = dict(_ACETYL, nName="Unmodified", cString="ONa", cName=None)
    result, _ = _run({"seq": "ACDW", "C_term": "ONa"}, core)
    assert result["status"] == "success"
    result, _ = _run({"seq": "ACDW", "C_term": "Na"}, core)
    assert result["status"] == "error"
