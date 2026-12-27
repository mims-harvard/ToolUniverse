"""``ZINC_search_by_smiles`` searches a service that answers, and says how far it got.

CartBlanche's own structure search answers ``status: SUCCESS`` with an empty hit
list for every SMILES. Measured against https://cartblanche22.docking.org on
2026-12-27: benzene, aspirin, paracetamol, ibuprofen and one of the structures
from its own search page, at dist 0 to 4, against zinc20, zinc22 and both, as a
form field and as an uploaded file -- including the SMILES of compounds the same
service serves by id (``CC(=O)Oc1ccccc1C(=O)O`` is ZINC000000000053), and its
answer names the submitted query itself as missing (``"zinc22_missing": [""]``).
Reported as a successful empty search, that reads as "ZINC has no such
compound", which is the one thing it does not mean.

The search now runs on SmallWorld (https://sw.docking.org, linked from
CartBlanche's own pages), measured the same day:

    aspirin, dist 0, In-Stock-25Q2-11M      -> ZINC000000000053, 0.8 s, finished
    aspirin, dist 0, ZINC20-All-25Q2-1.9B   -> ZINC000000000053, 1.3 s, finished
    aspirin, dist 2, ZINC20-All-25Q2-1.9B   -> 4 hits, 6.2 s, ENDED EARLY

Two things that a hit list alone does not say, and that these tests pin:

* a search the server stops part-way still returns hits, with ``state: ERROR``
  in the view and no ``END`` in the stream. Those hits are real; the rest of the
  answer is missing, so it must not be reported as a finished search.
* at dist 0 SmallWorld returns the whole bucket of molecules that share the
  query's skeleton, not only the query: for aspirin, 211 of them in the in-stock
  set. Each hit's own distance is the only thing separating the query's own
  structure from an analogue, so every hit carries it.

Offline: SmallWorld's three endpoints are mocked, with the shapes it answered.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import tooluniverse
from tooluniverse.zinc_tool import ZincTool

pytestmark = pytest.mark.unit

CONFIGS = json.loads(
    (Path(tooluniverse.__file__).parent / "data" / "zinc_tools.json").read_text("utf-8")
)

MAPS = {
    "ZINC20-All-25Q2.smi.anon": {
        "name": "ZINC20-All-25Q2-1.9B",
        "numEntries": 1907324517,
        "enabled": True,
        "status": "Available",
    },
    "in-stock-25Q2.smi.anon": {
        "name": "In-Stock-25Q2-11M",
        "numEntries": 11302744,
        "enabled": True,
        "status": "Available",
    },
    "Mcule_In_Stock_25Q3.smi.anon": {
        "name": "Mcule-In-Stock-25Q3-6.5M",
        "numEntries": 6554871,
        "enabled": True,
        "status": "Available",
    },
}

# One row of /search/view: the alignment object, then the columns asked for
# (dist, ecfp4, daylight), in that order.
ASPIRIN_ROW = [
    {
        "hitSmiles": "CC(=O)Oc1ccccc1C(=O)O 53",
        "qrySmiles": "CC(=O)Oc1ccccc1C(=O)O",
        "mf": "C<sub>9</sub>H<sub>8</sub>O<sub>4</sub>",
        "mw": "180.158",
    },
    0,
    1.0,
    1.0,
]
THIOASPIRIN_ROW = [
    {
        "hitSmiles": "CC(=O)Sc1ccccc1C(=O)O 1681258",
        "mf": "C<sub>9</sub>H<sub>8</sub>O<sub>3</sub>S",
        "mw": "196.224",
    },
    1,
    0.45,
    0.29473684210526313,
]


def _view(rows, state="DONE", found=None):
    return {
        "draw": 1,
        "recordsTotal": 2584,
        "recordsFiltered": len(rows) if found is None else found,
        "status": {"dist": 0, "state": state, "restarts": 1, "nodeHits": 1},
        "data": rows,
    }


def _tool(rows, events=("FIRST", "END"), view_state="DONE", found=None, maps=MAPS):
    """A tool whose SmallWorld answers with `events` then `rows`."""
    config = next(c for c in CONFIGS if c["name"] == "ZINC_search_by_smiles")
    tool = ZincTool(config)
    tool.session = MagicMock()
    calls = []

    def get(url, params=None, timeout=None, stream=False):
        calls.append((url, params or {}))
        response = MagicMock()
        response.status_code = 200
        if url.endswith("/search/maps"):
            response.json.return_value = maps
        elif url.endswith("/search/submit"):
            response.iter_lines.return_value = iter(
                [f'data:{{"status": "{status}", "hlid": 82104}}' for status in events]
            )
        else:
            response.json.return_value = _view(rows, view_state, found)
        return response

    tool.session.get.side_effect = get
    tool.calls = calls
    return tool


def _run(tool, **arguments):
    return tool.run({"operation": "search_by_smiles", **arguments})


def test_the_structure_search_finds_the_compound_and_names_what_it_searched():
    tool = _tool([ASPIRIN_ROW, THIOASPIRIN_ROW], found=211)

    result = _run(tool, smiles="CC(=O)Oc1ccccc1C(=O)O", database="in-stock", count=2)

    assert result["status"] == "success", result
    assert result["search_complete"] is True
    assert result["exact_matches"] == 1
    # The database is named, with its size and its release.
    assert result["database"] == "In-Stock-25Q2-11M"
    assert result["database_entries"] == 11302744
    assert "211 hits were found" in result["note"]

    exact, near = result["data"]
    assert exact["zinc_id"] == "ZINC000000000053"
    assert exact["smiles"] == "CC(=O)Oc1ccccc1C(=O)O"
    assert exact["distance"] == 0 and exact["match"] == "exact"
    assert exact["formula"] == "C9H8O4" and exact["mwt"] == 180.158
    # The near neighbour dist 0 also returns is told apart by its distance.
    assert near["distance"] == 1 and near["match"] == "near"
    assert near["zinc_id"] == "ZINC000001681258"

    # The search ran on SmallWorld, against the map file of the set asked for.
    urls = [url for url, _ in tool.calls]
    assert all("sw.docking.org" in url for url in urls), urls
    submit = next(params for url, params in tool.calls if url.endswith("submit"))
    assert submit["db"] == "in-stock-25Q2.smi.anon"
    assert submit["smi"] == "CC(=O)Oc1ccccc1C(=O)O"


def test_a_search_the_server_ended_early_is_not_reported_as_finished():
    """6.2 s into aspirin at dist 2, SmallWorld stops and keeps its hits."""
    tool = _tool([ASPIRIN_ROW], events=("FIRST", "MORE"), view_state="ERROR", found=4)

    result = _run(tool, smiles="CC(=O)Oc1ccccc1C(=O)O", dist=2)

    assert result["status"] == "success", result
    assert result["data"][0]["zinc_id"] == "ZINC000000000053"
    assert result["search_complete"] is False
    assert "before it finished" in result["note"]
    assert "not the whole answer" in result["note"]


def test_a_finished_search_with_no_hit_says_the_smiles_may_be_unreadable():
    """MISS: SmallWorld answers it for an absent structure and for bad input."""
    tool = _tool([], events=("FIRST", "MISS"), view_state="ERROR")

    result = _run(tool, smiles="not_a_smiles", database="in-stock")

    assert result["status"] == "error", result
    assert "cannot read" in result["error"]
    assert "In-Stock-25Q2-11M" in result["error"]
    # It did finish: this is not a search that was cut short.
    assert result["search_complete"] is True


def test_no_hit_and_no_end_is_not_reported_as_an_empty_answer_about_zinc():
    tool = _tool([], events=("FIRST", "MORE"), view_state="ERROR")

    result = _run(tool, smiles="CC(=O)Oc1ccccc1C(=O)O", dist=4)

    assert result["status"] == "error", result
    assert result["search_complete"] is False
    assert "before it had finished" in result["error"]
    assert "not an answer about ZINC" in result["error"]


def test_an_id_that_already_carries_its_prefix_is_not_prefixed_again():
    """interesting.smi.anon returns ZINC000000000053, the others return 53."""
    row = [dict(ASPIRIN_ROW[0], hitSmiles="CC(=O)Oc1ccccc1C(=O)O ZINC000000000053")]
    row += ASPIRIN_ROW[1:]
    tool = _tool([row])

    result = _run(tool, smiles="CC(=O)Oc1ccccc1C(=O)O")

    assert result["data"][0]["zinc_id"] == "ZINC000000000053"


def test_zinc22_is_refused_with_what_can_be_searched_instead():
    tool = _tool([ASPIRIN_ROW])

    result = _run(tool, smiles="CC(=O)Oc1ccccc1C(=O)O", database="zinc22")

    assert result["status"] == "error", result
    assert "swp.docking.org" in result["error"]
    assert "zinc20-all" in result["error"]
    # Nothing was searched, so nothing was asked of SmallWorld.
    assert tool.calls == []


def test_a_database_smallworld_is_not_serving_is_an_error_not_another_set():
    """A renamed or withdrawn map must not quietly become a different one."""
    tool = _tool([ASPIRIN_ROW], maps={k: v for k, v in MAPS.items() if "Mcule" in k})

    result = _run(tool, smiles="CC(=O)Oc1ccccc1C(=O)O", database="in-stock")

    assert result["status"] == "error", result
    assert "in-stock" in result["error"]
    assert "search/maps" in result["error"]


def test_the_description_says_which_service_is_searched_and_how_far_it_gets():
    config = next(c for c in CONFIGS if c["name"] == "ZINC_search_by_smiles")

    description = config["description"]
    assert "sw.docking.org" in description
    # The sentence that the search finds nothing for anything is gone: it does.
    assert "empty hit list for every SMILES" in description  # of CartBlanche's
    assert "search_complete false" in description
    assert "stereoisomer" in description
    properties = config["parameter"]["properties"]
    assert "in-stock" in properties["database"]["enum"]
    assert "zinc22" not in json.dumps(properties["database"])
