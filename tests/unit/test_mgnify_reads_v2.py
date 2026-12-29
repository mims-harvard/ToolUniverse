"""MGnify's API v1 is frozen and failing; v2 answers, with less.

Taxonomy, GO and InterPro counts and the file lists come from v2 without loss.
The other tools ask v1 first and name what v2 leaves out when it has to answer.
Answers recorded on 2026-12-28 from www.ebi.ac.uk/metagenomics, shortened.
"""

import gzip
import json
from pathlib import Path

import jsonschema
import pytest
import requests

from tooluniverse import mgnify_tool
from tooluniverse.mgnify_expanded_tool import MGnifyExpandedTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parents[2] / "src/tooluniverse/data"
CONFIGS = {
    tool["name"]: tool
    for name in ("mgnify_expanded_tools.json", "mgnify_tools.json")
    for tool in json.loads((DATA / name).read_text())
}
FTP = "https://ftp.ebi.ac.uk/pub/databases/metagenomics/mgnify_results/"


def _file(kind, label, name, group="Functional analysis"):
    return {
        "file_type": kind,
        "download_type": group,
        "short_description": label,
        "long_description": label,
        "alias": name,
        "url": FTP + name,
    }


V5_FILES = [
    _file("fasta", "Processed contigs", "ERZ1.fasta.gz", "Sequence data"),
    _file("csv", "InterPro summary", "ERZ1_InterPro.csv"),
    _file("csv", "Complete GO annotation", "ERZ1_GO.csv"),
    _file("other", "antiSMASH annotation", "ERZ1_antismash.gbk.gz"),
]
V6_FILES = [
    _file("tsv", "InterPro Identifier counts", "ERZ2_interpro_summary.tsv.gz"),
    _file("tsv", "GO Term counts", "ERZ2_go_summary.tsv.gz"),
]
V4_FILES = [_file("tsv", "InterPro matches", "SRR1_InterPro.tsv.gz")]


def _analysis(version, files):
    return {
        "accession": "MGYA1",
        "study_accession": "MGYS1",
        "experiment_type": "Assembly",
        "pipeline_version": version,
        "downloads": files,
    }


GO_CSV = (
    b'"GO:0055114","oxidation-reduction process","biological_process","1507"\n'
    b'"GO:0006355","regulation of transcription, DNA-templated",'
    b'"biological_process","478"\n'
    b'"GO:0006412","translation","biological_process","360"\n'
)
IPR_CSV = b'"360","IPR036388","Winged helix-like DNA-binding domain superfamily"\n'
# mtime=0: gzip writes the current time into its header, and these blobs are
# parametrize arguments, so the time ends up in the test ids. Two processes
# collecting this module a second apart then disagree about which tests exist,
# and pytest-xdist refuses to run at all ("Different tests were collected
# between gw1 and gw2") -- a whole job red, with no failing test to point at.
# With mtime=0 the bytes are a function of the data alone.
GO_TSV = gzip.compress(
    b"go\tterm\tcategory\tcount\nGO:0016020\tmembrane\tcellular_component\t77630\n",
    mtime=0,
)
IPR_TSV = gzip.compress(
    b"interpro_accession\tdescription\tcount\n"
    b"IPR027417\tP-loop containing nucleoside triphosphate hydrolase\t170622\n",
    mtime=0,
)
SAMPLE = {
    "accession": "SAMEA2620950",
    "ena_accessions": ["ERS490163", "SAMEA2620950"],
    "sample_title": "TARA_20100715T1539Z",
    "biome": None,
    "updated_at": "2026-12-09T18:04:41.012Z",
    "metadata": {
        "lat": "-34.8901",
        "lon": "18.0459",
        "country": "",
        "host_tax_id": "",
        "sample_alias": "TARA_B000000477",
        "environment_biome": "marine biome (ENVO:00000447)",
    },
}
GENOME = {
    "accession": "MGYG000000001",
    "ena_study_accession": "ERP105624",
    "length": 3221717,
    "num_contigs": 129,
    "num_genomes_total": 3,
    "n_50": 47870,
    "gc_content": 28.24,
    "type": "Isolate",
    "completeness": 99.97,
    "contamination": 0.26,
    "taxon_lineage": "d__Bacteria;p__Bacillota",
    "updated_at": "2026-10-01T12:29:35.833Z",
    "geographic_origin": "Europe",
    "geographic_range": None,
}
STUDY = {
    "accession": "MGYS00002008",
    "ena_accessions": ["ERP104174", "PRJEB22493"],
    "title": "EMG produced TPA metagenomics assembly",
    "biome": {"lineage": "root:Environmental:Aquatic:Marine:Oceanic"},
    "updated_at": "2026-12-10T18:36:57.192Z",
    "metadata": {"study_description": "The APY assembly", "center_name": "EMBL-EBI"},
}
ANALYSIS_ROW = {
    "experiment_type": "Assembly",
    "study_accession": "MGYS00002008",
    "accession": "MGYA00367547",
    "run": None,
    "sample": {
        "accession": "SAMEA2619952",
        "ena_accessions": ["SAMEA2619952", "ERS488747"],
    },
    "assembly": {"accession": "ERZ833316"},
    "pipeline_version": "V4.1",
}


def _response(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return response


def _run(monkeypatch, name, arguments, routes, v1=None):
    """Run a tool; routes maps the end of an address to its answer.

    v1 is what the old API does: an answer, or by default a refused connection.
    """
    asked = []

    def get(url, params=None, **kwargs):
        asked.append((url, params))
        if "/api/v1/" in url:
            if v1 is None:
                raise requests.exceptions.ConnectionError("turned off")
            return _response(*v1)
        for end, answer in routes.items():
            if url.endswith(end):
                return _response(*answer)
        raise AssertionError(f"unexpected address {url}")

    def http_get(url, headers=None, timeout=30):
        response = get(url.partition("?")[0], url.partition("?")[2])
        response.raise_for_status()
        try:
            return response.json()
        except ValueError:
            return {"raw": response.text}

    monkeypatch.setattr("tooluniverse.mgnify_expanded_tool.requests.get", get)
    monkeypatch.setattr("tooluniverse.mgnify_expanded_tool.time.sleep", lambda s: None)
    monkeypatch.setattr(mgnify_tool, "_http_get", http_get)
    config = CONFIGS[name]
    tool = getattr(mgnify_tool, config["type"], MGnifyExpandedTool)(config)
    result = tool.run(arguments)
    if result["status"] == "success":
        jsonschema.validate(result["data"], config["return_schema"])
    return result, asked


def test_taxonomy_keeps_rank_and_hierarchy(monkeypatch):
    body = {
        "count": 26,
        "items": [
            {"count": 2, "description": None, "organism": "Bacteria|5.0"},
            {
                "count": 3,
                "description": None,
                "organism": "Bacteria::Acidobacteria|5.0",
            },
        ],
    }
    result, asked = _run(
        monkeypatch,
        "MGnify_get_taxonomy",
        {"analysis_id": "MGYA00585482", "page": 2, "page_size": 2},
        {"/api/v2/analyses/MGYA00585482/annotations/taxonomies__ssu": (200, body)},
    )
    assert asked[0][1] == {"page": 2, "page_size": 2}
    assert result["data"][1] == {
        "organism_id": "Bacteria::Acidobacteria",
        "name": "Acidobacteria",
        "rank": "phylum",
        "domain": "Bacteria",
        "count": 3,
        "lineage": "Bacteria::Acidobacteria",
        "pipeline_version": "5.0",
        "hierarchy": {
            "super kingdom": "Bacteria",
            "kingdom": "",
            "phylum": "Acidobacteria",
        },
    }
    metadata = result["metadata"]
    assert (metadata["total_results"], metadata["total_pages"]) == (26, 13)
    assert metadata["next_page"] == 3
    assert metadata["next_url"].endswith("page=3&page_size=2")
    assert "note" not in metadata


def test_a_v6_taxon_without_a_number_is_not_counted_as_zero(monkeypatch):
    lineage = "sk__Archaea;k__;p__Candidatus_Diapherotrites"
    result, _ = _run(
        monkeypatch,
        "MGnify_get_taxonomy",
        {"analysis_id": "MGYA1"},
        {
            "taxonomies__ssu": (
                200,
                {"count": 1, "items": [{"count": 0, "organism": lineage}]},
            ),
            "/analyses/MGYA1": (200, _analysis("V6.1", [])),
        },
    )
    row = result["data"][0]
    assert row["count"] is None
    assert (row["rank"], row["name"]) == ("phylum", "Candidatus_Diapherotrites")
    assert row["domain"] == "Archaea"
    assert row["pipeline_version"] == "6.1"
    assert "SILVA-SSU" in result["metadata"]["note"]


@pytest.mark.parametrize(
    "name, version, files, table, first",
    [
        (
            "MGnify_get_go_terms",
            "V5",
            V5_FILES,
            GO_CSV,
            {
                "go_id": "GO:0055114",
                "description": "oxidation-reduction process",
                "count": 1507,
                "category": "biological_process",
            },
        ),
        (
            "MGnify_get_go_terms",
            "V6",
            V6_FILES,
            GO_TSV,
            {
                "go_id": "GO:0016020",
                "description": "membrane",
                "count": 77630,
                "category": "cellular_component",
            },
        ),
        (
            "MGnify_get_interpro",
            "V5",
            V5_FILES,
            IPR_CSV,
            {
                "interpro_id": "IPR036388",
                "description": "Winged helix-like DNA-binding domain superfamily",
                "count": 360,
            },
        ),
        (
            "MGnify_get_interpro",
            "V6",
            V6_FILES,
            IPR_TSV,
            {
                "interpro_id": "IPR027417",
                "description": "P-loop containing nucleoside triphosphate hydrolase",
                "count": 170622,
            },
        ),
    ],
)
def test_counts_come_from_the_published_table(
    monkeypatch, name, version, files, table, first
):
    ending = ("_GO.csv", "_go_summary.tsv.gz")
    if "interpro" in name:
        ending = ("_InterPro.csv", "_interpro_summary.tsv.gz")
    result, _ = _run(
        monkeypatch,
        name,
        {"analysis_id": "MGYA1"},
        {
            "/analyses/MGYA1": (200, _analysis(version, files)),
            ending[version == "V6"]: (200, table),
        },
    )
    assert result["data"][0] == first
    assert result["metadata"]["source_file"].startswith(FTP)


def test_counts_are_paged_and_a_quoted_comma_stays_in_its_name(monkeypatch):
    result, _ = _run(
        monkeypatch,
        "MGnify_get_go_terms",
        {"analysis_id": "MGYA1", "page": 2, "page_size": 1},
        {
            "/analyses/MGYA1": (200, _analysis("V5", V5_FILES)),
            "_GO.csv": (200, GO_CSV),
        },
    )
    (row,) = result["data"]
    assert row["description"] == "regulation of transcription, DNA-templated"
    metadata = result["metadata"]
    assert (metadata["total_results"], metadata["next_page"]) == (3, 3)


@pytest.mark.parametrize("answer", [(503, b"down"), (200, b"<html>a,b,c,d</html>")])
def test_a_failing_table_is_an_error(monkeypatch, answer):
    result, _ = _run(
        monkeypatch,
        "MGnify_get_go_terms",
        {"analysis_id": "MGYA1"},
        {"/analyses/MGYA1": (200, _analysis("V5", V5_FILES)), "_GO.csv": answer},
    )
    assert result["status"] == "error"


def test_no_published_counts_is_said_and_not_shown_as_nothing_found(monkeypatch):
    result, _ = _run(
        monkeypatch,
        "MGnify_get_go_terms",
        {"analysis_id": "MGYA1"},
        {"/analyses/MGYA1": (200, _analysis("V6.1", []))},
    )
    assert result["data"] == []
    assert "published no go counts" in result["metadata"]["note"]


def test_old_pipelines_have_interpro_counts_only_in_v1(monkeypatch):
    attributes = {"accession": "IPR003362", "count": 64755, "description": "Sugar"}
    page = {
        "data": [{"id": "IPR003362", "attributes": attributes}],
        "meta": {"pagination": {"page": 1, "pages": 182, "count": 546}},
    }
    routes = {"/analyses/MGYA1": (200, _analysis("V4", V4_FILES))}
    arguments = {"analysis_id": "MGYA1", "page_size": 3}

    result, _ = _run(monkeypatch, "MGnify_get_interpro", arguments, routes, (200, page))
    assert result["data"][0]["count"] == 64755
    assert result["metadata"]["total_results"] == 546

    result, _ = _run(monkeypatch, "MGnify_get_interpro", arguments, routes)
    assert result["status"] == "error"
    assert "SRR1_InterPro.tsv.gz" in result["error"]


def test_downloads_give_the_file_itself(monkeypatch):
    result, _ = _run(
        monkeypatch,
        "MGnify_list_analysis_downloads",
        {"analysis_id": "MGYA1", "page_size": 3, "page": 2},
        {"/analyses/MGYA1": (200, _analysis("V5", V5_FILES))},
    )
    (row,) = result["data"]
    assert row["file_id"] == "ERZ1_antismash.gbk.gz"
    assert (row["file_format"], row["extension"]) == ("GenBank", "gbk")
    assert row["compression"] is True
    assert row["download_url"] == FTP + "ERZ1_antismash.gbk.gz"
    assert result["metadata"]["total_results"] == 4


FALLBACKS = [
    (
        "MGnify_get_genome",
        {"genome_id": "MGYG000000001"},
        {"/api/v2/genomes/MGYG000000001": (200, GENOME)},
        {"busco_completeness", "ncbi_sample_accession", "first_created"},
    ),
    (
        "MGnify_search_genomes",
        {"taxonomy": "Bacteroides"},
        {"/api/v2/genomes/": (200, {"count": 137, "items": [GENOME]})},
        {"num_proteins", "rna_16s", "trnas", "pangenome_size"},
    ),
    (
        "MGnify_list_biomes",
        {"lineage": "root:Host-associated"},
        {
            "/api/v2/biomes/": (
                200,
                {"count": 1, "items": [{"biome_name": "Human", "lineage": "root:H"}]},
            )
        },
        {"samples_count"},
    ),
    (
        "MGnify_get_study_detail",
        {"study_accession": "MGYS00002008"},
        {
            "/api/v2/studies/MGYS00002008": (200, STUDY),
            "/samples/": (200, {"count": 136, "items": [SAMPLE]}),
        },
        {"data_origination", "public_release_date"},
    ),
    (
        "MGnify_get_samples",
        {"sample_accession": "ERS490163"},
        {"/api/v2/samples/ERS490163": (200, SAMPLE)},
        {"host_tax_id", "geo_loc_name", "collection_date"},
    ),
    (
        "MGnify_search_studies",
        {"search": "gut"},
        {"/api/v2/studies/": (200, {"count": 1, "items": [{**STUDY, "metadata": {}}]})},
        {"study-abstract", "samples-count", "centre-name"},
    ),
    (
        "MGnify_list_analyses",
        {"study_accession": "MGYS00002008"},
        {
            "/api/v2/studies/MGYS00002008/analyses/": (
                200,
                {"count": 497, "items": [ANALYSIS_ROW]},
            )
        },
        {"analysis-summary", "complete-time"},
    ),
]


@pytest.mark.parametrize(
    "v1", [None, (500, b"<h1>Error</h1>"), (200, b"<html>v2</html>")]
)
@pytest.mark.parametrize("name, arguments, routes, missing", FALLBACKS)
def test_v2_answers_when_v1_does_not_and_names_what_it_lacks(
    monkeypatch, name, arguments, routes, missing, v1
):
    result, _ = _run(monkeypatch, name, arguments, routes, v1)

    assert result["status"] == "success", result.get("error")
    assert result["data"]
    metadata = result["metadata"]
    assert metadata["api_version"] == "v2"
    assert missing <= set(metadata["fields_not_provided"])
    rows = result["data"] if isinstance(result["data"], list) else [result["data"]]
    for field in metadata["fields_not_provided"]:
        assert not rows[0].get("attributes", rows[0]).get(field)


@pytest.mark.parametrize("name, arguments, routes, missing", FALLBACKS)
def test_an_outage_of_both_is_an_error(monkeypatch, name, arguments, routes, missing):
    down = dict.fromkeys(routes, (503, b"down"))
    result, _ = _run(monkeypatch, name, arguments, down)
    assert result["status"] == "error"


def test_v2_values_keep_the_names_v1_gave_them(monkeypatch):
    def data(index):
        return _run(monkeypatch, *FALLBACKS[index][:3])[0]["data"]

    genome = data(0)
    assert (genome["n50"], genome["taxonomy"]) == (47870, "d__Bacteria;p__Bacillota")
    assert genome["geographic_range"] == []
    study = data(3)
    assert (study["bioproject"], study["secondary_accession"]) == (
        "PRJEB22493",
        "ERP104174",
    )
    assert study["samples_count"] == 136
    sample = data(4)[0]
    assert (sample["sample_accession"], sample["biosample"]) == (
        "ERS490163",
        "SAMEA2620950",
    )
    assert sample["latitude"] == -34.8901
    analysis = data(6)[0]
    assert analysis["attributes"]["pipeline-version"] == "4.1"
    assert analysis["relationships"]["sample"]["data"]["id"] == "ERS488747"


@pytest.mark.parametrize(
    "taxonomy, search",
    [
        ("Bacteroides", "__Bacteroides;"),
        ("Bacteroides thetaiotaomicron", "s__Bacteroides thetaiotaomicron"),
        ("g__Bacteroides", "g__Bacteroides"),
    ],
)
def test_a_genome_search_finds_the_taxon_and_not_names_that_contain_it(
    monkeypatch, taxonomy, search
):
    _, asked = _run(
        monkeypatch, "MGnify_search_genomes", {"taxonomy": taxonomy}, FALLBACKS[1][2]
    )
    assert asked[-1][1]["search"] == search


def test_the_answer_of_v1_says_that_its_data_is_frozen(monkeypatch):
    body = {"data": [], "meta": {"pagination": {"count": 0, "page": 1, "pages": 1}}}
    result, asked = _run(
        monkeypatch, "MGnify_search_studies", {"search": "gut"}, {}, (200, body)
    )
    assert len(asked) == 1
    assert result["metadata"]["api_version"] == "v1"
    assert "frozen" in result["metadata"]["note"]


def test_study_and_biome_together_need_v1(monkeypatch):
    result, _ = _run(
        monkeypatch,
        "MGnify_get_samples",
        {"study_accession": "MGYS1", "biome": "root:Engineered"},
        {},
    )
    assert result["status"] == "error"
    assert "cannot combine" in result["error"]
