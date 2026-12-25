"""Offline checks on the locally computed statistics and chemistry calculators.

Every case here fails on the code these tools had before: a Michaelis-Menten fit
that could not express a large Km, a formula parser that weighed unknown
elements as zero and ignored parentheses, Welch degrees of freedom rounded to an
integer, answers rounded to decimal places so that small-magnitude values became
0.0, a Wilson-Hilferty chi-square tail, and a normal approximation standing in
for Student's t.
"""

import math

import pytest

from tooluniverse.decoupler_ulm_tool import DecouplerULMTool
from tooluniverse.degrees_of_unsaturation_tool import DegreesOfUnsaturationTool
from tooluniverse.formula_parser import FormulaError, molar_mass, parse_formula
from tooluniverse.meta_analysis_tool import MetaAnalysisTool, _chi2_sf
from tooluniverse.popgen_tool import PopGenTool
from tooluniverse.scientific_calculator_tools import ScientificCalculatorTool

pytestmark = pytest.mark.unit

CALC = ScientificCalculatorTool({"parameter": {}})
DOU = DegreesOfUnsaturationTool({"parameter": {}})
META = MetaAnalysisTool({"parameter": {}})
POPGEN = PopGenTool({"parameter": {}})
ULM = DecouplerULMTool({})


def _mm(s, vmax, km):
    return vmax * s / (km + s)


def _kinetics(substrate, velocity):
    return CALC.run(
        {
            "operation": "michaelis_menten",
            "substrate_concs": list(substrate),
            "velocities": list(velocity),
        }
    )["data"]


def test_michaelis_menten_recovers_km_above_the_substrate_range():
    """Km = 2 x max(S) used to come back as 77 with Vmax 55 (true 200 / 100)."""
    substrate = [10.0 * i for i in range(1, 11)]
    data = _kinetics(substrate, [_mm(s, 100.0, 200.0) for s in substrate])
    assert data["Vmax"] == pytest.approx(100.0, rel=1e-3)
    assert data["Km"] == pytest.approx(200.0, rel=1e-3)
    assert data["nonlinear_fit"]["R2"] == pytest.approx(1.0, abs=1e-6)


def test_michaelis_menten_exact_on_noiseless_data_across_scales():
    for vmax, km, smax in [(2.0, 5.0, 2.0), (100.0, 10.0, 1000.0), (0.5, 0.02, 0.1)]:
        substrate = [smax * i / 8.0 for i in range(1, 9)]
        data = _kinetics(substrate, [_mm(s, vmax, km) for s in substrate])
        assert data["Vmax"] == pytest.approx(vmax, rel=1e-3), (vmax, km, smax)
        assert data["Km"] == pytest.approx(km, rel=1e-3), (vmax, km, smax)


def test_michaelis_menten_keeps_molar_concentrations():
    """Substrate in mol/L returned Vmax 0.0, Km 0.0 and zero velocities."""
    substrate = [1e-8, 2e-8, 5e-8, 1e-7, 2e-7]
    data = _kinetics(substrate, [_mm(s, 1e-5, 5e-8) for s in substrate])
    assert data["Km"] > 0 and data["Vmax"] > 0
    assert data["Km"] == pytest.approx(5e-8, rel=1e-3)
    assert all(v > 0 for v in data["predicted_velocities"])


def test_michaelis_menten_says_when_km_is_not_identifiable():
    substrate = [0.1 * i for i in range(1, 9)]
    data = _kinetics(substrate, [_mm(s, 100.0, 500.0) for s in substrate])
    assert data["notes"] and "not separately identifiable" in data["notes"][0]


def test_formula_molar_mass_covers_the_periodic_table():
    """NaCl weighed 35.45 g/mol because sodium was not in the mass table."""
    data = CALC.run({"operation": "analyze_formula", "formula": "NaCl"})["data"]
    assert data["molar_mass"] == pytest.approx(58.44, abs=0.01)
    assert data["elemental_composition"]["Na"] == pytest.approx(39.34, abs=0.05)
    cuso4 = CALC.run({"operation": "analyze_formula", "formula": "CuSO4"})["data"]
    assert cuso4["molar_mass"] == pytest.approx(159.6, abs=0.1)


def test_formula_parentheses_and_hydrates():
    assert parse_formula("Ca(OH)2") == {"Ca": 1.0, "O": 2.0, "H": 2.0}
    assert parse_formula("Fe2(SO4)3") == {"Fe": 2.0, "S": 3.0, "O": 12.0}
    assert parse_formula("K4[Fe(CN)6]") == {"K": 4.0, "Fe": 1.0, "C": 6.0, "N": 6.0}
    assert parse_formula("CuSO4.5H2O")["H"] == 10.0
    assert molar_mass(parse_formula("(NH4)2SO4")) == pytest.approx(132.14, abs=0.02)
    data = CALC.run({"operation": "analyze_formula", "formula": "Ca(OH)2"})["data"]
    assert data["atoms"] == {"Ca": 1, "O": 2, "H": 2}
    assert data["molar_mass"] == pytest.approx(74.09, abs=0.02)


def test_unknown_element_is_refused_not_weighed_as_zero():
    with pytest.raises(FormulaError):
        parse_formula("Xx3")
    for bad in ("Ca(OH", "C6H6)"):
        with pytest.raises(FormulaError):
            parse_formula(bad)
    out = CALC.run({"operation": "analyze_formula", "formula": "Xx3"})
    assert out["status"] == "error"
    assert "Xx" in out["error"]


def test_degrees_of_unsaturation_reads_parentheses_and_half_integers():
    data = DOU.run({"operation": "calculate", "formula": "C6H5C(CH3)3"})
    assert data["status"] == "success"
    # tert-butylbenzene C10H14: 4 degrees. Ignoring the parentheses gave C8H11.
    assert data["data"]["C"] == 10 and data["data"]["H"] == 14
    assert data["data"]["degrees_of_unsaturation"] == 4.0
    half = DOU.run({"operation": "calculate", "formula": "CH4N"})["data"]
    assert half["degrees_of_unsaturation"] == 0.5
    assert "not a whole number" in half["interpretation"]
    assert "Negative" not in half["interpretation"]


def test_welch_t_test_keeps_fractional_degrees_of_freedom():
    """Rounding df to an integer moved p by 0.0014 here, by 0.02 at worst."""
    x = [1, 2, 3, 4, 5]
    y = [2.2, 3.1, 9.0, 4.4, 5.5, 6.6, 0.1]
    data = CALC.run({"operation": "t_test", "data_x": x, "data_y": y})["data"]
    # scipy.stats.ttest_ind(x, y, equal_var=False).pvalue
    assert data["p_value"] == pytest.approx(0.31060900022, rel=1e-6)


def test_p_values_keep_significant_figures():
    """round(p, 8) reported every p below 5e-9 as exactly 0.0."""
    x = list(range(1, 21))
    y = [2.0 * v + 0.001 * ((-1) ** v) for v in x]
    slope_p = CALC.run({"operation": "linear_regression", "data_x": x, "data_y": y})[
        "data"
    ]["p_slope"]
    assert 0.0 < slope_p < 1e-9

    pooled = META.run(
        {
            "studies": [
                {"name": "a", "effect_size": 0.6, "se": 0.1},
                {"name": "b", "effect_size": 0.6, "se": 0.1},
            ],
            "method": "fixed",
        }
    )["data"]["pooled_p_value"]
    assert 0.0 < pooled < 1e-15

    hwe = POPGEN.run(
        {"operation": "hwe_test", "obs_AA": 500, "obs_Aa": 100, "obs_aa": 500}
    )["data"]
    assert 0.0 < hwe["p_value"] < 1e-9


def test_solution_prep_keeps_small_concentrations():
    """A dilution to 1 nM echoed c2 as 0.0 and solved v1 as 0.0."""
    data = CALC.run({"operation": "dilution", "c1": 1e-3, "c2": 1e-9, "v2": 1e-3})[
        "data"
    ]
    assert data["c2"] == pytest.approx(1e-9, rel=1e-6)
    assert data["v1"] == pytest.approx(1e-9, rel=1e-6)
    molar = CALC.run(
        {
            "operation": "molarity",
            "molarity": 1e-9,
            "volume_l": 0.001,
            "molar_mass": 350,
        }
    )["data"]
    assert molar["moles"] == pytest.approx(1e-12, rel=1e-6)
    assert molar["mass_g"] == pytest.approx(3.5e-10, rel=1e-6)


def test_meta_analysis_q_p_value_is_the_exact_chi_square_tail():
    """Wilson-Hilferty was off by 0.0104 at df=2, x=0.1 (0.9408 vs 0.9512)."""
    assert _chi2_sf(0.1, 2) == pytest.approx(math.exp(-0.05), rel=1e-9)
    assert _chi2_sf(3.841459, 1) == pytest.approx(0.05, abs=1e-6)
    assert _chi2_sf(18.307038, 10) == pytest.approx(0.05, abs=1e-6)
    assert _chi2_sf(100.0, 20) == pytest.approx(1.1102e-12, rel=1e-3)


def test_decoupler_p_value_comes_from_students_t():
    """decoupleR takes p from t on (genes - 2) df; a normal stood here instead.

    With 12 genes and a clean split the slope's t is 31.62. On 10 degrees of
    freedom that is p = 2.35e-11; under the normal it is 1.8e-219, which
    underflows the output to 0.0 -- the tool reported "p_value: 0.0".
    """
    genes = [f"g{i}" for i in range(12)]
    network = [{"source": "TF1", "target": g, "weight": 1.0} for g in genes[:6]]
    stats = {
        g: (3.0 if i < 6 else -3.0) + 0.3 * ((-1) ** i) for i, g in enumerate(genes)
    }
    out = ULM.run({"gene_stats": stats, "network": network, "min_targets": 5})
    activity = out["data"]["activities"][0]
    assert activity["activity"] == pytest.approx(31.6227766, rel=1e-6)
    # 2 * scipy.stats.t.sf(31.6227766, 10)
    assert activity["p_value"] == pytest.approx(2.35121916e-11, rel=1e-5)
    assert "Student's t" in out["metadata"]["note"]


def test_decoupler_t_tail_matches_scipy():
    from tooluniverse.decoupler_ulm_tool import _t_p

    # 2 * scipy.stats.t.sf(x, 8)
    assert float(_t_p([4.0], 8)[0]) == pytest.approx(0.00394977, rel=1e-5)
    assert float(_t_p([2.0], 8)[0]) == pytest.approx(0.08051624, rel=1e-5)
    assert float(_t_p([0.5], 8)[0]) == pytest.approx(0.63053608, rel=1e-5)


def test_roc_auc_interval_is_analytic_and_fast():
    """2,000 bootstrap resamples cost 28 s of processor time on 10,000 rows."""
    import time

    import numpy as np

    from tooluniverse.roc_analysis_tool import ROCAnalysisTool

    rng = np.random.default_rng(7)
    n = 10000
    labels = rng.integers(0, 2, n)
    scores = rng.normal(labels * 0.8, 1)
    tool = ROCAnalysisTool({})
    started = time.process_time()
    data = tool.run({"scores": scores.tolist(), "labels": labels.tolist()})["data"]
    elapsed = time.process_time() - started
    assert elapsed < 3.0, f"{elapsed:.1f}s of processor time for one ROC call"
    low, high = data["auc_ci95"]
    assert low < data["auc"] < high
    # DeLong limits for this sample. A 400-sample bootstrap over the same data
    # gives [0.712073, 0.732169], so the analytic interval is the same answer.
    assert low == pytest.approx(0.712131, abs=5e-4)
    assert high == pytest.approx(0.731860, abs=5e-4)


def test_network_proximity_reuses_shortest_paths_across_randomizations():
    """The cache was rebuilt per randomization, though the graph never changes."""
    nx = pytest.importorskip("networkx")

    from tooluniverse import network_proximity_tool as npt

    calls = {"n": 0}
    real = nx.single_source_shortest_path_length

    def counting(graph, node, **kwargs):
        calls["n"] += 1
        return real(graph, node, **kwargs)

    graph = nx.barabasi_albert_graph(200, 3, seed=1)
    edges = [[str(u), str(v)] for u, v in graph.edges()]
    set_a = [str(i) for i in range(10)]
    set_b = [str(i) for i in range(50, 65)]
    monkey = pytest.MonkeyPatch()
    monkey.setattr(nx, "single_source_shortest_path_length", counting)
    try:
        out = npt.NetworkProximityTool({}).run(
            {"edges": edges, "set_a": set_a, "set_b": set_b, "n_rand": 60}
        )
    finally:
        monkey.undo()
    assert out["status"] == "success"
    # At most one search per node of the graph; the per-randomization cache
    # needed about 60 x 25 of them.
    assert calls["n"] <= graph.number_of_nodes(), calls["n"]
