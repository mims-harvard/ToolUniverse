"""A row sends the identifier, not every link that is an f-string over it.

Measured live on 2026-12-28, compact JSON:

* ``PubMed_search_articles`` for "glioblastoma immunotherapy", limit 200 --
  110,964 characters over 200 rows, of which ``doi_url`` 10,606 (9.56%) and
  ``pmc_url`` 9,339 (8.42%). Both are pure templates over `doi` and `pmcid`,
  which are in the same row and cost 6,686 and 3,650. ``url`` stays: the tool's
  description promises a PubMed URL.
* ``OpenNIH_search_grants`` for "CRISPR base editing", limit 20 -- 16,318
  characters over 20 rows, of which ``official_url`` 1,340 (8.21%), a pure
  template over the `appl_id` that costs 380.

``EuropePMC_search_articles`` is the control: its ``article_id`` equals `pmid`
byte for byte on MED rows, but on PPR, PAT and AGR rows `pmid` is null and
``article_id`` is the record's only identifier, so it is kept.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import tooluniverse
from tooluniverse.europe_pmc_tool import EuropePMCTool
from tooluniverse.opennih_tool import OpenNIHTool
from tooluniverse.pubmed_tool import PubMedRESTTool

pytestmark = pytest.mark.unit

DATA_DIR = Path(tooluniverse.__file__).parent / "data"
DOI_TEMPLATE = "https://doi.org/{doi}"
PMC_TEMPLATE = "https://www.ncbi.nlm.nih.gov/pmc/articles/{pmcid}/"
REPORTER_TEMPLATE = "https://reporter.nih.gov/project-details/{appl_id}"


def _config(name):
    stem = "opennih_tools.json" if name.startswith("OpenNIH") else "pubmed_tools.json"
    configs = json.loads((DATA_DIR / stem).read_text())
    return next(c for c in configs if c["name"] == name)


def _declared_property_names(node, found=None):
    """Every property name anywhere in a return_schema."""
    if found is None:
        found = set()
    if isinstance(node, list):
        for item in node:
            _declared_property_names(item, found)
    elif isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            found.update(properties)
        for value in node.values():
            _declared_property_names(value, found)
    return found


# --- PubMed -----------------------------------------------------------------


def _pubmed_row():
    """One real-shaped esummary record through _fetch_summaries."""
    tool = PubMedRESTTool(
        {
            "name": "PubMed_search_articles",
            "type": "PubMedRESTTool",
            "fields": {
                "db": "pubmed",
                "retmode": "json",
                "endpoint": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            },
            "parameter": {"type": "object", "properties": {}, "required": []},
        }
    )
    record = {
        "uid": "38786024",
        "title": "Immunotherapy for glioblastoma",
        "authors": [{"name": "Smith J"}],
        "fulljournalname": "Cells",
        "pubdate": "2024 May 15",
        "pubtype": ["Journal Article"],
        "elocationid": "doi: 10.3390/cells13100800",
        "articleids": [{"idtype": "pmc", "value": "PMC11119143"}],
    }
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"result": {"uids": ["38786024"], "38786024": record}}
    with (
        patch.object(tool, "_enforce_rate_limit"),
        patch("tooluniverse.pubmed_tool.request_with_retry", return_value=resp),
    ):
        result = tool._fetch_summaries(["38786024"])
    assert result["status"] == "success"
    return result["data"][0]


def test_pubmed_rows_drop_the_links_built_from_doi_and_pmcid():
    row = _pubmed_row()

    assert "doi_url" not in row
    assert "pmc_url" not in row
    # Nothing a caller needs is gone: the ids are there, and so is the one
    # link the description promises.
    assert row["doi"] == "10.3390/cells13100800"
    assert row["pmcid"] == "PMC11119143"
    assert row["url"] == "https://pubmed.ncbi.nlm.nih.gov/38786024/"
    # No field repeats another byte for byte.
    values = [v for v in row.values() if isinstance(v, str) and v]
    assert len(values) == len(set(values))


@pytest.mark.parametrize(
    "tool_name",
    ["PubMed_search_articles", "PubMed_get_related", "PubMed_get_cited_by"],
)
def test_pubmed_configs_drop_the_declarations_and_state_the_templates(tool_name):
    """A declaration that no longer matches the answer is itself a defect."""
    config = _config(tool_name)
    declared = _declared_property_names(config["return_schema"])

    assert "doi_url" not in declared and "pmc_url" not in declared
    assert {"doi", "pmcid", "url"} <= declared

    # A caller can still build either link from the row.
    assert DOI_TEMPLATE in config["description"]
    assert PMC_TEMPLATE in config["description"]


def test_pubmed_get_article_is_untouched():
    """The single-record tool returns one row, not 200, and still sends
    doi_url; this change is about the row lists."""
    assert "doi_url" in _declared_property_names(
        _config("PubMed_get_article")["return_schema"]
    )


# --- OpenNIH ----------------------------------------------------------------


def _opennih(rows, operation="search_grants"):
    tool = OpenNIHTool(
        {
            "name": f"OpenNIH_{operation}",
            "type": "OpenNIHTool",
            "operation": operation,
        }
    )
    with patch.object(
        tool,
        "_make_mcp_request",
        return_value={
            "structuredContent": {"meta": {"total": len(rows)}, "results": rows},
            "isError": False,
        },
    ):
        return tool.run({"query": "CRISPR base editing"})


def test_opennih_drops_the_reporter_link_built_from_appl_id():
    row = _opennih(
        [
            {
                "project_num": "5R01AI187493-03",
                "appl_id": 11458941,
                "official_url": "https://reporter.nih.gov/project-details/11458941",
                "title": "Advancing CRISPR-Based Genome Editing Strategies",
            }
        ]
    )["data"]["results"][0]

    assert "official_url" not in row
    assert row["appl_id"] == 11458941
    assert row["title"] == "Advancing CRISPR-Based Genome Editing Strategies"


def test_opennih_keeps_a_link_it_did_not_build_from_the_id():
    """Only the template is dropped; anything else is a link the caller
    cannot reconstruct."""
    row = _opennih(
        [
            {
                "appl_id": 11458941,
                "official_url": "https://example.gov/some/other/page",
            }
        ]
    )["data"]["results"][0]

    assert row["official_url"] == "https://example.gov/some/other/page"


def test_opennih_leaves_a_row_without_an_appl_id_alone():
    row = _opennih(
        [{"official_url": "https://reporter.nih.gov/project-details/11458941"}]
    )["data"]["results"][0]

    assert row["official_url"] == "https://reporter.nih.gov/project-details/11458941"


def test_opennih_states_the_template_it_stopped_sending():
    config = _config("OpenNIH_search_grants")
    results = config["return_schema"]["oneOf"][0]["properties"]["results"]

    assert REPORTER_TEMPLATE in results["items"]["properties"]["appl_id"]["description"]
    assert REPORTER_TEMPLATE in config["description"]


# --- Europe PMC: the one that is not a duplicate ----------------------------


def _europepmc_rows(records):
    tool = EuropePMCTool({"name": "EuropePMC_search_articles"})
    resp = MagicMock(status_code=200)
    resp.json.return_value = {
        "hitCount": len(records),
        "resultList": {"result": records},
    }
    with patch("tooluniverse.europe_pmc_tool.request_with_retry", return_value=resp):
        result = tool.run({"query": "CRISPR base editing", "limit": 10})
    return result["data"]


def test_europepmc_article_id_is_the_only_id_a_non_med_row_has():
    """Measured live: MED rows repeat the pmid, PPR/PAT/AGR rows have no pmid
    at all, so `article_id` carries the only identifier and stays."""
    med, preprint, patent = _europepmc_rows(
        [
            {"id": "42878939", "source": "MED", "pmid": "42878939", "title": "A"},
            {"id": "PPR1402981", "source": "PPR", "title": "B"},
            {"id": "WO2012054726", "source": "PAT", "title": "C"},
        ]
    )

    assert med["article_id"] == med["pmid"] == "42878939"
    assert preprint["pmid"] is None and preprint["article_id"] == "PPR1402981"
    assert patent["pmid"] is None and patent["article_id"] == "WO2012054726"
