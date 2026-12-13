"""Guard: PubChemBioAssay_get_assay surfaces the readout definitions, the
cross-references, and the target's protein identifier.

The tool's description promises "the complete detailed description" of an assay.
Measured live against PubChem's /assay/aid/<AID>/description/JSON, the wrapper
dropped three substantive blocks from that description:

* ``results`` - the readout (TID) definitions naming and describing every
  activity column of the assay (e.g. "DR EC50 uM", "Activity Summary") with its
  unit and active/total-concentration flags. Without them the columns of the
  sibling concise-activity-table tool are uninterpretable TID numbers.
  (AID 1234 -> 9 definitions, AID 504466 -> 40.)
* ``xref`` - the assay's cross-references: its publication (``pmid``), related
  assays (``aid``), source URLs and target genes. AID 1234 carries PMID 14711389.
* the target's protein identifier. The wrapper read only ``mol_id.gi`` and so
  dropped the id on protein_accession-keyed targets (AID 1259393's target is
  ``protein_accession: EAW81333.1``) along with the organism and taxonomy id.

Behavioural guard (mocked payload); on origin/main the output has no ``results``
or ``xref`` key and the target has no ``protein_accession``, which is what makes
it red there.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pubchem_bioassay_tool import PubChemBioAssayTool

pytestmark = pytest.mark.unit


def _tool():
    return PubChemBioAssayTool(
        {"name": "PubChemBioAssay_get_assay", "fields": {"endpoint": "get_assay"}}
    )


def _response(payload):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    return response


_DESCR = {
    "aid": {"id": 1234},
    "name": "Redox Cycling H2O2 Generation EC50 Confirmation",
    "aid_source": {
        "db": {
            "name": "University of Pittsburgh MLSC",
            "source_id": {"str": "HMS1303_FP"},
            "date": {"std": {"year": 2018, "month": 12, "day": 18}},
        }
    },
    "description": ["desc"],
    "protocol": ["proto"],
    "comment": ["note"],
    "results": [
        {"tid": 1, "name": "Qualifier", "description": ["q"], "type": 4},
        {
            "tid": 2,
            "name": "DR EC50 uM",
            "description": ["EC50 from a 10-point CR assay"],
            "type": 1,
            "unit": 5,
            "ac": True,
        },
    ],
    "xref": [
        {"xref": {"pmid": 14711389}, "comment": "Improved statistical methods..."},
        {"xref": {"aid": 878}, "comment": "primary screen"},
    ],
    "target": [
        {
            "name": "thyroid stimulating hormone receptor [Homo sapiens]",
            "mol_id": {"protein_accession": "EAW81333.1"},
            "organism": {"org": {"taxname": "Homo sapiens", "db": [{"db": "taxon", "tag": {"id": 9606}}]}},
        }
    ],
}


@patch("tooluniverse.pubchem_bioassay_tool.requests.get")
def test_results_definitions_are_surfaced(mock_get):
    mock_get.return_value = _response({"PC_AssayContainer": [{"assay": {"descr": _DESCR}}]})
    data = _tool().run({"aid": 1234})["data"]
    assert "results" in data, "the readout (TID) definitions must be surfaced"
    names = [r.get("name") for r in data["results"]]
    assert "DR EC50 uM" in names
    assert data["result_definition_count"] == 2
    ec50 = next(r for r in data["results"] if r["name"] == "DR EC50 uM")
    assert ec50["unit"] == 5
    assert ec50["is_active_concentration"] is True


@patch("tooluniverse.pubchem_bioassay_tool.requests.get")
def test_cross_references_are_surfaced(mock_get):
    mock_get.return_value = _response({"PC_AssayContainer": [{"assay": {"descr": _DESCR}}]})
    data = _tool().run({"aid": 1234})["data"]
    assert "xref" in data, "the assay's cross-references must be surfaced"
    by_type = {x["type"]: x["value"] for x in data["xref"]}
    assert by_type.get("pmid") == 14711389
    assert by_type.get("aid") == 878


@patch("tooluniverse.pubchem_bioassay_tool.requests.get")
def test_target_protein_accession_and_organism_are_surfaced(mock_get):
    mock_get.return_value = _response({"PC_AssayContainer": [{"assay": {"descr": _DESCR}}]})
    data = _tool().run({"aid": 1234})["data"]
    target = data["targets"][0]
    assert target.get("protein_accession") == "EAW81333.1"
    assert target.get("organism") == "Homo sapiens"
    assert target.get("taxonomy_id") == 9606


@patch("tooluniverse.pubchem_bioassay_tool.requests.get")
def test_source_id_and_deposit_date_are_surfaced(mock_get):
    mock_get.return_value = _response({"PC_AssayContainer": [{"assay": {"descr": _DESCR}}]})
    data = _tool().run({"aid": 1234})["data"]
    assert data.get("source_id") == "HMS1303_FP"
    assert data.get("deposit_date") == "2018-12-18"
