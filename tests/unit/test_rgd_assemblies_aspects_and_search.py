"""RGD: assembly keys, annotation aspects, species search and unknown IDs."""

import json
from pathlib import Path

import pytest

from tooluniverse.rgd_tool import RGDTool

CONFIGS = {
    c["name"]: c
    for c in json.loads(
        (Path(__file__).parents[2] / "src/tooluniverse/data/rgd_tools.json").read_text()
    )
}


class _Response:
    def __init__(self, payload=None, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


def _tool(name, answer):
    tool = RGDTool(CONFIGS[name])
    calls = []

    def get(url, params=None, timeout=None):
        calls.append((url, params))
        return answer(url, params)

    tool.session.get = get
    return tool, calls


@pytest.mark.parametrize(
    "key,name",
    [
        (380, "GRCr8"),
        (372, "mRatBN7.2"),
        (360, "Rnor_6.0"),
        (239, "GRCm39"),
        (35, "GRCm38"),
        (18, "MGSCv37"),
        (38, "GRCh38"),
    ],
)
def test_assembly_is_named_as_rgd_names_it(key, name):
    # Names from https://rest.rgd.mcw.edu/rgdws/maps/{1,2,3}
    tool, _ = _tool(
        "RGD_get_qtls_in_region", lambda u, p: _Response([{"rgdId": 1, "symbol": "Q"}])
    )
    out = tool.run({"chromosome": "10", "start": 1, "stop": 2, "map_key": key})
    assert name in out["metadata"]["assembly"]


def test_configs_do_not_call_rnor6_rn7():
    text = json.dumps(CONFIGS)
    assert "360=rat Rnor_6.0" in text
    assert "360=rat rn7" not in text and "360 for rat rn7" not in text


def test_unknown_assembly_key_is_not_an_empty_region():
    for name in ("RGD_get_qtls_in_region", "RGD_resolve_symbol_or_region"):
        tool, _ = _tool(name, lambda u, p: _Response([]))
        out = tool.run({"chromosome": "10", "start": 1, "stop": 2, "map_key": 999})
        assert out["status"] == "error" and "372=" in out["error"]


ANNOTATIONS = [
    {"aspect": "P", "term": "apoptotic process", "termAcc": "GO:0006915"},
    {"aspect": "W", "term": "p53 signaling pathway", "termAcc": "PW:0000718"},
    {"aspect": "N", "term": "abnormal thymus", "termAcc": "MP:0000703"},
    {"aspect": "E", "term": "benzene", "termAcc": "CHEBI:16716"},
]


@pytest.mark.parametrize(
    "aspect,accessions",
    [
        ("pathway", ["PW:0000718"]),
        ("W", ["PW:0000718"]),
        ("phenotype", ["MP:0000703"]),
        ("P", ["GO:0006915"]),
    ],
)
def test_aspect_selects_the_ontology_it_names(aspect, accessions):
    tool, _ = _tool("RGD_get_annotations", lambda u, p: _Response(ANNOTATIONS))
    out = tool.run({"rgd_id": "3889", "aspect": aspect})
    assert [a["term_acc"] for a in out["data"]] == accessions
    assert out["metadata"]["aspect_counts"] == {
        "Biological Process": 1,
        "Pathway": 1,
        "Mammalian Phenotype": 1,
        "Chemical-Gene Interaction": 1,
    }


def test_unknown_aspect_is_refused():
    tool, _ = _tool("RGD_get_annotations", lambda u, p: _Response(ANNOTATIONS))
    assert tool.run({"rgd_id": "3889", "aspect": "Q"})["status"] == "error"


def test_search_lets_the_service_filter_by_species():
    page = {
        "total": 787,
        "results": [
            {
                "category": "gene_search_result",
                "species": "Rattus norvegicus",
                "curie": "RGD:2915",
                "symbol": "Ins1",
            }
        ],
    }
    tool, calls = _tool("RGD_search_genes", lambda u, p: _Response(page))
    out = tool.run({"query": "insulin", "limit": 1})
    assert calls[0][1]["species"] == "Rattus norvegicus"
    assert calls[0][1]["category"] == "gene_search_result"
    assert out["metadata"]["total_alliance_results"] == 787
    assert out["metadata"]["next_offset"] == 1


def test_unknown_gene_is_said_to_be_unknown():
    def answer(url, params):
        return _Response([]) if "/orthologs/" in url else _Response(status=500)

    for name, args in (
        ("RGD_get_gene", {"rgd_id": "99999999"}),
        ("RGD_get_orthologs", {"rgd_id": "99999999"}),
        ("RGD_resolve_symbol_or_region", {"symbol": "nosuch"}),
    ):
        tool, _ = _tool(name, answer)
        out = tool.run(args)
        assert out["status"] == "error" and "RGD has no gene" in out["error"], name


@pytest.mark.parametrize(
    "aspect,prefix",
    [("L", "CMO"), ("M", "MMO"), ("X", "XCO"), ("V", "VT"), ("S", "RS")],
)
def test_qtl_and_strain_aspects_are_not_refused(aspect, prefix):
    """RGD:61434, a blood-pressure QTL, carries L/M/X/V/S annotations.

    The first version of the aspect check knew only the gene aspects, so asking
    a QTL record for its clinical measurements was refused as an unknown
    aspect although RGD answers it.
    """
    annotations = [
        {"aspect": "L", "termAcc": "CMO:0000003", "term": "blood pressure"},
        {"aspect": "M", "termAcc": "MMO:0000046", "term": "telemetry"},
        {"aspect": "X", "termAcc": "XCO:0000148", "term": "salt diet"},
        {"aspect": "V", "termAcc": "VT:0000183", "term": "blood pressure trait"},
        {"aspect": "S", "termAcc": "RS:0000345", "term": "SHR"},
        {"aspect": "D", "termAcc": "DOID:10763", "term": "hypertension"},
    ]
    tool, _ = _tool("RGD_get_annotations", lambda u, p: _Response(annotations))
    result = tool.run({"rgd_id": "61434", "aspect": aspect})
    assert result["status"] == "success"
    assert [a["term_acc"].split(":")[0] for a in result["data"]] == [prefix]
