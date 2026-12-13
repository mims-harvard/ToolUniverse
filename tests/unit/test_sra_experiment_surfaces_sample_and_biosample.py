"""SRA experiment metadata must surface the sample and BioSample accessions.

The NCBI SRA eSummary expxml carries, alongside the study (SRP) and
bioproject (PRJNA) the tool already returned, a ``<Sample acc="SRS...">``
element and a ``<Biosample>SAMN...</Biosample>`` element. ``_parse_sra_summary``
parsed the study and bioproject and stepped past both of these, so a caller
received the experiment without the sample it measured or the BioSample that
holds its host/tissue/disease metadata -- the very link the sibling
NCBI_SRA_link_to_biosample tool exists to follow. This guards the real
SRX348293 record against that regression, without a network call.
"""

import pytest

from tooluniverse.sra_tool import SRATool

pytestmark = pytest.mark.unit


# Verbatim expxml + runs from the live eSummary for SRX348293 (uid 494703).
_EXPXML = (
    '<Summary><Title>GSM1228574: Western Blot samples HB-5 1 HBB100; Homo '
    'sapiens; Bisulfite-Seq</Title>'
    '<Platform instrument_model="Illumina MiSeq">ILLUMINA</Platform>'
    '<Statistics total_runs="1" total_spots="307097" total_bases="92129100" '
    'total_size="43427524" load_done="true" cluster_name="public"/></Summary>'
    '<Submitter acc="SRA101205" center_name="GEO"/>'
    '<Experiment acc="SRX348293" ver="1" status="public" name="exp"/>'
    '<Study acc="SRP029882" name="Targeted DNA demethylation"/>'
    '<Organism taxid="9606" ScientificName="Homo sapiens"/>'
    '<Sample acc="SRS479070" name=""/>'
    "<Library_descriptor><LIBRARY_STRATEGY>Bisulfite-Seq</LIBRARY_STRATEGY>"
    "</Library_descriptor>"
    "<Bioproject>PRJNA218854</Bioproject>"
    "<Biosample>SAMN02353512</Biosample>"
)


def _parse():
    tool = SRATool({"name": "SRA_get_experiment", "fields": {"operation": "get_experiment"}})
    return tool._parse_sra_summary({"expxml": _EXPXML, "runs": ""}, "494703")


def test_sample_accession_is_surfaced():
    parsed = _parse()
    assert "sample_accession" in parsed, "Sample (SRS) accession dropped"
    assert parsed["sample_accession"] == "SRS479070"


def test_biosample_is_surfaced():
    parsed = _parse()
    assert "biosample" in parsed, "BioSample (SAMN) accession dropped"
    assert parsed["biosample"] == "SAMN02353512"


def test_study_and_bioproject_still_present():
    # The fields the tool already returned must be unchanged.
    parsed = _parse()
    assert parsed["study_accession"] == "SRP029882"
    assert parsed["bioproject"] == "PRJNA218854"
