"""A second request, a fallback or an outage page must not become an answer.

The species filters of #1486 ask a second question of several services: which
rows carry no organism, which organisms a service lists, whether a clade exists.
Each of those only ever narrows or refuses, so a failure that goes unnoticed
turns into a confident wrong answer -- records of the wrong species reported as
the right ones, or "this service holds nothing for you" during an outage.
"""

import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import tooluniverse
from tooluniverse.tool_registry import get_tool_class_lazy

pytestmark = pytest.mark.unit

DATA = Path(tooluniverse.__file__).parent / "data"

# A page a failing service serves with HTTP 200 instead of its data.
OUTAGE_PAGE = (
    "<!doctype html><html><head><title>503 Service Unavailable</title></head>"
    "<body><h1>The service is temporarily unavailable</h1></body></html>"
)


def _run(config_file, name, arguments, answer):
    """Run a tool whose requests are answered by ``answer(url, params)``.

    ``answer`` returns a body, or a ``(body, status_code, content_type)`` triple
    for a reply that is not a healthy JSON one. Returns the result and the
    requests that were sent.
    """
    configs = json.loads((DATA / config_file).read_text())
    config = next(one for one in configs if one["name"] == name)
    sent = []

    def request(_self, *args, **kwargs):
        url = kwargs["url"] if "url" in kwargs else args[1]
        params = kwargs.get("json") or kwargs.get("params") or {}
        sent.append((url, params))
        body = answer(url, params)
        status, content_type = 200, "application/json"
        if isinstance(body, tuple):
            body, status, content_type = body
        text = body if isinstance(body, str) else json.dumps(body)
        response = MagicMock(status_code=status, text=text, url=url)
        response.headers = {"content-type": content_type}
        response.json.side_effect = lambda: json.loads(text)
        response.raise_for_status.side_effect = lambda: None
        return response

    with patch("requests.sessions.Session.request", request):
        result = get_tool_class_lazy(config["type"])(config).run(arguments)
    return result, sent


# --- ArrayExpress -----------------------------------------------------------


def test_arrayexpress_does_not_read_an_outage_page_as_the_word_search():
    """The word fallback is the second request and had no content-type check."""
    searched = []

    def answer(url, params):
        if "/ena/taxonomy/" in url:
            return []
        searched.append(params["query"])
        if len(searched) == 1:  # nothing is filed under this organism
            return {"hits": [], "totalHits": 0, "isTotalHitsExact": True}
        return OUTAGE_PAGE, 200, "text/html;charset=utf-8"

    result, _ = _run(
        "arrayexpress_tools.json",
        "arrayexpress_search_experiments",
        {"keywords": "limb", "species": "Ambystoma mexicanum"},
        answer,
    )
    assert len(searched) == 2
    assert result["status"] == "error" and "non-JSON" in result["error"]


# --- Pathway Commons --------------------------------------------------------

HEADER = "PARTICIPANT_A\tINTERACTION_TYPE\tPARTICIPANT_B"
GRAPH = "\n".join([HEADER, "CDK2\tinteracts-with\tCCNA2", "ACD\tin-complex-with\tDKC1"])


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("PathwayCommons_get_neighborhood", {"gene": "CDK2"}),
        ("PathwayCommons_paths_between", {"genes": ["CDK2", "TP53"]}),
    ],
)
@pytest.mark.parametrize(
    "broken", [(OUTAGE_PAGE, 200, "text/html"), ("", 502, "text/html")]
)
def test_pathway_commons_will_not_label_unfiled_rows_with_the_organism(
    name, arguments, broken
):
    """Without the second answer every row filed under no organism -- 5,230 of
    CDK2's interactions -- came back as the mouse's, with no note."""

    def answer(_url, params):
        return broken if params["organism"] == "0" else GRAPH

    result, sent = _run(
        "pathwaycommons_tools.json", name, {**arguments, "organism": "mouse"}, answer
    )
    assert len(sent) == 2
    assert result["status"] == "error"
    assert "second request" in result["error"] and "10090" in result["error"]


# --- SIGNOR ------------------------------------------------------------------

PHP_ERROR = (
    "<br />\n<b>Fatal error</b>:  Uncaught TypeError: pg_fetch_all(): Argument #1 "
    "($result) must be of type PgSql\\Result, bool given in getData.php:419\n"
    "Stack trace:\n#0 getData.php(419): pg_fetch_all()\n#1 {main}\n  thrown in"
)


@pytest.mark.parametrize("page", [PHP_ERROR, OUTAGE_PAGE])
@pytest.mark.parametrize("organism", ["human", 9606, "mouse", "rat"])
def test_signor_reports_its_own_failure_for_an_organism_it_holds(page, organism):
    """It answered "SIGNOR has no data for organism 9606. It holds human
    (9606)...", which contradicts itself."""
    result, _ = _run(
        "signor_tools.json",
        "SIGNOR_get_interactions",
        {"entity_id": "P04637", "organism": organism},
        lambda _url, _params: page,
    )
    assert result["status"] == "error"
    assert "web page instead of data" in result["error"]
    assert "has no data for organism" not in result["error"]


@pytest.mark.parametrize("page", [PHP_ERROR, OUTAGE_PAGE])
def test_signor_still_names_the_organisms_it_holds_for_another(page):
    result, _ = _run(
        "signor_tools.json",
        "SIGNOR_get_interactions",
        {"entity_id": "P04637", "organism": "dog"},
        lambda _url, _params: page,
    )
    assert result["status"] == "error"
    assert "no data for organism 9615" in result["error"]
    assert "human (9606), mouse (10090), rat (10116)" in result["error"]


def test_signor_does_not_read_a_page_as_a_connecting_sub_network():
    """'<br />' is not '<!', so the page went to the TSV parser as data."""
    result, _ = _run(
        "signor_tools.json",
        "SIGNOR_connect_proteins",
        {"proteins": ["P04637", "P38398"]},
        lambda _url, _params: PHP_ERROR,
    )
    assert result["status"] == "error" and not result.get("data")
    assert "web page instead of data" in result["error"]


def test_signor_does_not_read_a_page_as_a_pathway():
    result, _ = _run(
        "signor_tools.json",
        "SIGNOR_get_pathway",
        {"pathway_id": "SIGNOR-AD"},
        lambda _url, _params: OUTAGE_PAGE,
    )
    assert result["status"] == "error" and not result.get("data")
    assert "web page instead of data" in result["error"]


# --- g:Profiler, Reactome, PANTHER: a list that only ever refuses -------------


@pytest.mark.parametrize(
    "broken", [(OUTAGE_PAGE, 200, "text/html"), ([], 200, "application/json")]
)
def test_gprofiler_does_not_refuse_a_target_it_could_not_check(broken):
    def answer(url, params):
        if url.endswith("organisms_list/"):
            return broken
        return {"result": [{"incoming": "TP53", "ortholog_ensg": "N/A"}]}

    result, _ = _run(
        "gprofiler_tools.json",
        "gProfiler_find_orthologs",
        {"gene_list": "TP53", "target_organism": "mmusculus"},
        answer,
    )
    assert result["status"] == "success"
    assert result["metadata"]["genes_without_ortholog"] == ["TP53"]


@pytest.mark.parametrize(
    "broken", [(OUTAGE_PAGE, 200, "text/html"), ([], 200, "application/json")]
)
def test_reactome_does_not_refuse_a_species_it_could_not_check(broken):
    def answer(url, _params):
        if url.endswith("/species/all"):
            return broken
        return [{"stId": "R-MMU-1660499", "speciesName": "Mus musculus"}]

    result, _ = _run(
        "reactome_interactors_tools.json",
        "ReactomeInteractors_get_entity_pathways",
        {"entity_id": "R-HSA-199420", "species": "mouse"},
        answer,
    )
    assert result["status"] == "success" and len(result["data"]) == 1


@pytest.mark.parametrize(
    "broken",
    [
        (OUTAGE_PAGE, 200, "text/html"),
        ({"search": {"output": {"genomes": {"genome": []}}}}, 200, "application/json"),
    ],
)
def test_panther_does_not_refuse_a_target_it_could_not_check(broken):
    def answer(url, _params):
        if url.endswith("supportedgenomes"):
            return broken
        return {"search": {"mapping": {"mapped": {"id": "P04637"}}}}

    result, _ = _run(
        "panther_tools.json",
        "PANTHER_ortholog",
        {"gene_id": "P04637", "target_organism": "yeast"},
        answer,
    )
    assert result["status"] == "success"
    assert result["data"]["total_mappings"] == 0


# --- Dfam ---------------------------------------------------------------------


def test_dfam_will_not_search_a_clade_it_could_not_check():
    """Without the check Dfam drops the filter and returns all 30,646 families."""

    def answer(url, _params):
        if "/taxa/" in url:
            return OUTAGE_PAGE, 200, "text/html"
        return {"total_count": 30646, "results": [{"accession": "DF000000001"}]}

    result, _ = _run(
        "dfam_tools.json", "Dfam_search_families", {"clade": "40674"}, answer
    )
    assert result["status"] == "error" and "did not say whether" in result["error"]


# --- MSigDB -------------------------------------------------------------------


def test_msigdb_does_not_report_an_outage_as_a_missing_gene_set():
    """A page from every endpoint was reported as "not found in MSigDB".

    A body that is not JSON is how MSigDB once said "not in this collection",
    so it still lets the human-then-mouse fallback go on; what it may not do is
    end as a statement about the data when no endpoint ever answered with data.
    """

    def urlopen(request, timeout=None):
        return io.BytesIO(OUTAGE_PAGE.encode())

    def answer(url, _params):
        return OUTAGE_PAGE, 200, "text/html"

    with patch("urllib.request.urlopen", urlopen):
        result, _ = _run(
            "msigdb_tools.json",
            "MSigDB_get_geneset",
            {"geneSetName": "HALLMARK_APOPTOSIS"},
            answer,
        )
    assert result["status"] == "error"
    assert "not JSON" in result["error"] and "not found" not in result["error"]


def test_msigdb_still_falls_back_to_mouse_when_human_answers_with_a_page():
    """The weaker signal must keep working: only an all-page run is a failure."""
    payload = json.dumps({"MP_SET": {"geneSymbols": ["Braf"]}}).encode()

    def urlopen(request, timeout=None):
        if "/mouse/" in request.full_url:
            return io.BytesIO(payload)
        return io.BytesIO(OUTAGE_PAGE.encode())

    with patch("urllib.request.urlopen", urlopen):
        result, _ = _run(
            "msigdb_tools.json",
            "MSigDB_get_geneset",
            {"geneSetName": "MP_SET"},
            lambda _url, _params: {},
        )
    assert result["status"] == "success"
    assert result["metadata"]["species"] == "mouse"
    assert result["data"]["MP_SET"]["geneSymbols"] == ["Braf"]


def test_msigdb_still_reports_a_gene_set_no_endpoint_has():
    def urlopen(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 400, "", {}, None)

    def answer(url, _params):
        return {}

    with patch("urllib.request.urlopen", urlopen):
        result, _ = _run(
            "msigdb_tools.json",
            "MSigDB_get_geneset",
            {"geneSetName": "NO_SUCH_SET"},
            answer,
        )
    assert result["status"] == "error" and "not found in MSigDB" in result["error"]
