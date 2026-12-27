"""Unit test: UniProt_get_enzyme_kinetics_by_accession extraction.

The `kinetic_parameters` extractor pulls the enzyme-kinetics content out of a
UniProtKB BIOPHYSICOCHEMICAL PROPERTIES comment: Michaelis constants (KM),
maximum velocities (Vmax), the free-text kinetic note, and the pH / temperature
optima. KM/Vmax objects are kept intact so their substrate/enzyme context, unit,
value, and PubMed/ECO evidence survive. Comments carrying only non-kinetic
properties (absorption, redox potential) are skipped. Fixtures mirror the live
shape returned by rest.uniprot.org (confirmed against P00325 and O15162).
"""

import pytest

from tooluniverse.uniprot_tool import UniProtRESTTool


def _tool():
    return UniProtRESTTool(
        {
            "name": "UniProt_get_enzyme_kinetics_by_accession",
            "type": "UniProtRESTTool",
            "fields": {
                "endpoint": "https://rest.uniprot.org/uniprotkb/{accession}.json",
                "extract_path": "kinetic_parameters",
            },
            "parameter": {"type": "object", "properties": {}},
        }
    )


_DATA = {
    "comments": [
        {"commentType": "FUNCTION", "texts": [{"value": "an enzyme"}]},
        {
            "commentType": "BIOPHYSICOCHEMICAL PROPERTIES",
            "kineticParameters": {
                "michaelisConstants": [
                    {
                        "constant": 4.0,
                        "unit": "uM",
                        "substrate": "all-trans-4-hydroxyretinol",
                        "evidences": [
                            {
                                "evidenceCode": "ECO:0000269",
                                "source": "PubMed",
                                "id": "15369820",
                            }
                        ],
                    }
                ],
                "maximumVelocities": [
                    {
                        "velocity": 0.13,
                        "unit": "umol/min/mg",
                        "enzyme": "enzyme toward ethanol",
                        "evidences": [],
                    }
                ],
                "note": {"texts": [{"value": "kcat is 1.5 sec(-1)", "evidences": []}]},
            },
            "phDependence": {
                "texts": [{"value": "Optimum pH is 8.0.", "evidences": []}]
            },
            "temperatureDependence": {
                "texts": [
                    {
                        "value": "Optimum temperature is 37 degrees Celsius.",
                        "evidences": [],
                    }
                ]
            },
        },
    ]
}


@pytest.mark.unit
def test_structured_preserves_values_context_and_evidence():
    """Structured form keeps KM/Vmax objects intact with their evidence."""
    out = _tool()._extract_data(_DATA, "kinetic_parameters", {})
    assert isinstance(out, list) and len(out) == 1
    record = out[0]
    km = record["michaelis_constants"][0]
    assert km["constant"] == 4.0
    assert km["unit"] == "uM"
    assert km["substrate"] == "all-trans-4-hydroxyretinol"
    assert km["evidences"][0]["id"] == "15369820"
    assert record["maximum_velocities"][0]["velocity"] == 0.13
    assert record["kinetic_note"][0]["value"] == "kcat is 1.5 sec(-1)"
    assert record["ph_dependence"][0]["value"] == "Optimum pH is 8.0."
    assert "37 degrees Celsius" in record["temperature_dependence"][0]["value"]


@pytest.mark.unit
def test_values_format_returns_readable_strings():
    """The legacy 'values' form flattens to human-readable strings."""
    out = _tool()._extract_data(_DATA, "kinetic_parameters", {"format": "values"})
    assert "KM=4.0 uM for all-trans-4-hydroxyretinol" in out
    assert "Vmax=0.13 umol/min/mg (enzyme toward ethanol)" in out
    assert "Optimum pH is 8.0." in out
    assert "kcat is 1.5 sec(-1)" in out


@pytest.mark.unit
def test_non_kinetic_bpcp_comment_is_skipped():
    """A BIOPHYSICOCHEMICAL PROPERTIES comment with only absorption is skipped."""
    data = {
        "comments": [
            {
                "commentType": "BIOPHYSICOCHEMICAL PROPERTIES",
                "absorption": {"max": 280, "texts": [{"value": "Abs(max)=280 nm"}]},
            }
        ]
    }
    assert _tool()._extract_data(data, "kinetic_parameters", {}) == []


@pytest.mark.unit
def test_entry_without_kinetics_returns_empty():
    """An entry with no kinetic annotation yields an empty extraction."""
    data = {"comments": [{"commentType": "FUNCTION", "texts": [{"value": "x"}]}]}
    assert _tool()._extract_data(data, "kinetic_parameters", {}) == []
