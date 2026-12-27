"""Regression guard: ProteomicsDB meltome dropped the fit uncertainty + labels.

Each melting curve is fitted to a sigmoid whose three parameters (for
CURVE_TYPE_ID=2) are ``bottom`` (6), ``slope`` (7) and ``inflection`` (8) -- the
inflection point being the apparent Tm. The wrapper returned
``fitted_parameter_values`` as a bare list of numbers and dropped two things the
API sent on every parameter:

  * ``STD_ERROR`` -- the uncertainty on each value, including the Tm itself. A
    ligand-induced Tm shift smaller than its own error bar is not evidence of
    binding, so for a CETSA/TPP tool the Tm's std error is substance.
  * the ``CURVE_PARAMETER_ID`` label -- without it the three numbers are
    unidentifiable (which is the Tm? the slope? the plateau?).

Confirmed live against ProteomicsDB MAPK1 (PROTEIN_ID 1826): its first melting
curve has inflection 54.97 degC with STD_ERROR 0.683, which the shipped wrapper
never surfaced.

MEASURED guard: the fixture is the real fitted-parameter payload of that curve.
"""

import pytest

from tooluniverse.proteomicsdb_meltome_tool import (
    _apparent_tm,
    _apparent_tm_std_error,
    _labelled_fitted_parameters,
)

pytestmark = pytest.mark.unit

# Verbatim from the MAPK1 CURVE_TYPE_ID=2 curve, FittedParameters expanded.
_FITTED = [
    {"CURVE_PARAMETER_ID": 6, "VALUE": "0.0123945265786115", "STD_ERROR": "0"},
    {"CURVE_PARAMETER_ID": 7, "VALUE": "0.305598294597203", "STD_ERROR": "0"},
    {"CURVE_PARAMETER_ID": 8, "VALUE": "54.9739537757302", "STD_ERROR": "0.683200569292336"},
]


def test_tm_standard_error_is_surfaced():
    """The uncertainty on the Tm (inflection STD_ERROR) reaches the caller."""
    assert _apparent_tm_std_error(_FITTED) == pytest.approx(0.6832, abs=1e-3)


def test_apparent_tm_is_the_inflection_parameter():
    assert _apparent_tm(_FITTED) == pytest.approx(54.97, abs=1e-2)


def test_fitted_parameters_are_labelled_with_name_and_std_error():
    params = _labelled_fitted_parameters(_FITTED)
    by_name = {p["name"]: p for p in params}
    assert set(by_name) == {"bottom", "slope", "inflection"}
    assert by_name["inflection"]["value"] == pytest.approx(54.97, abs=1e-2)
    assert by_name["inflection"]["std_error"] == pytest.approx(0.6832, abs=1e-3)
    assert by_name["slope"]["parameter_id"] == 7


def test_full_curve_record_carries_the_new_fields():
    """Through the tool: a real MAPK1 curve record exposes labels + Tm error."""
    from unittest.mock import patch

    from tooluniverse.proteomicsdb_meltome_tool import (
        ProteomicsDBGetProteinMeltomeTool,
    )

    protein = [{"PROTEIN_ID": 1826, "GENE_NAME": "MAPK1", "UNIQUE_IDENTIFIER": "P28482",
                "PROTEIN_NAME": "MAPK1"}]
    curve = [{"CURVE_ID": 18998, "COD": "0.98", "P_VALUE": "1", "BIC": "-10",
              "SCOPE": "CETSA (Thermal profile)",
              "FittedParameters": {"results": _FITTED}}]

    def fake_get(path):
        return protein if "/Protein" in path else curve

    tool = ProteomicsDBGetProteinMeltomeTool({})
    with patch("tooluniverse.proteomicsdb_meltome_tool._odata_get", side_effect=fake_get):
        r = tool.run({"gene_symbol": "MAPK1"})

    c = r["data"]["curves"][0]
    assert c["apparent_tm_std_error"] == pytest.approx(0.6832, abs=1e-3)
    assert "fitted_parameters" in c
    assert any(p["name"] == "inflection" for p in c["fitted_parameters"])
