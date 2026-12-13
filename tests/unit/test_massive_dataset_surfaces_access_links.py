"""Guard: MassIVE_get_dataset must surface the dataset access links.

The ProXI dataset detail record carries a ``datasetLink`` block holding the
MassIVE landing-page URI and the FTP download location -- i.e. how a caller
actually reaches the raw data. The wrapper used to parse title/species/
instruments/contacts/publications/modifications and drop ``datasetLink``
entirely, so a successful get_dataset call told the caller nothing about where
the data lives. Restoring the old behaviour (no ``dataset_links`` key) turns
every assertion below red.
"""

from typing import Any

from tooluniverse.massive_tool import MassIVETool

# Real ProXI shape (abridged) for a dataset detail response: datasetLink is a
# flat list of CV-param dicts, confirmed live for MSV000079514.
_DETAIL = {
    "accession": [{"name": "MassIVE dataset identifier", "value": "MSV000079514"}],
    "title": "Chromosome 22 proteome",
    "species": [[{"name": "taxonomy: scientific name", "value": "Homo sapiens"}]],
    "instruments": [{"name": "instrument model", "value": "LTQ Orbitrap"}],
    "contacts": [[{"name": "contact name", "value": "A. Pandey"}]],
    "publications": [[{"name": "PubMed identifier", "value": "24669763"}]],
    "modifications": [{"name": "Oxidation"}],
    "datasetLink": [
        {
            "cvLabel": "MS",
            "name": "MassIVE dataset URI",
            "accession": "MS:1002488",
            "value": "https://massive.ucsd.edu/ProteoSAFe/QueryMSV?id=MSV000079514",
        },
        {
            "cvLabel": "MS",
            "name": "Dataset FTP location",
            "accession": "MS:1002852",
            "value": "ftp://massive.ucsd.edu/x01/MSV000079514",
        },
    ],
}


class _Response:
    def __init__(self, payload: Any) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self._payload


def test_get_dataset_surfaces_uri_and_ftp_location(monkeypatch) -> None:
    monkeypatch.setattr(
        "tooluniverse.massive_tool.requests.get",
        lambda *a, **k: _Response(_DETAIL),
    )
    result = MassIVETool({"fields": {"operation": "get_dataset"}}).run(
        {"accession": "MSV000079514"}
    )

    assert result["status"] == "success"
    data = result["data"]
    # The access links block must be surfaced, not dropped.
    assert "dataset_links" in data, "datasetLink block dropped from the record"
    links = {entry["name"]: entry["value"] for entry in data["dataset_links"]}
    assert (
        links["MassIVE dataset URI"]
        == "https://massive.ucsd.edu/ProteoSAFe/QueryMSV?id=MSV000079514"
    )
    assert links["Dataset FTP location"] == "ftp://massive.ucsd.edu/x01/MSV000079514"
    # The previously surfaced fields must keep working.
    assert data["title"] == "Chromosome 22 proteome"
    assert data["accessions"] == ["MSV000079514"]
