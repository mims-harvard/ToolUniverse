"""Codes people really use are accepted, and multi-megabyte answers are paged."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import requests

from tooluniverse import (
    base_rest_tool,
    bigg_models_tool,
    ebrains_atlas_tool,
    massbank_tool,
    panelapp_australia_tool,
    quickgo_tool,
)

pytestmark = pytest.mark.unit
DATA = Path(quickgo_tool.__file__).parent / "data"


def _quickgo(endpoint, arguments, answer=None):
    tool = quickgo_tool.QuickGOTool({"name": "x", "fields": {"endpoint": endpoint}})
    answer = answer or Mock(json=lambda: {"results": [], "numberOfHits": 0})
    with patch.object(quickgo_tool.requests, "get", return_value=answer) as get:
        return tool.run(arguments), get.call_args


@pytest.mark.parametrize(
    "given,sent",
    [
        ("IDA", "ECO:0000314"),
        ("ida,IMP", "ECO:0000314,ECO:0000315"),
        ("ECO:0000501", "ECO:0000501"),
    ],
)
def test_go_evidence_codes_become_eco_codes(given, sent):
    _, call = _quickgo(
        "annotation_gene",
        {"gene_product_id": "UniProtKB:P04637", "evidence_code": given},
    )
    assert call.kwargs["params"]["evidenceCode"] == sent


@pytest.mark.parametrize(
    "given", ["BP", "P", "Biological process", "biological_process"]
)
def test_go_aspects_are_understood(given):
    _, call = _quickgo(
        "annotation_gene", {"gene_product_id": "UniProtKB:P04637", "aspect": given}
    )
    assert call.kwargs["params"]["aspect"] == "biological_process"


@pytest.mark.parametrize("given", ["0006915", "GO:0006915", "go_0006915", "6915"])
def test_go_ids_are_completed(given):
    result, call = _quickgo("annotation_goterm", {"go_id": given})
    assert call.kwargs["params"]["goId"] == "GO:0006915"
    assert result["metadata"]["includes_descendant_terms"] is True


def test_quickgo_says_what_is_wrong():
    refused = Mock(status_code=400, json=lambda: {"messages": ["invalid values: FOO"]})
    refused.raise_for_status.side_effect = requests.HTTPError(response=refused)
    result, _ = _quickgo("term_detail", {"go_id": "GO:1"}, refused)
    assert "invalid values: FOO" in result["error"]


def test_a_model_metabolite_needs_its_compartment():
    tool = bigg_models_tool.BiGGModelsTool({"name": "x"})
    answer = Mock(status_code=200, json=lambda: {})
    with patch.object(bigg_models_tool.requests, "get", return_value=answer) as get:
        call = {"operation": "get_metabolite", "metabolite_id": "g3p"}
        refused = tool.run({**call, "model_id": "iJO1366"})
        assert "g3p_c" in json.dumps(refused)
        get.assert_not_called()
        tool.run(call)
        tool.run({**call, "metabolite_id": "g3p_c", "model_id": "iJO1366"})
        assert get.call_count == 2
        assert get.call_args.args[0].startswith("https://")
        # Two-letter compartments: intermembrane space, carboxysome, ...
        for metabolite, model in (("h_im", "iCHOv1"), ("hco3_cx", "iJB785")):
            tool.run({**call, "metabolite_id": metabolite, "model_id": model})
        assert get.call_count == 4


PANEL = {
    "id": 137,
    "genes": [
        {"entity_name": f"G{n}", "confidence_level": str(n % 3 + 1)} for n in range(900)
    ],
}


def _panel(**arguments):
    tool = panelapp_australia_tool.PanelAppAustraliaTool({"name": "x"})
    with patch.object(tool, "_get", return_value=(PANEL, None)):
        return tool.run({"operation": "get_panel", "panel_id": 137, **arguments})


def test_a_large_panel_is_paged_and_every_symbol_is_named():
    result = _panel()
    meta = result["metadata"]
    assert len(result["data"]["genes"]) == 300
    assert (meta["total_genes"], meta["next_offset"]) == (900, 300)
    assert sum(map(len, meta["all_gene_symbols_by_confidence"].values())) == 900
    last = _panel(offset=600)
    assert last["data"]["genes"][-1]["entity_name"] == "G899"
    assert last["metadata"]["has_more"] is False


def test_a_panel_can_be_asked_for_one_gene_or_green_genes():
    assert [g["entity_name"] for g in _panel(gene_symbol="g7")["data"]["genes"]] == [
        "G7"
    ]
    assert _panel(min_confidence=3)["metadata"]["matching_genes"] == 300


def test_parcellations_count_their_regions_instead_of_listing_ids():
    body = {
        "items": [
            {
                "name": "Julich-Brain",
                "brainAtlasVersions": [
                    {
                        "hasTerminologyVersion": {
                            "hasEntityVersion": [{"@id": "a"}] * 400
                        }
                    }
                ],
            }
        ],
        "total": 1,
    }
    tool = ebrains_atlas_tool.EBRAINSAtlasTool(
        {"name": "x", "fields": {"operation": "list_parcellations"}}
    )
    answer = Mock(status_code=200, json=lambda: body)
    with patch.object(ebrains_atlas_tool.requests, "get", return_value=answer):
        result = tool.run({})
    terms = result["data"]["items"][0]["brainAtlasVersions"][0]["hasTerminologyVersion"]
    assert terms == {"region_count": 400}
    assert "EBRAINS_atlas_search_regions" in result["metadata"]["omitted"]


@pytest.mark.parametrize(
    "name", ["MassBank_search_records_advanced", "MassBank_spectral_similarity_search"]
)
def test_massbank_matches_are_paged(name):
    configs = json.loads((DATA / "massbank_tools.json").read_text())
    config = next(c for c in configs if c["name"] == name)
    records = [{"accession": f"R{n:03}"} for n in range(250)]
    answer = Mock(status_code=200, text="", headers={}, json=lambda: {"data": records})
    answer.url = "https://massbank.eu/MassBank-api/records/search"
    arguments = {"peak_list": "1;1"} if "similarity" in name else {"ms_type": "MS2"}
    with patch.object(base_rest_tool, "request_with_retry", return_value=answer) as ask:
        first = massbank_tool.MassBankTool(config).run(arguments)
        rest = massbank_tool.MassBankTool(config).run({**arguments, "offset": 200})
    assert len(first["data"]) == 100
    assert first["metadata"]["total_results"] == 250
    assert first["metadata"]["next_offset"] == 100
    assert rest["data"][0] == {"accession": "R200"}
    assert len(rest["data"]) == 50
    # MassBank knows neither parameter.
    assert not {"limit", "offset"} & set(ask.call_args.kwargs["params"])


def test_massbank_pages_do_not_depend_on_the_order_of_the_answer():
    """The same query came back in three orders within six live calls."""
    configs = json.loads((DATA / "massbank_tools.json").read_text())
    config = next(c for c in configs if c["name"] == "MassBank_search_records_advanced")
    records = [{"accession": f"R{n:03}"} for n in range(150)]
    seen = []
    for offset, order in ((0, records), (100, records[::-1])):
        answer = Mock(
            status_code=200, text="", headers={}, json=lambda o=order: {"data": o[:]}
        )
        answer.url = "https://massbank.eu/MassBank-api/records/search"
        with patch.object(base_rest_tool, "request_with_retry", return_value=answer):
            page = massbank_tool.MassBankTool(config).run(
                {"ms_type": "MS2", "offset": offset}
            )
        seen += [row["accession"] for row in page["data"]]
    assert sorted(seen) == [row["accession"] for row in records]


def test_ida_does_not_bring_ipi_with_it():
    """IPI is below IDA in ECO; IEA rows carry codes below the one of IEA."""
    from tooluniverse.quickgo_tool import _evidence

    assert _evidence("ida") == {
        "evidenceCode": "ECO:0000314",
        "evidenceCodeUsage": "exact",
    }
    assert _evidence("IEA") == {"evidenceCode": "ECO:0000501"}
    with pytest.raises(ValueError, match="separate calls"):
        _evidence("IDA,IEA")
