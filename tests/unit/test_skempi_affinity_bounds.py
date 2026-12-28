"""A bound on an affinity is not a measurement of it.

SKEMPI 2.0 keeps the affinity twice: ``Affinity_mut (M)`` as the source
recorded it and ``Affinity_mut_parsed`` as a bare number. The tool read only
the parsed column, so a limit lost the limit. Counted over the 7,085 rows of
the 2026-12-28 download: 129 mutant lower bounds (">"), 30 mutant upper
bounds, 1 approximate, 41 wild-type upper bounds, and 285 rows whose affinity
is "n.b" (no binding detected) or "unf" rather than a number.

The reported case, 1JCK NB23A, is both at once: one of its two measurements
records "n.b" and the other ">1.5E-04", and both arrived as exact values --
the second as kd_mutant_M 0.00015 with ddG 2.077, where the experiment only
showed ddG > 2.077.
"""

import pytest

from tooluniverse.skempi_tool import SKEMPITool, _parse_row

pytestmark = pytest.mark.unit

# Verbatim SKEMPI rows, keyed by the real CSV headers.
_BOUND = {
    "#Pdb": "1JCK_A_B",
    "Mutation(s)_PDB": "NB23A",
    "Mutation(s)_cleaned": "NB23A",
    "iMutation_Location(s)": "COR",
    "Affinity_mut (M)": ">1.5E-04",
    "Affinity_mut_parsed": "1.5E-04",
    "Affinity_wt (M)": "4.5E-06",
    "Affinity_wt_parsed": "4.5E-06",
    "Protein 1": "Beta-chain of 14.3.d",
    "Protein 2": "Staphylococcal enterotoxin C3",
    "Temperature": "298",
    "Method": "SE",
    "Reference": "9500785",
}
_NO_BINDING = dict(
    _BOUND, **{"Affinity_mut (M)": "n.b", "Affinity_mut_parsed": "", "Method": "SPR"}
)
_EXACT = {
    "#Pdb": "1CSE_E_I",
    "Mutation(s)_cleaned": "LI38G",
    "Mutation(s)_PDB": "LI45G",
    "Affinity_mut (M)": "5.26E-11",
    "Affinity_mut_parsed": "5.26E-11",
    "Affinity_wt (M)": "1.12E-12",
    "Affinity_wt_parsed": "1.12E-12",
    "Temperature": "294",
    "Method": "IASP",
}


def test_a_lower_bound_is_not_an_exact_affinity():
    row = _parse_row(_BOUND)
    assert row["kd_mutant_reported"] == ">1.5E-04"
    assert row["kd_mutant_qualifier"] == ">"


def test_a_bounded_affinity_gives_a_bounded_ddg_not_a_value():
    row = _parse_row(_BOUND)
    assert row["ddg_kcal_per_mol"] is None, "a bound was reported as a measured ddG"
    assert row["ddg_qualifier"] == ">"
    assert row["ddg_bound_kcal_per_mol"] == pytest.approx(2.077, abs=0.001)


def test_no_detectable_binding_is_reported_as_such():
    row = _parse_row(_NO_BINDING)
    assert row["no_binding_detected"] is True
    assert row["kd_mutant_reported"] == "n.b"
    assert row["kd_mutant_M"] is None


def test_an_exact_measurement_is_unchanged():
    row = _parse_row(_EXACT)
    assert row["kd_mutant_qualifier"] is None
    assert row["ddg_qualifier"] is None
    assert row["ddg_bound_kcal_per_mol"] is None
    assert row["ddg_kcal_per_mol"] == pytest.approx(2.249, abs=0.01)


def test_a_bound_on_the_wild_type_bounds_ddg_the_other_way():
    row = _parse_row(
        dict(_EXACT, **{"Affinity_wt (M)": "<1.12E-12", "Affinity_wt_parsed": "1.12E-12"})
    )
    assert row["ddg_qualifier"] == ">"
    assert row["ddg_kcal_per_mol"] is None


def test_bounds_stay_out_of_the_ddg_summary():
    """A mean, a minimum and the destabilizing counts use exact values only."""
    rows = [_parse_row(_EXACT), _parse_row(_BOUND), _parse_row(_NO_BINDING)]
    summary = SKEMPITool._summarize(rows)
    assert summary["measurements_with_ddg"] == 1
    assert summary["ddg_mean"] == pytest.approx(2.249, abs=0.01)
    assert summary["destabilizing_count"] == 1
    assert summary["measurements_with_bounded_ddg"] == 1
    assert summary["measurements_with_no_detectable_binding"] == 1


def test_an_error_page_is_not_a_dataset_with_no_measurements():
    """An HTML page parses as a CSV, and every complex then looks unmeasured."""
    from unittest.mock import Mock, patch

    page = Mock()
    page.text = "<html><body>502 Bad Gateway</body></html>"
    page.raise_for_status.return_value = None
    SKEMPITool._cache = None
    try:
        with patch("tooluniverse.skempi_tool.requests.get", return_value=page):
            result = SKEMPITool(
                {"name": "SKEMPI_search_by_structure", "fields": {}}
            ).run({"pdb_id": "1CSE"})
    finally:
        SKEMPITool._cache = None
    assert result["status"] == "error"
    assert "#Pdb" in result["error"]


def test_limits_on_both_sides_that_cancel_give_no_ddg_at_all():
    row = _parse_row(
        dict(
            _EXACT,
            **{"Affinity_wt (M)": "<1.12E-12", "Affinity_mut (M)": "<5.26E-11"},
        )
    )
    assert row["ddg_qualifier"] == "undetermined"
    assert row["ddg_kcal_per_mol"] is None
    assert row["ddg_bound_kcal_per_mol"] is None
    summary = SKEMPITool._summarize([row])
    assert summary["measurements_with_ddg"] == 0
    assert summary["measurements_with_undetermined_ddg"] == 1
