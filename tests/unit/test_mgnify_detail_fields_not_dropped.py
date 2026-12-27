"""MGnify single-record detail handlers must surface the fields the API answers.

Silent-failure guard. ``MGnify_get_genome`` (``_genome_detail``) and
``MGnify_get_study_detail`` (``_study_detail``) are the DETAIL tools whose
record IS the genome / study, yet each returned a thinner selection than a row
of its own sibling search handler over the same JSON:API attributes. Measured
live against the ``/genomes/{id}`` and ``/studies/{id}`` endpoints, each row
below carries a value the detail handler dropped and the reason it is the
substance of the answer. ``MGnify_list_analysis_downloads`` dropped the file
checksum that lets a fetched download be verified.

Each entry fails on the pre-fix handler, which never read the attribute.
"""

import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _tool(endpoint_type, query_mode):
    from tooluniverse.mgnify_expanded_tool import MGnifyExpandedTool

    return MGnifyExpandedTool(
        {
            "name": "x",
            "type": "MGnifyExpandedTool",
            "fields": {"endpoint_type": endpoint_type, "query_mode": query_mode},
        }
    )


# Upstream /genomes/{id} attributes, in the real JSON:API shape. Every key here
# is one the live record answers; the pre-fix _genome_detail read only a subset.
_GENOME_PAYLOAD = {
    "data": {
        "id": "MGYG000000001",
        "type": "genomes",
        "attributes": {
            "accession": "MGYG000000001",
            "type": "MAG",
            "taxon-lineage": "d__Bacteria;p__Firmicutes",
            "length": 3219617,
            "num-contigs": 137,
            "n-50": 51667,
            "gc-content": 28.3,
            "completeness": 98.59,
            "contamination": 0.7,
            "busco-completeness": 97.1,
            "num-proteins": 3182,
            "rna-5s": 88.24,
            "rna-16s": 99.74,
            "rna-23s": 99.83,
            "rna-5-8s": None,
            "rna-18s": None,
            "rna-28s": None,
            "nc-rnas": 63,
            "trnas": 20.0,
            "geographic-origin": "Europe",
            "geographic-range": ["Europe", "North America"],
            "ena-genome-accession": "GCA_900539695",
            "ena-sample-accession": "ERS370061",
            "ena-study-accession": "ERP105624",
            "ncbi-genome-accession": "GCF_X",
            "ncbi-sample-accession": "SAMN_X",
            "ncbi-study-accession": "PRJNA_X",
            "img-genome-accession": "IMG_X",
            "patric-genome-accession": "PATRIC_X",
            "pangenome-size": 3154,
            "pangenome-core-size": 1350,
            "pangenome-accessory-size": 1804,
            "num-genomes-total": 4,
            "eggnog-coverage": 93.78,
            "ipr-coverage": 86.42,
            "first-created": "2021-12-07T18:06:34.762463",
            "last-update": "2024-01-23T13:27:11.353197",
        },
    }
}

# Genome fields the detail handler dropped, each with why it matters.
_GENOME_FIELDS = {
    "busco_completeness": "second completeness estimate beside CheckM's",
    "rna_5s": "completes the MIMAG 5S/16S/23S rRNA criteria",
    "rna_16s": "MIMAG rRNA criterion",
    "rna_23s": "MIMAG rRNA criterion",
    "nc_rnas": "non-coding RNA count",
    "ena_study_accession": "ENA study the genome belongs to",
    "ncbi_genome_accession": "NCBI cross-reference to fetch the genome elsewhere",
    "ncbi_sample_accession": "NCBI BioSample cross-reference",
    "ncbi_study_accession": "NCBI BioProject cross-reference",
    "img_genome_accession": "JGI IMG cross-reference",
    "patric_genome_accession": "PATRIC/BV-BRC cross-reference",
    "num_genomes_total": "size of the species cluster",
    "first_created": "record provenance timestamp",
    "last_update": "record provenance timestamp",
}

_STUDY_PAYLOAD = {
    "data": {
        "id": "MGYS00002008",
        "type": "studies",
        "attributes": {
            "accession": "MGYS00002008",
            "study-name": "Human gut",
            "study-abstract": "An abstract.",
            "bioproject": "PRJEB1",
            "secondary-accession": "ERP104174",
            "centre-name": "EMG",
            "data-origination": "SUBMITTED",
            "public-release-date": "2018-01-01",
            "is-private": False,
            "last-update": "2024-01-01T00:00:00",
            "samples-count": 12,
        },
        "relationships": {"biomes": {"data": [{"id": "root:Host-associated:Human"}]}},
    }
}

# Study fields the detail handler dropped, each with why it matters.
_STUDY_FIELDS = {
    "secondary_accession": "ENA/SRA join key back to the raw sequencing study",
    "data_origination": "SUBMITTED vs HARVESTED provenance",
    "public_release_date": "when the study became public",
}

_DOWNLOADS_PAYLOAD = {
    "data": [
        {
            "id": "ERZ_FASTA.fasta.gz",
            "type": "downloads",
            "attributes": {
                "alias": "ERZ_FASTA.fasta.gz",
                "description": {"label": "Processed contigs", "description": "contigs"},
                "file-format": {"name": "FASTA", "extension": "fasta", "compression": True},
                "file-checksum": {"checksum": "abc123", "checksum-algorithm": "md5"},
                "group-type": "Sequence data",
            },
            "links": {"self": "https://example/ERZ_FASTA.fasta.gz"},
        }
    ],
    "meta": {"pagination": {"count": 1, "page": 1, "pages": 1}},
    "links": {},
}


class TestMGnifyDetailFieldsNotDropped(unittest.TestCase):
    def test_genome_detail_surfaces_full_attribute_set(self):
        tool = _tool("genome", "detail")
        with patch("tooluniverse.mgnify_expanded_tool.requests.get") as get:
            get.return_value = _FakeResponse(_GENOME_PAYLOAD)
            data = tool.run({"genome_id": "MGYG000000001"})["data"]
        for field, reason in _GENOME_FIELDS.items():
            self.assertIn(field, data, msg=f"{field} dropped ({reason})")
        # The two values a live record populates and the search sibling carried.
        self.assertEqual(data["rna_5s"], 88.24)
        self.assertEqual(data["ena_study_accession"], "ERP105624")
        self.assertEqual(data["busco_completeness"], 97.1)

    def test_study_detail_surfaces_secondary_accession_and_provenance(self):
        tool = _tool("study", "detail")
        with patch("tooluniverse.mgnify_expanded_tool.requests.get") as get:
            get.return_value = _FakeResponse(_STUDY_PAYLOAD)
            data = tool.run({"study_accession": "MGYS00002008"})["data"]
        for field, reason in _STUDY_FIELDS.items():
            self.assertIn(field, data, msg=f"{field} dropped ({reason})")
        self.assertEqual(data["secondary_accession"], "ERP104174")
        self.assertEqual(data["data_origination"], "SUBMITTED")

    def test_download_rows_carry_checksum(self):
        tool = _tool("analysis", "downloads")
        with patch("tooluniverse.mgnify_expanded_tool.requests.get") as get:
            get.return_value = _FakeResponse(_DOWNLOADS_PAYLOAD)
            rows = tool.run({"analysis_id": "MGYA00585482"})["data"]
        self.assertEqual(rows[0]["file_checksum"], "abc123")
        self.assertEqual(rows[0]["checksum_algorithm"], "md5")


if __name__ == "__main__":
    unittest.main()
