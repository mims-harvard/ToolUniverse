"""PomBase_get_gene must surface the core record fields, not only domains.

`_gene_detail` is the record tool of the PomBase family -- phenotypes, GO,
orthologs and interactions each have their own tool, so what a gene *is* has
nowhere else to come from. Before this fix it returned product, the InterPro
and TM-domain lists, deletion viability and a couple of ids, and silently
dropped the fields that identify and place the gene:

- `location`   -- chromosome, coordinates and strand (the most basic fact a
                  "detailed gene information" record carries).
- `synonyms`   -- the gene's other names with their type; cdc2 is also cdk1,
                  wee2, swo2, and resolving those lives nowhere else here.
- `feature_type` / `so_term_id` -- whether this is an mRNA gene, ncRNA, etc.
- UniProt protein functional sites: `active_sites` (catalytic residues),
  `binding_sites` (each naming its ligand) and `chains`. For a kinase like
  cdc2 the ATP-binding site is central and is NOT an InterPro domain, so the
  domain list never carried it.

Measured live on SPBC11B10.09 (cdc2, 2026-12-12): location chromosome_2
1500208-1502095 forward; five synonyms; active site at residue 134; ATP
binding at 10-18 and 33. This test drives the wrapper with that record and is
RED against the pre-fix wrapper, which emitted none of these keys.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pombase_tool import PomBaseTool

pytestmark = pytest.mark.unit

# A trimmed but faithful slice of the live cdc2 record.
CDC2_RAW = {
    "uniquename": "SPBC11B10.09",
    "name": "cdc2",
    "product": "cyclin-dependent protein kinase Cdk1/Cdc2",
    "taxonid": 4896,
    "uniprot_identifier": "P04551",
    "feature_type": "mRNA gene",
    "feature_so_termid": "SO:0000704",
    "transcript_so_termid": "SO:0000234",
    "taxonomic_distribution": "eukaryotes only, fungi and metazoa",
    "name_descriptions": ["Cell Division Cycle"],
    "location": {
        "chromosome_name": "chromosome_2",
        "start_pos": 1500208,
        "end_pos": 1502095,
        "strand": "forward",
    },
    "synonyms": [
        {"name": "cdk1", "type": "exact"},
        {"name": "wee2", "type": "obsolete_name"},
    ],
    "active_sites": [{"range": {"start": 134, "end": 134}, "assigned_by": "UniProtKB"}],
    "binding_sites": [
        {"ligand": "ATP", "range": {"start": 10, "end": 18}, "assigned_by": "UniProtKB"},
        {"ligand": "ATP", "range": {"start": 33, "end": 33}, "assigned_by": "UniProtKB"},
    ],
    "chains": [{"range": {"start": 1, "end": 297}, "assigned_by": "UniProtKB"}],
    "interpro_matches": [],
    "tm_domain_coords": [],
    "characterisation_status": "biological role published",
}


def _tool():
    return PomBaseTool(
        {"name": "PomBase_get_gene", "fields": {"endpoint_type": "gene_detail"}}
    )


@patch("tooluniverse.pombase_tool.requests.get")
def test_gene_detail_surfaces_location_synonyms_type_and_protein_sites(mock_get):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = CDC2_RAW
    mock_get.return_value = response

    data = _tool().run({"gene_id": "SPBC11B10.09"})["data"]

    # Genomic placement.
    assert data["location"] == {
        "chromosome_name": "chromosome_2",
        "start_pos": 1500208,
        "end_pos": 1502095,
        "strand": "forward",
    }

    # Identity: synonyms with type, and the gene's feature/SO type.
    assert {"name": "cdk1", "type": "exact"} in data["synonyms"]
    assert {"name": "wee2", "type": "obsolete_name"} in data["synonyms"]
    assert data["feature_type"] == "mRNA gene"
    assert data["so_term_id"] == "SO:0000704"
    assert data["name_descriptions"] == ["Cell Division Cycle"]
    assert data["taxonomic_distribution"].startswith("eukaryotes")

    # UniProt protein functional sites, with the ligand on binding sites.
    assert data["active_sites"] == [
        {"start": 134, "end": 134, "assigned_by": "UniProtKB"}
    ]
    assert {
        "start": 10,
        "end": 18,
        "assigned_by": "UniProtKB",
        "ligand": "ATP",
    } in data["binding_sites"]
    assert data["chains"] == [{"start": 1, "end": 297, "assigned_by": "UniProtKB"}]
