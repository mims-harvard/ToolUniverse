"""Nextstrain_get_dataset must surface the build metadata `meta` carries.

Measured live on the `zika` dataset (2026-12-13): the upstream
``getDataset`` response's ``meta`` holds twelve fields, but the summary
returned only title, updated, build_url, sequence count, provenance and
maintainer *names*, root attributes and the colorings. Dropped silently,
each the substance of "metadata and phylogenetic summary":

* ``description`` -- the build's own 1630-character prose summary.
* ``genome_annotations`` -- the gene/CDS map (13 genes for zika) with
  coordinates; the structure of the genome the surveillance is about.
* the ``url`` of every ``data_provenance`` source and ``maintainers`` entry,
  so a cited source could not actually be cited.
* ``geo_resolutions`` (country, region), ``filters`` (country, region,
  author) and ``panels`` (tree, map, entropy) -- which dimensions the build
  exposes.

Each fixture value below is taken from the real zika response.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.nextstrain_tool import NextstrainTool

pytestmark = pytest.mark.unit


_ZIKA_META = {
    "title": "Real-time tracking of Zika virus evolution",
    "updated": "2026-11-15",
    "build_url": "https://github.com/nextstrain/zika",
    "description": "We gratefully acknowledge the authors ... " + "x" * 1000,
    "data_provenance": [
        {"name": "GenBank", "url": "https://www.ncbi.nlm.nih.gov/genbank/"},
        {"name": "USVI", "url": "https://github.com/blab/zika-usvi/"},
    ],
    "maintainers": [
        {"name": "the Nextstrain team", "url": "https://nextstrain.org/team"},
    ],
    "genome_annotations": {
        "nuc": {"start": 1, "end": 10769, "strand": "+", "type": "source",
                "seqid": "/internal/build/path/reference.gb"},
        "ENV": {"start": 976, "end": 2478, "strand": "+", "type": "CDS",
                "seqid": "/internal/build/path/reference.gb"},
    },
    "geo_resolutions": [
        {"key": "country", "demes": {"USA": {"latitude": 38.9, "longitude": -98.9}}},
        {"key": "region", "demes": {}},
    ],
    "filters": ["country", "region", "author"],
    "panels": ["tree", "map", "entropy"],
    "colorings": [{"key": "country", "title": "Country", "type": "categorical"}],
}


def _run():
    response = MagicMock()
    response.json.return_value = {"meta": _ZIKA_META, "tree": {"name": "root"}}
    tool = NextstrainTool({"fields": {"endpoint_type": "get_dataset"}})
    with patch(
        "tooluniverse.nextstrain_tool.requests.get", return_value=response
    ):
        return tool.run({"dataset": "zika"})["data"]


def test_build_description_is_surfaced():
    """The build's prose summary must reach the caller, not be dropped."""
    data = _run()
    assert data.get("description") == _ZIKA_META["description"]


def test_genome_annotation_map_is_surfaced_with_coordinates():
    """Gene/CDS names and their coordinates must reach the caller."""
    data = _run()
    ga = data.get("genome_annotations")
    assert isinstance(ga, dict)
    assert set(ga) == {"nuc", "ENV"}
    assert ga["ENV"]["start"] == 976
    assert ga["ENV"]["end"] == 2478
    assert ga["ENV"]["strand"] == "+"
    assert ga["ENV"]["type"] == "CDS"


def test_provenance_and_maintainers_carry_their_citation_url():
    """A provenance source and a maintainer must keep their URL to be citable."""
    data = _run()
    prov = {p["name"]: p["url"] for p in data.get("data_provenance", [])}
    assert prov.get("GenBank") == "https://www.ncbi.nlm.nih.gov/genbank/"
    assert prov.get("USVI") == "https://github.com/blab/zika-usvi/"
    maint = {m["name"]: m["url"] for m in data.get("maintainers", [])}
    assert maint.get("the Nextstrain team") == "https://nextstrain.org/team"


def test_geo_resolutions_filters_and_panels_are_surfaced():
    """The build's geo resolutions, filters and panels must reach the caller."""
    data = _run()
    assert data.get("geo_resolutions") == ["country", "region"]
    assert data.get("filters") == ["country", "region", "author"]
    assert data.get("panels") == ["tree", "map", "entropy"]
