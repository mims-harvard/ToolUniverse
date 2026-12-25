"""Searches that answered "nothing found", or labelled a hit wrongly, although
the service holds the record. All answers are replayed; no network."""

from unittest.mock import patch

import pytest

from tooluniverse import (
    bioimage_archive_tool,
    biogridorcs_tool,
    biothings_gateway_tool,
    hagr_tool,
    hubmap_sample_tool,
    lipidmaps_tool,
    swisslipids_tool,
    t3db_tool,
)

pytestmark = pytest.mark.unit


class Answer:
    def __init__(self, payload=None, status=200, text=""):
        self.payload, self.status_code, self.text = payload, status, text

    def json(self):
        if self.payload is None:
            raise ValueError("not JSON")
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


# --- BioThings -------------------------------------------------------------
@pytest.fixture
def biothings():
    """An API without a default search field, like DDInter."""
    asked = []
    matching = {
        '_id:"warfarin"^100 OR *:"warfarin"': 864,
        # "*" alone gives the 15 records that mention the id, not the record.
        '_id:"MONDO:0010329"^100 OR *:"MONDO:0010329"': 16,
        '*:"SCN1A" AND *:"autism"': 10,
        "drug_a.name:warfarin": 523,
    }

    def get(url, params=None, timeout=None):
        if url.endswith("/metadata/fields"):
            return Answer({"drug_a": {}, "drug_a.name": {}, "drug_b.name": {}})
        asked.append(params["q"])
        total = matching.get(params["q"], 0)
        return Answer({"total": total, "hits": [{"_id": "x"}] if total else []})

    biothings_gateway_tool.BioThingsGatewayTool._field_names.clear()
    tool = biothings_gateway_tool.BioThingsGatewayTool(
        {"name": "BioThings_query", "fields": {"operation": "query"}}
    )
    with patch.object(biothings_gateway_tool.requests, "get", get):
        yield lambda q: tool.run({"api": "ddinter", "q": q}), asked


@pytest.mark.parametrize(
    "q,total",
    [("warfarin", 864), ("MONDO:0010329", 16), ("SCN1A autism", 10)],
)
def test_a_plain_term_is_searched_in_every_field(biothings, q, total):
    query, _ = biothings
    metadata = query(q)["metadata"]
    assert metadata["total_matching"] == total
    assert metadata["query"] == q
    assert metadata["query_sent"] != q
    assert metadata["next_skip"] == 1


def test_a_field_the_api_lacks_is_an_error_and_not_zero_hits(biothings):
    query, _ = biothings
    result = query("drug.nme:some name")
    assert result["status"] == "error"
    assert "drug.nme" in result["error"]


def test_a_correct_field_without_hits_stays_an_empty_success(biothings):
    query, asked = biothings
    result = query("drug_a.name:zzzz")
    assert result["status"] == "success"
    assert result["data"] == []
    assert asked == ["drug_a.name:zzzz"]


# --- HuBMAP ----------------------------------------------------------------
@pytest.mark.parametrize(
    "organ,codes",
    [
        ("kidney", ["LK", "RK"]),
        ("Left Kidney", ["LK"]),
        ("Kidney (Left)", ["LK"]),
        ("lk", ["LK"]),
        ("lungs", ["LL", "RL"]),
        ("lymph node", ["LY"]),
        ("elbow", []),
    ],
)
def test_organ_names_become_codes(organ, codes):
    assert hubmap_sample_tool.organ_codes(organ) == codes


def test_organ_labels_follow_hubmap():
    names = hubmap_sample_tool.ORGAN_CODE_NAMES
    assert names["LN"] == "Left Knee"
    assert names["RN"] == "Right Knee"
    assert names["LU"] == "Left Ureter"


def test_an_organ_hubmap_does_not_have_is_an_error():
    tool = hubmap_sample_tool.HuBMAPSampleTool(
        {"name": "x", "fields": {"operation": "search_samples"}}
    )
    with patch.object(hubmap_sample_tool.requests, "post") as post:
        result = tool.run({"organ": "elbow"})
    assert result["status"] == "error" and "LK Left Kidney" in result["error"]
    post.assert_not_called()


# --- LIPID MAPS ------------------------------------------------------------
LIPIDS = (
    "LM_ID\tCOMMON_NAME\tSYSTEMATIC_NAME\tFORMULA\tMASS\tCATEGORY\tMAIN_CLASS\t"
    "SUB_CLASS\tABBREV\n"
    "LMST01010002\t25-hydroxy-cholesterol(d3)\tcholest-5-en-3beta,25-diol(d3)\t"
    "C27H43D3O2\t405.3686\tSterol Lipids [ST]\tSterols [ST01]\tCholesterols\t-\n"
    "LMST01010001\tCholesterol\tcholest-5-en-3beta-ol\tC27H46O\t386.3549\t"
    "Sterol Lipids [ST]\tSterols [ST01]\tCholesterols\tST 27:1;O\n"
)


def lipid_search(name, table):
    def get(url, params=None, timeout=None, headers=None):
        return Answer(text=table) if params else Answer(text="[]")

    tool = lipidmaps_tool.LipidMapsTool(
        {"name": "x", "fields": {"context": "compound", "input_item": "abbrev"}}
    )
    with patch.object(lipidmaps_tool.requests, "get", get):
        return tool.run({"input_value": name})


def test_a_lipid_name_is_found():
    result = lipid_search("cholesterol", LIPIDS)
    assert [r["lm_id"] for r in result["data"]] == ["LMST01010001", "LMST01010002"]
    assert result["data"][1]["sys_name"] == "cholest-5-en-3beta,25-diol(d3)"
    assert result["data"][1]["abbrev"] is None
    assert result["metadata"]["input_item"] == "name"


def test_a_page_that_is_no_table_is_an_error():
    assert lipid_search("cholesterol", "<html>wait</html>")["status"] == "error"


# --- HAGR ------------------------------------------------------------------
def hagr(operation, rows, **arguments):
    tool = hagr_tool.HAGRTool({"name": "x", "fields": {"operation": operation}})
    with patch.object(hagr_tool, "_load_dataset", return_value=rows):
        return tool.run(arguments)


def test_a_drug_is_found_under_the_name_drugage_uses():
    rows = [{"compound_name": "Rapamycin"}, {"compound_name": "Metformin"}]
    synonyms = Answer(
        {"InformationList": {"Information": [{"Synonym": ["Sirolimus", "Rapamycin"]}]}}
    )
    with patch.object(hagr_tool.requests, "post", return_value=synonyms):
        result = hagr("drugage_compound", rows, compound="sirolimus")
    assert result["total_matches"] == 1
    assert result["matched_synonym"] == "Rapamycin"


def test_failed_synonym_lookup_is_said():
    failure = hagr_tool.requests.exceptions.ConnectionError()
    with patch.object(hagr_tool.requests, "post", side_effect=failure):
        result = hagr("drugage_compound", [], compound="sirolimus")
    assert "could not be looked up" in result["error"]


def test_whole_words_come_before_names_that_only_contain_the_letters():
    names = ["Blue-naped mousebird", "House mouse", "Mousebird"]
    rows = [{"Common name": n, "Genus": "g", "Species": n} for n in names]
    records = hagr("anage_species", rows, species="mouse")["records"]
    assert records[0]["Common name"] == "House mouse"
    assert len(records) == 3


# --- SwissLipids -----------------------------------------------------------
@pytest.mark.parametrize("operation", ["get_lipid", "get_children"])
def test_an_outage_is_not_reported_as_a_missing_lipid(operation):
    tool = swisslipids_tool.SwissLipidsTool(
        {"name": "x", "fields": {"operation": operation}}
    )
    down = Answer(status=500, text="error")
    with patch.object(swisslipids_tool.requests, "get", return_value=down):
        error = tool.run({"entity_id": "SLM:000001193"})["error"]
    assert "HTTP 500" in error and "No SwissLipids" not in error


# --- BioImage Archive ------------------------------------------------------
def bioimage(action, payload, **arguments):
    urls = []

    def get(url, params=None, timeout=None):
        urls.append(url)
        return Answer(payload)

    tool = bioimage_archive_tool.BioImageArchiveTool(
        {"name": "x", "fields": {"action": action}}
    )
    with patch.object(bioimage_archive_tool.requests, "get", get):
        return tool.run(arguments), urls[0]


def test_study_search_stays_inside_the_image_archive():
    _, url = bioimage("search", {"hits": []}, query="cell")
    assert url.endswith("/BioImages/search")
    _, url = bioimage("search", {"hits": []}, query="cell", all_biostudies=True)
    assert url.endswith("/v1/search")


def test_organism_and_method_are_read_from_the_subsections():
    study = {
        "accno": "S-BIAD634",
        "section": {
            "type": "Study",
            "attributes": [{"name": "Title", "value": "Nuclei"}],
            "subsections": [
                {"attributes": [{"name": "Organism", "value": "Homo sapiens"}]},
                [{"attributes": [{"name": "Organism", "value": "Mus musculus"}]}],
                {"attributes": [{"name": "Imaging method", "value": "fluorescence"}]},
            ],
        },
    }
    data = bioimage("get_study", study, accession="S-BIAD634")[0]["data"]
    assert data["title"] == "Nuclei"
    assert data["organism"] == "Homo sapiens; Mus musculus"
    assert data["imaging_method"] == "fluorescence"


# --- BioGRID ORCS ----------------------------------------------------------
def test_not_only_hits_asks_for_all_screens(monkeypatch):
    monkeypatch.setenv("BIOGRID_ACCESS_KEY", "test")
    tool = biogridorcs_tool.BioGRIDORCSTool(
        {"name": "x", "fields": {"operation": "get_gene_screens"}}
    )
    sent = {}

    def request(path, params):
        sent.update(params)
        return {"__data__": []}

    monkeypatch.setattr(tool, "_request", request)
    tool.run({"gene_id": 7157, "hits_only": False})
    assert sent["hit"] == "all"


# --- T3DB ------------------------------------------------------------------
def test_every_toxin_keeps_the_name_of_its_own_row():
    rows = "".join(
        f'<tr><td><a href="/toxins/T3D{i:04}">T3D{i:04}</a></td>'
        + ("" if i == 2 else f'<td class="name"><strong>Toxin {i}</strong></td>')
        + "</tr>"
        for i in range(1, 13)
    )
    tool = t3db_tool.T3DBTool(
        {"name": "x", "fields": {"endpoint_type": "search_toxins"}}
    )
    page = Answer(text=rows + '<a href="/unearth/q?page=2&amp;query=x">2</a>')
    with patch.object(tool.session, "get", return_value=page):
        result = tool.run({"query": "x"})
    assert len(result["data"]) == 12
    assert result["data"][1] == {"id": "T3D0002", "name": None}
    assert result["data"][2] == {"id": "T3D0003", "name": "Toxin 3"}
    assert result["metadata"]["next_page"] == 2


def test_long_toxin_texts_arrive_whole():
    text = "a" * 900
    xml = f"<compound><description>{text}</description></compound>"
    tool = t3db_tool.T3DBTool({"name": "x", "fields": {"endpoint_type": "get_toxin"}})
    with patch.object(tool.session, "get", return_value=Answer(text=xml)):
        data = tool.run({"toxin_id": "T3D0001"})["data"]
    assert data["description"] == text
