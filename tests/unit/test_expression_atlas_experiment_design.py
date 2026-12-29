"""Expression Atlas gene searches say what the experiments they list are.

The per-gene searches answer with an accession and a measurement and nothing
about the study behind it. Its design -- how many assays, on which platform,
across which variables -- is in the experiment catalogue the tool already
downloads, and every accession a gene search returns is in it. The two search
tools declared ``experimental_factors``, ``technology_type`` and ``kingdom``
and emitted none of them, and reported ``num_assays: null`` on every row.
"""

import json
import time
from unittest.mock import patch

import pytest

from tooluniverse import expression_atlas_tool as gxa

pytestmark = pytest.mark.unit

CATALOGUE = {
    "experiments": [
        {
            "experimentAccession": "E-1",
            "rawExperimentType": "RNASEQ_MRNA_DIFFERENTIAL",
            "experimentDescription": "Airway cells in asthma",
            "species": "Homo sapiens",
            "kingdom": "animals",
            "lastUpdate": "24-01-2025",
            "numberOfAssays": 18,
            "technologyType": ["RNA-Seq mRNA"],
            "experimentalFactors": ["disease", "genotype"],
        },
        {
            "experimentAccession": "E-2",
            "rawExperimentType": "MICROARRAY_1COLOUR_MRNA_DIFFERENTIAL",
            "experimentDescription": "Breast carcinoma versus normal breast",
            "species": "Homo sapiens",
            "kingdom": "animals",
            "lastUpdate": "23-01-2025",
            "numberOfAssays": 9,
            "technologyType": ["Microarray 1-colour mRNA"],
            "experimentalFactors": ["disease"],
        },
    ]
}

BASELINE = {
    "columnHeaders": [{"factorValue": t} for t in ("brain", "liver")],
    "profiles": {
        "rows": [
            {
                "id": "E-1",
                "name": "Airway cells",
                "experimentType": "RNASEQ_MRNA_BASELINE",
                "expressions": [{"value": 2.0}, {"value": 1.0}],
                "expressionUnit": "tpms",
            }
        ]
    },
}


def contrast(accession):
    return {
        "experimentAccession": accession,
        "experimentType": "RNASEQ_MRNA_DIFFERENTIAL",
        "experimentName": f"Study {accession}",
        "species": "homo sapiens",
        "bioentityName": "TP53",
        "comparison": "'tumor' vs 'normal'",
        "foldChange": 2.0,
        "pValue": 0.001,
        "regulation": "UP",
    }


DIFFERENTIAL = {"results": [contrast("E-1"), contrast("E-2")]}


class Answer:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise gxa.requests.exceptions.HTTPError(response=self)


@pytest.fixture
def atlas(monkeypatch):
    """The service, with a catalogue that knows the design of E-1 and E-2."""
    monkeypatch.setattr(gxa, "_CATALOGUE", gxa._Catalogue())
    monkeypatch.setattr(gxa, "CATALOGUE_EXTRA_WAIT", 5)
    gxa._ROWS.clear()
    asked = []
    failing = set()
    slow_gene_search = []

    def get(url, params=None, **_):
        path = url.split("/json/")[1]
        asked.append(path)
        if path in failing:
            raise gxa.requests.exceptions.ReadTimeout("slow")
        if path == "experiments":
            return Answer(CATALOGUE)
        if slow_gene_search:
            time.sleep(slow_gene_search[0])
        if path == "baseline_experiments":
            return Answer(BASELINE)
        return Answer(DIFFERENTIAL)

    def run(operation, **arguments):
        tool = gxa.ExpressionAtlasTool(
            {"name": "x", "fields": {"operation": operation}}
        )
        return tool.run(arguments)

    run.asked, run.failing, run.slow_gene_search = asked, failing, slow_gene_search
    with patch.object(gxa.requests, "get", get):
        yield run


DESIGN = {
    "num_assays": 18,
    "last_update": "24-01-2025",
    "experimental_factors": ["disease", "genotype"],
    "technology_type": ["RNA-Seq mRNA"],
    "kingdom": "animals",
}


def design_of(row):
    return {key: row.get(key) for key in DESIGN}


def test_a_differential_search_says_what_each_experiment_measured(atlas):
    """18 assays of RNA-Seq across disease and genotype, not num_assays: null."""
    data = atlas("search_differential_experiments", gene="TP53")["data"]
    first = next(e for e in data["experiments"] if e["experiment_accession"] == "E-1")
    assert design_of(first) == DESIGN
    second = next(e for e in data["experiments"] if e["experiment_accession"] == "E-2")
    assert second["technology_type"] == ["Microarray 1-colour mRNA"]
    assert second["num_assays"] == 9
    assert "design_note" not in data


def test_an_experiment_search_for_a_gene_says_the_same(atlas):
    """The same rows, reached by the other tool, carried the same nulls."""
    data = atlas("search_experiments", gene="TP53")["data"]
    first = next(e for e in data["experiments"] if e["experiment_accession"] == "E-1")
    assert design_of(first) == DESIGN


def test_an_unread_catalogue_is_null_and_says_so_not_an_empty_list(atlas):
    """[] means the experiment records none; it must not mean 'not read'."""
    atlas.failing.add("experiments")
    data = atlas("search_differential_experiments", gene="TP53")["data"]
    assert design_of(data["experiments"][0]) == dict.fromkeys(DESIGN)
    assert "did not arrive in time" in data["design_note"]


def test_the_catalogue_download_starts_before_the_gene_search(atlas):
    """A gene search takes 15-50 s; asked for after it, the list never arrived."""
    atlas.slow_gene_search.append(0.5)
    with patch.object(gxa, "CATALOGUE_EXTRA_WAIT", 0):
        data = atlas("search_differential_experiments", gene="TP53")["data"]
    assert atlas.asked[0] == "experiments"
    assert design_of(data["experiments"][0]) == DESIGN


def test_baseline_rows_keep_their_design(atlas):
    """The one path that already filled these fields still does."""
    data = atlas("get_baseline_expression", gene="TP53")["data"]
    assert design_of(data["baseline_experiments"][0]) == DESIGN


def test_the_design_fields_are_the_ones_the_schema_declares():
    """A declared field the wrapper never writes is the defect being fixed."""
    tools = json.loads(
        (gxa.__file__.rsplit("/", 1)[0] + "/data/expression_atlas_tools.json")
        and open(
            gxa.__file__.rsplit("/", 1)[0] + "/data/expression_atlas_tools.json"
        ).read()
    )
    for name, key in (
        ("ExpressionAtlas_search_experiments", "experiments"),
        ("ExpressionAtlas_search_differential", "experiments"),
        ("ExpressionAtlas_get_baseline", "baseline_experiments"),
    ):
        config = next(t for t in tools if t["name"] == name)
        schema = config["return_schema"]["oneOf"][0]["properties"]
        assert set(DESIGN) <= set(schema[key]["items"]["properties"])
        assert "design_note" in schema
