"""CIViC tools: counts describe the filtered answer, and aliases are resolved.

The fake server below filters by name substring like civicdb.org does.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from tooluniverse.civic_tool import CIViCTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src/tooluniverse/data/civic_tools.json"
VHL = [{"id": i, "name": f"L{i}P"} for i in range(1, 901)]
VHL += [{"id": 900 + i, "name": f"W117* (c.{i})"} for i in range(1, 12)]
PROFILE = "BRAF V600E"


def _tool(name):
    configs = json.loads(DATA.read_text("utf-8"))
    return CIViCTool(next(c for c in configs if c["name"] == name))


class _Response:
    status_code = 200

    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


def _page(rows, variables):
    start = int(variables.get("after") or 0)
    size = min(variables.get("limit") or variables.get("page_size") or 25, 100)
    end = start + size
    return {
        "nodes": rows[start:end],
        "totalCount": len(rows),
        "pageInfo": {"hasNextPage": end < len(rows), "endCursor": str(end)},
    }


def _server(url, json=None, **_):
    query, v = json["query"], json.get("variables", {})
    data = {}
    if "featureTypeahead" in query:
        rows = [
            {
                "id": 20,
                "name": "ERBB2",
                "featureAliases": ["HER2"],
                "featureInstance": {"id": 20},
            }
        ]
        data["featureTypeahead"] = rows if v["term"] == "HER2" else []
    elif "genes(" in query:
        known = {"VHL": 58, "ERBB2": 20}
        rows = [{"id": known[s], "name": s} for s in v["entrezSymbols"] if s in known]
        data["genes"] = _page(rows, v)
    elif "gene(id" in query:
        name = (v.get("name") or "").lower()
        rows = [n for n in VHL if name in n["name"].lower()]
        data["gene"] = (
            {"id": 58, "name": "VHL", "variants": _page(rows, v)}
            if v["gene_id"] in (58, 20)
            else None
        )
    elif "browseTherapies" in query:
        row = {"name": "Vemurafenib", "therapyAliases": ["Zelboraf"]}
        data["browseTherapies"] = {
            "nodes": [row] if v.get("alias") == "Zelboraf" else []
        }
    elif "browseDiseases" in query:
        aliases = {
            "Stomach Cancer": "Gastric Cancer",
            "Lung Non-small Cell Carcinoma": "Non-small Cell Lung Cancer",
            "Lymphoblastic Leukemia": "ALL1",
            "Small Intestine Cancer": "Small Bowel Cancer",
        }
        alias, name = (v.get("alias") or "").lower(), (v.get("name") or "").lower()
        rows = [
            {"id": 1, "name": n, "diseaseAliases": [a], "evidenceItemCount": 60}
            for n, a in aliases.items()
            if (alias in a.lower() if alias else name in n.lower())
        ]
        data["browseDiseases"] = _page(rows, v)
    elif "evidenceItems(" in query or "assertions(" in query:
        rows = [
            {
                "id": i,
                "molecularProfile": {"name": PROFILE},
                "therapies": [{"name": "Vemurafenib"}],
                "disease": {"id": i % 3, "name": disease},
            }
            for i, disease in enumerate(
                ["Stomach Cancer"] * 50
                + ["Lung Non-small Cell Carcinoma"] * 60
                + ["Lung Cancer"] * 9
            )
        ]
        rows = [
            r
            for r in rows
            if (v.get("molecularProfileName") or "").lower() in PROFILE.lower()
            and (v.get("therapyName") or "").lower() in "vemurafenib"
            and (v.get("diseaseName") or "").lower() in r["disease"]["name"].lower()
        ]
        root = "assertions" if "assertions(" in query else "evidenceItems"
        data[root] = _page(rows, v)
    elif "variant(id" in query:
        data["variant"] = None
    return _Response({"data": data})


def _run(tool, arguments, server=_server):
    with patch("tooluniverse.civic_tool.requests.post", side_effect=server):
        return _tool(tool).run(arguments)


def test_a_variant_past_the_first_500_of_a_gene_is_found():
    """VHL has over 900 variants; a name filter must see all of them."""
    result = _run("civic_search_variants", {"gene": "VHL", "query": "W117"})
    assert len(result["data"]["gene"]["variants"]["nodes"]) == 11


def test_filtered_gene_variants_report_the_filtered_count():
    """The counts were those of the whole gene, marked complete."""
    result = _run("civic_search_variants", {"gene": "VHL", "query": "W117", "limit": 2})
    meta = result["metadata"]
    assert (meta["returned"], meta["total_results"]) == (2, 11)
    assert meta["has_more"] is True and meta["result_set_complete"] is False
    assert result["data"]["gene"]["variants"]["totalCount"] == 11


def test_joined_profile_spelling_is_counted_and_paged():
    """BRAFV600E answered total 0 / no more pages beside a cut-off list."""
    first = _run(
        "civic_search_evidence_items", {"molecular_profile": "BRAFV600E", "limit": 5}
    )
    meta = first["metadata"]
    assert (meta["returned"], meta["total_results"]) == (5, 119)
    assert meta["has_more"] is True
    second = _run(
        "civic_search_evidence_items",
        {"molecular_profile": "BRAFV600E", "limit": 5, "after": meta["next_cursor"]},
    )
    assert [n["id"] for n in second["data"]["evidenceItems"]["nodes"]] == [
        5,
        6,
        7,
        8,
        9,
    ]


@pytest.mark.parametrize(
    "tool, root",
    [
        ("civic_search_evidence_items", "evidenceItems"),
        ("civic_search_assertions", "assertions"),
    ],
)
@pytest.mark.parametrize(
    "arguments, total, name",
    [
        ({"therapy": "Zelboraf"}, 119, "Vemurafenib"),
        ({"disease": "gastric cancer"}, 50, "Stomach Cancer"),
        ({"disease_name": "NSCLC"}, 60, "Lung Non-small Cell Carcinoma"),
    ],
)
def test_registered_aliases_are_searched_by_name(tool, root, arguments, total, name):
    """A brand name or alias returned zero although CIViC knows it."""
    result = _run(tool, arguments)
    assert result["data"][root]["totalCount"] == total
    assert name in result["normalization_note"]


def test_an_alias_that_also_matches_names_is_pointed_out():
    """'lung cancer' matches few names; NSCLC, its registered meaning, is not one."""
    result = _run("civic_search_evidence_items", {"disease": "lung cancer"})
    assert result["metadata"]["total_results"] == 9
    assert "'Lung Non-small Cell Carcinoma'" in result["alias_note"]


@pytest.mark.parametrize("arguments", [{"therapy": "Zelboraf"}, {"disease": "NSCLC"}])
def test_an_alias_search_continues_on_the_next_page(arguments):
    """Page 2 of a translated search answered 0 results and no more pages."""
    tool = "civic_search_evidence_items"
    first = _run(tool, {**arguments, "limit": 5})
    cursor = first["metadata"]["next_cursor"]
    second = _run(tool, {**arguments, "limit": 5, "after": cursor})
    totals = [page["metadata"]["total_results"] for page in (first, second)]
    assert totals[0] == totals[1] > 5
    ids = [
        {n["id"] for n in page["data"]["evidenceItems"]["nodes"]}
        for page in (first, second)
    ]
    assert len(ids[1]) == 5 and not ids[0] & ids[1]


def test_a_cursor_past_the_end_does_not_start_an_alias_search():
    queries = []

    def server(url, json=None, **kwargs):
        queries.append(json["query"])
        return _server(url, json=json, **kwargs)

    arguments = {"disease": "Stomach Cancer", "limit": 5, "after": "50"}
    result = _run("civic_search_evidence_items", arguments, server)
    assert result["metadata"]["total_results"] == 50
    assert not any("FindByAlias" in q for q in queries)


@pytest.mark.parametrize(
    "text, name",
    [("NSCLC", "Lung Non-small Cell Carcinoma"), ("ALL", "Lymphoblastic Leukemia")],
)
def test_disease_search_knows_the_same_abbreviations(text, name):
    result = _run("civic_search_diseases", {"name": text})
    nodes = result["data"]["browseDiseases"]["nodes"]
    assert [n["name"] for n in nodes] == [name]
    assert name in result["normalization_note"]


def test_a_gene_alias_resolves():
    """HER2 is an alias of ERBB2, not an unknown gene."""
    genes = _run("civic_search_genes", {"name": "HER2"})
    assert genes["data"]["genes"]["nodes"][0]["name"] == "ERBB2"
    assert _run("civic_get_variants_by_gene", {"gene": "HER2"})["status"] == "success"


def test_unknown_ids_are_errors():
    """A null record was returned as a success."""
    result = _run("civic_get_variant", {"variant_id": 99999999})
    assert result["status"] == "error" and "99999999" in result["error"]
    result = _run("civic_get_variants_by_gene", {"gene_id": 999999})
    assert result["status"] == "error" and "999999" in result["error"]


def test_a_server_failure_is_not_an_empty_gene():
    """A 502 with a JSON body used to read as a gene without variants."""
    result = _run(
        "civic_get_variants_by_gene",
        {"gene_id": 58},
        server=lambda *a, **k: _Response({"error": "bad gateway"}, 502),
    )
    assert result["status"] == "error"
