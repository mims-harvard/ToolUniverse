"""ENCODE, GEO and UCSC epigenomics tools: "nothing found" only when that is so."""

import json
from pathlib import Path

import pytest

from tooluniverse import epigenomics_tool
from tooluniverse.epigenomics_tool import EpigenomicsTool, UCSCEpigenomicsTool

pytestmark = pytest.mark.unit

CONFIG = Path(epigenomics_tool.__file__).parent / "data" / "epigenomics_tools.json"
TOOLS = {t["name"]: t for t in json.loads(CONFIG.read_text(encoding="utf-8"))}
TERM = "biosample_ontology.term_name"
ORGAN = "biosample_ontology.organ_slims"

EXPERIMENTS = [
    {"assay_title": "Histone ChIP-seq", "target.label": "H3K27ac", TERM: "K562"},
    {"assay_title": "WGBS", TERM: "motor neuron", ORGAN: "brain"},
    {"assay_title": "RRBS", TERM: "K562"},
    {"assay_title": "Hi-C", TERM: "HCT116"},
    {"assay_title": "in situ Hi-C", TERM: "K562"},
]


class Reply:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.headers = body, status, {}
        self.text = json.dumps(body)

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.fixture
def encode(monkeypatch):
    """A small ENCODE: exact-match filters, facets over the matching rows."""
    calls = []

    def get(url, params=None, **kwargs):
        calls.append(params)
        rows = [
            r
            for r in EXPERIMENTS
            if all(
                r.get(f) == params[f] for f in r.keys() | {TERM, ORGAN} if f in params
            )
        ]
        facets = [
            {
                "field": field,
                "terms": [
                    {"key": r[field], "doc_count": 1} for r in rows if field in r
                ],
            }
            for field in (TERM, ORGAN, "target.label", "assay_title")
        ]
        graph = [
            {
                "accession": "ENCSR1",
                "biosample_ontology": {"term_name": r[TERM]},
                "date_released": "2020-01-01",
            }
            for r in rows[: params["limit"]]
        ]
        body = {"total": len(rows), "@graph": graph, "facets": facets}
        return Reply(body, 200 if rows else 404)

    monkeypatch.setattr(epigenomics_tool, "_request_with_backoff", get)
    return calls


def test_a_name_in_the_wrong_case_is_corrected_and_disclosed(encode):
    out = EpigenomicsTool(TOOLS["ENCODE_search_histone_experiments"]).run(
        {"histone_mark": "h3k27ac", "biosample": "k562"}
    )
    assert out["data"]["total"] == 1
    assert out["metadata"]["corrected_filters"] == {
        "k562": "K562",
        "h3k27ac": "H3K27ac",
    }


def test_an_organ_given_as_biosample_is_explained(encode):
    tool = EpigenomicsTool(TOOLS["ENCODE_search_methylation_experiments"])
    out = tool.run({"biosample_term_name": "brain"})
    assert out["data"]["total"] == 0
    assert "organ='brain'" in out["metadata"]["organ_hint"]
    assert out["metadata"]["values_with_results"][TERM] == ["motor neuron"]
    assert tool.run({"organ": "brain"})["data"]["total"] == 1


def test_an_empty_answer_names_the_assays_that_do_have_results(encode):
    out = EpigenomicsTool(TOOLS["ENCODE_search_hic_experiments"]).run(
        {"assay_type": "Hi-C", "biosample_term_name": "K562"}
    )
    assert out["data"]["total"] == 0
    assert out["metadata"]["values_with_results"]["assay_title"] == ["in situ Hi-C"]


def test_a_match_costs_one_request_that_names_its_fields(encode):
    out = EpigenomicsTool(TOOLS["ENCODE_search_methylation_experiments"]).run(
        {"assay_type": "RRBS"}
    )
    assert len(encode) == 1
    assert "date_released" in encode[0]["field"]
    row = out["data"]["experiments"][0]
    assert row["date_released"] == "2020-01-01"
    assert row["biosample_term_name"] == "K562"


@pytest.mark.parametrize(
    "arguments,assembly",
    [
        ({}, "GRCh38"),
        ({"organism": "mouse"}, "mm10"),
        ({"assembly": "hg38"}, "GRCh38"),
        ({"assembly": "hg19"}, "hg19"),
    ],
)
def test_annotation_assembly_follows_the_organism(encode, arguments, assembly):
    EpigenomicsTool(TOOLS["ENCODE_search_annotations"]).run(arguments)
    assert encode[0]["assembly"] == assembly
    assert "annotation_type" in encode[0]["field"]


@pytest.mark.parametrize(
    "geo_id,uid",
    [
        ("GSE291249", "200291249"),
        ("gsm8842614", "308842614"),
        ("GPL570", "100000570"),
        ("GDS507", "507"),
        ("200291249", "200291249"),
    ],
)
def test_geo_details_take_the_accession_the_searches_return(monkeypatch, geo_id, uid):
    record = {"accession": "GSE291249", "title": "t"}
    asked = []

    def get(url, params=None, **kwargs):
        asked.append(params["id"])
        return Reply({"result": {uid: record}})

    monkeypatch.setattr(epigenomics_tool, "_request_with_backoff", get)
    out = EpigenomicsTool(TOOLS["GEO_get_dataset_details"]).run({"geo_id": geo_id})
    assert asked == [uid]
    assert out["data"]["accession"] == "GSE291249"


def test_ucsc_refusal_says_where_the_track_exists(monkeypatch):
    body = {"error": "can not find track=encRegTfbsClustered name for endpoint"}
    asked = []

    def get(url, params, timeout):
        asked.append(params["genome"])
        return Reply(body, 400)

    monkeypatch.setattr(epigenomics_tool.requests, "get", get)
    out = UCSCEpigenomicsTool(TOOLS["UCSC_get_tf_binding_clusters"]).run(
        {"genome": "GRCm38", "chrom": "chr11", "start": 1, "end": 2}
    )
    assert asked == ["mm10"]
    assert out["status"] == "error"
    assert "hg38 and hg19" in out["error"]


def test_a_cut_list_of_values_gives_its_total(encode, monkeypatch):
    many = [
        {"assay_title": "Histone ChIP-seq", "target.label": "H3K9ac", TERM: f"cell {n}"}
        for n in range(30)
    ]
    monkeypatch.setitem(globals(), "EXPERIMENTS", many)
    out = EpigenomicsTool(TOOLS["ENCODE_search_histone_experiments"]).run(
        {"histone_mark": "h3k9ac", "biosample": "zzz"}
    )
    meta = out["metadata"]
    assert len(meta["values_with_results"][TERM]) == 25
    assert meta["values_with_results_total"][TERM] == 30
    # The note agrees with what the metadata says was done.
    assert meta["corrected_filters"] == {"h3k9ac": "H3K9ac"}
    note = str(out)
    assert "corrected_filters was changed" in note
    assert "applied as given" not in note
