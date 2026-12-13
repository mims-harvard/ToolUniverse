"""Guard: ProteomeXchange_get_dataset surfaces the dataset record it is named for.

The detail handler used to return only a ``file_count`` and a hand-written
subset of seven fields, dropping the information the tool's own description
promises -- the data files (with their FTP URIs), the dataset links, the
free-text description, keywords, submitter/lab-head contacts, the hosting
repository, the announce date and the modifications studied. Each field below
is measured against a real ProteomeXchange (PROXI) dataset payload and names
why it is the substance of a dataset record, not a lean list row.
"""

from unittest.mock import Mock

import pytest

from tooluniverse.proteomexchange_tool import ProteomeXchangeTool

pytestmark = pytest.mark.unit


# Trimmed from the live GetDataset response for PXD000001, which now redirects
# to the PROXI /datasets endpoint. Shapes preserved exactly.
_PROXI_DATASET = {
    "title": "TMT spikes - Using R and Bioconductor for proteomics data analysis",
    "description": "Expected reporter ion ratios: Erwinia peptides 1:1:1:1:1:1.",
    "species": [
        {
            "terms": [
                {"name": "taxonomy: scientific name", "value": "Erwinia carotovora"},
                {"name": "taxonomy: NCBI TaxID", "value": "554"},
            ]
        }
    ],
    "keywords": [
        {"name": "submitter keyword", "value": "spikes,TMT,Eriwinia"},
        {"name": "ProteomeXchange project tag", "value": "PRIME-XS Project"},
    ],
    "identifiers": [
        {"name": "ProteomeXchange accession number", "value": "PXD000001"},
    ],
    "instruments": [{"name": "LTQ Orbitrap Velos"}],
    "modifications": [
        {"name": "TMT6plex-126 reporter+balance reagent acylated residue"},
        {"name": "methylthiolated residue"},
    ],
    "publications": [
        {
            "terms": [
                {"name": "PubMed identifier", "value": "23692960"},
                {
                    "name": "Reference",
                    "value": "Gatto L, Christoforou A. Using R and Bioconductor "
                    "for proteomics data analysis. Biochim Biophys Acta. 2014.",
                },
            ]
        }
    ],
    "contacts": [
        {
            "terms": [
                {"name": "contact name", "value": "Laurent Gatto"},
                {"name": "contact email", "value": "lg390@cam.ac.uk"},
                {"name": "contact affiliation", "value": "University of Cambridge"},
                {"name": "dataset submitter"},
            ]
        }
    ],
    "datasetSummary": {"announceDate": "2024-10-07", "hostingRepository": "PRIDE"},
    "datasetFiles": [
        {
            "name": "Peak list file URI",
            "value": "ftp://ftp.pride.ebi.ac.uk/pride/data/archive/2012/03/"
            "PXD000001/TMT_Erwinia.mzXML",
        },
        {
            "name": "Other type file URI",
            "value": "ftp://ftp.pride.ebi.ac.uk/pride/data/archive/2012/03/"
            "PXD000001/erwinia_carotovora.fasta",
        },
    ],
    "fullDatasetLinks": [
        {
            "name": "Dataset FTP location",
            "value": "ftp://ftp.pride.ebi.ac.uk/pride/data/archive/2012/03/PXD000001",
        },
        {
            "name": "PRIDE project URI",
            "value": "http://www.ebi.ac.uk/pride/archive/projects/PXD000001",
        },
    ],
}


def _tool():
    return ProteomeXchangeTool(
        {
            "name": "ProteomeXchange_get_dataset",
            "fields": {"endpoint_type": "get_dataset"},
            "parameter": {"properties": {}},
        }
    )


def _run(monkeypatch):
    response = Mock()
    response.json.return_value = _PROXI_DATASET
    response.raise_for_status.return_value = None
    monkeypatch.setattr(
        "tooluniverse.proteomexchange_tool.requests.get",
        lambda *a, **k: response,
    )
    result = _tool().run({"px_id": "PXD000001"})
    assert result["status"] == "success"
    return result["data"]


def test_data_files_are_returned_not_only_counted(monkeypatch):
    """The FTP URIs are how a caller fetches the data the repository exists for;
    reporting only ``file_count: 2`` names nothing retrievable."""
    data = _run(monkeypatch)
    assert data["file_count"] == 2
    uris = [f["uri"] for f in data["data_files"]]
    assert len(uris) == 2
    assert all(u.startswith("ftp://") for u in uris)
    assert any("TMT_Erwinia.mzXML" in u for u in uris)


def test_dataset_links_give_the_ftp_root_and_project_page(monkeypatch):
    data = _run(monkeypatch)
    names = {link["name"] for link in data["dataset_links"]}
    assert "Dataset FTP location" in names
    assert "PRIDE project URI" in names


def test_description_keywords_and_modifications_surface(monkeypatch):
    data = _run(monkeypatch)
    assert data["description"] and "reporter ion ratios" in data["description"]
    kw_values = [k["value"] for k in data["keywords"]]
    assert "spikes,TMT,Eriwinia" in kw_values
    assert "TMT6plex-126 reporter+balance reagent acylated residue" in (
        data["modifications"]
    )


def test_contacts_carry_submitter_identity_and_role(monkeypatch):
    data = _run(monkeypatch)
    assert data["contacts"], "submitter/lab-head contacts dropped"
    submitter = data["contacts"][0]
    assert submitter["name"] == "Laurent Gatto"
    assert submitter["email"] == "lg390@cam.ac.uk"
    assert submitter["role"] == "dataset submitter"


def test_repository_and_announce_date_surface(monkeypatch):
    data = _run(monkeypatch)
    assert data["hosting_repository"] == "PRIDE"
    assert data["announce_date"] == "2024-10-07"


def test_publication_citation_accompanies_the_bare_ids(monkeypatch):
    data = _run(monkeypatch)
    pub = data["publications"][0]
    assert pub["pubmed_id"] == "23692960"
    assert pub["citation"] and "Gatto L" in pub["citation"]
