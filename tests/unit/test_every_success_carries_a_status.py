"""An answer that worked says so in ``status``, as a failure has since #1498.

``docs/guide/coding_api.rst`` tells a caller to read ``status``. Measured over
1,029 tools called with their own ``test_examples``, 415 answered a good call
with a dict carrying no ``status`` key at all -- beside, in the same tool,
refusals that all said ``{"status": "error", ...}``. A caller that confirms a
success with ``result.get("status") == "success"`` read those answers as not
successes. 409 of the 415 are repaired here; the six ``ComposeTool`` pipelines
are not, because only a composition's own script knows whether a step failed.

A bare list is a legitimate answer shape and is left alone: ``PubTator3_Entity
Autocomplete`` returns one, and wrapping it would break every caller indexing it.
"""

import pytest

from tooluniverse import ToolUniverse
from tooluniverse.answer_status import with_success_status

pytestmark = pytest.mark.unit

WITHOUT_STATUS = [
    # Data that uses these words for its own purposes. A rule that read them
    # inside the payload would make `status` appear and disappear with the
    # data, so the same tool would answer with one for one query and without
    # one for the next.
    {"rows": [{"id": 1}]},
    {"rows": [{"id": 1, "error": 0.03}]},  # a measurement error
    {"summary": {"passed": 97, "failed": 3}},  # a QC report
    {"experiments": [{"acc": "E1", "success": False}]},  # the source's own field
    {"records": [{"id": 1, "errors": ["none-detected"]}]},
    # A disclosed partial result is still a success: the disclosure is the
    # contract, and there is no third word for it.
    {"results": [1], "note": "one of three label sections was absent"},
    {"results": [1], "total_reports_matching_query": None, "coverage_note": "x"},
    {"answer": "x", "missing_tools": ["KeyGated"]},
    {"error": None, "errors": [], "failed": 0, "data": [1]},
    {"topics": [], "total_available": 0},
    {"text": "the page"},
    {"data": {"entries": []}},
    {"success": True, "results": [1]},
    {"status": None, "results": [1]},
    {"error": None, "data": [1]},
    {"error": "", "data": [1]},
]
LEFT_ALONE = [
    {"status": "success", "data": [1]},
    {"status": "error", "error": "down"},
    # A service's own status, not the call's: a trial's recruitment state, a
    # submitted job's run state, a cold model's. None of them may be replaced.
    {"status": "Recruiting", "nctId": "NCT00000102"},
    {"status": "COMPLETED", "job_id": "7"},
    {"status": "loading", "error": "retry shortly"},
    # Presence is the test, not usefulness: an empty status a tool set itself
    # is kept rather than replaced.
    {"status": "", "results": [1]},
    {"error": "no key"},
    {"success": False, "missing_tools": ["x"]},
    [],
    [{"accession": "SRR1"}],
    "text",
    None,
    12,
]


@pytest.mark.parametrize("answer", WITHOUT_STATUS)
def test_a_success_gets_its_status_and_keeps_its_fields(answer):
    repaired = with_success_status(answer)
    assert repaired["status"] == "success"
    assert all(repaired[k] == v for k, v in answer.items() if k != "status")


@pytest.mark.parametrize("answer", LEFT_ALONE)
def test_an_answer_that_already_says_what_it_is_is_untouched(answer):
    assert with_success_status(answer) is answer


# Each entry is one repaired return site: the tool, the seam just below that
# return, and what the seam hands it. Every one of these fails without the
# repair, because the answer comes back with no ``status`` key.
SEAMS = [
    # (tool name, attribute to replace, replacement, arguments)
    (
        "get_scipy_info",
        "_get_pypi_info",
        lambda *a, **k: {"name": "scipy", "installation": "pip install scipy"},
        {},
    ),
    (
        "FAERS_count_drug_characterization",
        "_search",
        lambda *a, **k: {
            "meta": {"results": {"total": 1}},
            "results": [{"term": "SUSPECT", "count": 7}],
        },
        {"medicinalproduct": "aspirin"},
    ),
    (
        "ANMF_search_monographs",
        "_search",
        lambda *a, **k: {"matches": [{"drug": "caffeine citrate"}], "query": "caffeine"},
        {"query": "caffeine"},
    ),
    (
        "convert_to_markdown",
        "_convert_to_markdown",
        lambda *a, **k: {"markdown_content": "# Title", "content_length": 7},
        {"source": "https://example.org/a.html"},
    ),
    (
        "gwas_get_snp_by_id",
        "_make_request",
        lambda *a, **k: {"rsId": "rs7329174", "functionalClass": "intron_variant"},
        {"rs_id": "rs7329174"},
    ),
    (
        "GWAS_search_associations_by_gene",
        "_fetch",
        lambda *a, **k: ([{"rsId": "rs123"}], 1),
        {"gene_name": "TP53"},
    ),
    (
        "ols_get_term_info",
        "_handle_get_term_info",
        lambda *a, **k: {"label": "diabetes mellitus", "iri": "http://x/EFO_0000400"},
        {"operation": "get_term_info", "ontology": "efo", "iri": "http://x"},
    ),
]


@pytest.fixture(scope="module")
def engine():
    tu = ToolUniverse()
    tu.load_tools()
    yield tu
    tu.close()


@pytest.mark.parametrize("name, attribute, replacement, arguments", SEAMS)
def test_the_repaired_return_says_success(
    engine, monkeypatch, name, attribute, replacement, arguments
):
    tool = engine._get_tool_instance(name, cache=False)
    assert tool is not None, name
    assert hasattr(tool, attribute), f"{name} has no {attribute}"
    monkeypatch.setattr(tool, attribute, replacement)
    result = tool.run(arguments)
    assert isinstance(result, dict), result
    assert result["status"] == "success", result


def test_an_openfda_label_answer_says_success(engine, monkeypatch):
    """One seam for the 153 ``FDADrugLabel`` tools: they share search_openfda."""
    monkeypatch.setattr(
        "tooluniverse.openfda_tool._openfda_get",
        lambda url, timeout=None: {
            "meta": {"results": {"total": 1, "skip": 0, "limit": 1}},
            "results": [
                {
                    "purpose": ["Pain reliever"],
                    "openfda": {
                        "generic_name": ["ASPIRIN"],
                        "brand_name": ["BAYER"],
                    },
                }
            ],
        },
    )
    tool = engine._get_tool_instance("FDA_get_purpose_info_by_drug_name", cache=False)
    result = tool.run({"drug_name": "aspirin"})
    assert result["status"] == "success", result
    assert result["results"], result


@pytest.mark.parametrize(
    "name",
    [
        "FDA_get_drug_names_by_indication_aggregated",
        "FDA_get_drug_names_by_indication_stats",
    ],
)
def test_the_indication_rollups_say_success(engine, monkeypatch, name):
    """These two build their own answer instead of returning search_openfda's."""
    monkeypatch.setattr(
        "tooluniverse.openfda_tool.search_openfda",
        lambda params=None, **k: {
            "meta": {"results": {"total": 1, "skip": 0, "limit": 1}},
            "results": (
                [{"term": "ASPIRIN", "count": 5}]
                if (params or {}).get("count")
                else [
                    {
                        "openfda.generic_name": ["ASPIRIN"],
                        "openfda.brand_name": ["BAYER"],
                        "indications_and_usage": ["For headache"],
                    }
                ]
            ),
        },
    )
    tool = engine._get_tool_instance(name, cache=False)
    result = tool.run({"indication": "headache"})
    assert result["status"] == "success", result


def test_an_rcsb_answer_says_success(engine, monkeypatch):
    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {"data": {"entries": [{"rcsb_id": "4HHB"}]}}

        @staticmethod
        def raise_for_status():
            return None

    monkeypatch.setattr(
        "tooluniverse.rcsb_pdb_tool.request_with_retry",
        lambda *a, **k: _Response(),
    )
    tool = engine._get_tool_instance("get_source_organism_by_pdb_id", cache=False)
    result = tool.run({"pdb_id": "4HHB"})
    assert result["status"] == "success", result
    assert result["data"], result


def test_a_medlineplus_search_answer_says_success(engine, monkeypatch):
    xml = (
        '<?xml version="1.0"?><nlmSearchResult><count>1</count><retstart>0</retstart>'
        '<list num="1"><document url="https://medlineplus.gov/cancer.html" rank="0">'
        '<content name="title">Cancer</content>'
        "</document></list></nlmSearchResult>"
    )

    class _Response:
        status_code = 200
        text = xml
        headers = {"Content-Type": "application/xml"}

    monkeypatch.setattr(
        "tooluniverse.medlineplus_tool.requests.get", lambda *a, **k: _Response()
    )
    tool = engine._get_tool_instance(
        "MedlinePlus_search_topics_by_keyword", cache=False
    )
    result = tool.run({"term": "cancer", "db": "healthTopics", "rettype": "brief"})
    assert result["status"] == "success", result
    assert result["topics"], result


def test_a_webpage_text_answer_says_success(engine, monkeypatch):
    """``get_webpage_text_from_url``, which agents reach for constantly."""

    class _Response:
        status_code = 200
        headers = {"Content-Type": "text/plain; charset=utf-8"}
        text = "The page body."
        content = b"The page body."

        @staticmethod
        def raise_for_status():
            return None

    # public_url, not requests: #1503 routes every fetch through it so that a
    # private or loopback address is refused before a request is made.
    monkeypatch.setattr(
        "tooluniverse.url_tool.public_url.head", lambda *a, **k: _Response()
    )
    monkeypatch.setattr(
        "tooluniverse.url_tool.public_url.get", lambda *a, **k: _Response()
    )
    tool = engine._get_tool_instance("get_webpage_text_from_url", cache=False)
    result = tool.run({"url": "https://example.org/a.txt"})
    assert result["status"] == "success", result
    assert result["text"] == "The page body."


def test_a_wikipedia_answer_says_success(engine, monkeypatch):
    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "query": {
                    "pages": {
                        "1": {
                            "title": "Aspirin",
                            "extract": "Aspirin is a medication.",
                            "links": [{"title": "Salicylic acid"}],
                        }
                    }
                }
            }

        @staticmethod
        def raise_for_status():
            return None

    monkeypatch.setattr(
        "tooluniverse.wikipedia_tool.requests.get", lambda *a, **k: _Response()
    )
    tool = engine._get_tool_instance("Wikipedia_get_content", cache=False)
    result = tool.run({"title": "Aspirin"})
    assert result["status"] == "success", result
    assert result["content"], result


def test_listing_the_tools_says_success(engine):
    """No upstream to stand in for: ``list_tools`` reads the loaded registry."""
    tool = engine._get_tool_instance("list_tools", cache=False)
    tool.tooluniverse = engine
    result = tool.run({"mode": "names", "limit": 3})
    assert result["status"] == "success", result
    assert result["total_tools"] > 0, result


def test_grepping_the_tools_says_success(engine):
    tool = engine._get_tool_instance("grep_tools", cache=False)
    tool.tooluniverse = engine
    result = tool.run({"pattern": "uniprot", "limit": 3})
    assert result["status"] == "success", result
    assert result["tools"], result


@pytest.mark.parametrize("names", ["list_tools", ["list_tools", "grep_tools"]])
def test_asking_about_a_tool_says_success(engine, names):
    """One name answers with the record itself, several with a roll-up."""
    tool = engine._get_tool_instance("get_tool_info", cache=False)
    tool.tooluniverse = engine
    result = tool.run({"tool_names": names})
    assert result["status"] == "success", result


def test_a_dataset_search_answer_says_success(engine):
    pd = pytest.importorskip("pandas")
    tool = engine._get_tool_instance("dili_search", cache=False)
    tool.dataset = pd.DataFrame(
        [{"Compound Name": "acetaminophen", "vDILIConcern": "Most-DILI"}]
    )
    result = tool.run({"query": "acetaminophen"})
    assert result["status"] == "success", result
    assert result["results"], result


def test_a_uniprot_record_answer_says_success(engine, monkeypatch):
    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {"id": "UniRef90_P05067", "memberCount": 12, "entryType": "UniRef90"}

    monkeypatch.setattr(
        "tooluniverse.uniprot_tool.requests.get", lambda *a, **k: _Response()
    )
    tool = engine._get_tool_instance("UniProt_get_uniref_cluster", cache=False)
    result = tool.run({"cluster_id": "UniRef90_P05067"})
    assert result["status"] == "success", result


# The engine rule, stacked on the tool-side repair and aimed at a later version:
# a tool that never calls `with_success_status` itself still answers with a
# status, because `run_one_function` applies the same rule.


def test_the_engine_gives_a_statusless_success_its_status(engine, monkeypatch):
    tool = engine._get_tool_instance("MedlinePlus_search_topics_by_keyword", cache=False)
    monkeypatch.setattr(engine, "_get_tool_instance", lambda *a, **k: tool)
    monkeypatch.setattr(tool, "run", lambda *a, **k: {"topics": [{"title": "Asthma"}]})
    result = engine.run_one_function(
        {
            "name": "MedlinePlus_search_topics_by_keyword",
            "arguments": {"term": "asthma", "db": "healthTopics"},
        }
    )
    assert result == {"topics": [{"title": "Asthma"}], "status": "success"}


def test_the_engine_leaves_a_list_answer_a_list(engine, monkeypatch):
    tool = engine._get_tool_instance("MedlinePlus_search_topics_by_keyword", cache=False)
    monkeypatch.setattr(engine, "_get_tool_instance", lambda *a, **k: tool)
    monkeypatch.setattr(tool, "run", lambda *a, **k: [{"title": "Asthma"}])
    result = engine.run_one_function(
        {
            "name": "MedlinePlus_search_topics_by_keyword",
            "arguments": {"term": "asthma", "db": "healthTopics"},
        }
    )
    assert result == [{"title": "Asthma"}]
