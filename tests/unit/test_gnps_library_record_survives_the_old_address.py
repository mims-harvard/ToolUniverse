"""GNPS_get_library_record still answers when external.gnps2.org does not.

GNPS2 calls external.gnps2.org deprecated and names library.gnps2.org instead,
whose record is thinner. Answers recorded on 2026-12-28, peaks and InChI cut.
"""

import json

import pytest
import requests

from tooluniverse.gnps_tool import GNPSTool

pytestmark = pytest.mark.unit

ID = "CCMSLIB00005435737"
OLD = {
    "annotations": [
        {
            "Compound_Name": "Lovastatin M+H; Mevinolin annotated in standard",
            "Ion_Source": "LC-ESI",
            "Compound_Source": "Commercial",
            "Instrument": "Orbitrap",
            "PI": "Dorrestein",
            "Data_Collector": "lfnothias",
            "Adduct": "M+H",
            "Precursor_MZ": "405.264",
            "Charge": "1",
            "CAS_Number": " ",
            "Pubmed_ID": " ",
            "Smiles": "CC[C@H](C)C(=O)O",
            "INCHI": "InChI=1S/C24H36O5",
            "INCHI_AUX": "PCZOHLXUXFIOCF-BXMDZJJMSA-N",
            "SpectrumID": ID,
            "Ion_Mode": "Positive",
        }
    ],
    "spectruminfo": {
        "spectrum_id": ID,
        "ms_level": "2",
        "library_membership": "GNPS-LIBRARY",
    },
}
NEW = {
    "ambiguous_annotation": False,
    "annotations": [
        {
            "Adduct": "[M+H]+",
            "Charge": "1",
            "Compound_Name": "Lovastatin annotated in standard",
            "INCHI": "InChI=1S/C24H36O5",
            "InChIKey_smiles": "PCZOHLXUXFIOCF-BXMDZJJMSA-N",
            "Ion_Mode": "Positive",
            "Precursor_MZ": "405.2635507040909",
            "Smiles": "O[C@@H]1C[C@H]",
            "SpectrumID": ID,
            "library_membership": "GNPS-LIBRARY",
        }
    ],
    "spectruminfo": {"spectrum_id": ID, "peaks_json": "[[79.054581, 22167.0]]"},
}


def _response(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = (
        body.encode() if isinstance(body, str) else json.dumps(body).encode()
    )
    return response


def _run(monkeypatch, old, new):
    hosts = []

    def get(url, **kwargs):
        hosts.append(url.split("/")[2])
        answer = old if hosts[-1] == "external.gnps2.org" else new
        if isinstance(answer, Exception):
            raise answer
        return _response(*answer)

    monkeypatch.setattr("tooluniverse.gnps_tool.requests.get", get)
    tool = GNPSTool({"fields": {"endpoint_type": "get_library_record"}})
    return tool.run({"spectrum_id": ID}), hosts


def test_the_fuller_record_is_used_while_its_address_answers(monkeypatch):
    result, hosts = _run(monkeypatch, (200, OLD), (200, NEW))
    assert hosts == ["external.gnps2.org"]
    assert result["data"]["pi"] == "Dorrestein"
    assert "fields_not_provided" not in result["metadata"]


@pytest.mark.parametrize(
    "old",
    [requests.exceptions.ConnectionError("gone"), (503, "down"), (200, "<html>moved")],
)
def test_the_new_address_answers_and_names_what_it_lacks(monkeypatch, old):
    result, hosts = _run(monkeypatch, old, (200, NEW))
    assert hosts == ["external.gnps2.org", "library.gnps2.org"]
    data = result["data"]
    assert data["inchi_key"] == "PCZOHLXUXFIOCF-BXMDZJJMSA-N"
    assert data["library_membership"] == "GNPS-LIBRARY"
    assert data["precursor_mz"] == "405.2635507040909"
    missing = result["metadata"]["fields_not_provided"]
    assert missing == [
        "ion_source",
        "instrument",
        "compound_source",
        "pi",
        "data_collector",
        "cas_number",
        "pubmed_id",
        "ms_level",
    ]
    assert all(data[field] is None for field in missing)


def test_a_missing_record_and_an_outage_read_differently(monkeypatch):
    unknown = (404, {"SpectrumID": ID, "error": "not found"})
    result, _ = _run(monkeypatch, (404, "<h1>Not Found</h1>"), unknown)
    assert "No GNPS library record found" in result["error"]

    result, _ = _run(monkeypatch, (503, "down"), (503, "down"))
    assert result["status"] == "error"
    assert "503" in result["error"]
