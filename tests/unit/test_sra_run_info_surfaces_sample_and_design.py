"""Guard: NCBI_SRA_get_run_info surfaces sample metadata and design.

NCBI_SRA_get_run_info is the DETAIL tool of the SRA family; its description
promises "sample information" and metadata for "understanding experimental
design". The efetch XML carries all of it, but the parser selected a 15-field
subset that dropped the submitter sample attributes (cell line / tissue /
disease / treatment), the experiment title and design description, the study
abstract and the library name. On that subset a caller could not read the one
thing the run is about -- which biological sample it came from.

Each assertion names a field and why it is the substance of the answer; every
one fails on the pre-fix parser, which never produced these keys.
"""

import pytest

from tooluniverse.ncbi_sra_tool import NCBISRATool

pytestmark = pytest.mark.unit

# A faithful (trimmed) SRA EXPERIMENT_PACKAGE, as efetch returns for a run.
_SRA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<EXPERIMENT_PACKAGE_SET>
  <EXPERIMENT_PACKAGE>
    <EXPERIMENT accession="SRX079566">
      <TITLE>RNA-Seq (polyA+) analysis of DLBCL cell line HS0798</TITLE>
      <DESIGN>
        <DESIGN_DESCRIPTION>PolyA+ RNA was purified using the MACS mRNA isolation kit.</DESIGN_DESCRIPTION>
        <LIBRARY_DESCRIPTOR>
          <LIBRARY_NAME>HS0798</LIBRARY_NAME>
          <LIBRARY_STRATEGY>RNA-Seq</LIBRARY_STRATEGY>
          <LIBRARY_SOURCE>TRANSCRIPTOMIC</LIBRARY_SOURCE>
          <LIBRARY_SELECTION>cDNA</LIBRARY_SELECTION>
          <LIBRARY_LAYOUT><PAIRED/></LIBRARY_LAYOUT>
        </LIBRARY_DESCRIPTOR>
      </DESIGN>
      <PLATFORM><ILLUMINA><INSTRUMENT_MODEL>Illumina Genome Analyzer IIx</INSTRUMENT_MODEL></ILLUMINA></PLATFORM>
    </EXPERIMENT>
    <STUDY accession="SRP020237">
      <DESCRIPTOR>
        <STUDY_TITLE>CGCI: Non-Hodgkin Lymphoma (NHL)</STUDY_TITLE>
        <STUDY_TYPE existing_study_type="Other"/>
        <STUDY_ABSTRACT>The Office of Cancer Genomics sponsored a series of studies.</STUDY_ABSTRACT>
      </DESCRIPTOR>
    </STUDY>
    <SAMPLE accession="SRS212581">
      <TITLE>human B cell lymphoma cell line DB</TITLE>
      <SAMPLE_NAME><SCIENTIFIC_NAME>Homo sapiens</SCIENTIFIC_NAME></SAMPLE_NAME>
      <SAMPLE_ATTRIBUTES>
        <SAMPLE_ATTRIBUTE><TAG>DSMZ</TAG><VALUE>ACC 539</VALUE></SAMPLE_ATTRIBUTE>
        <SAMPLE_ATTRIBUTE><TAG>cell_line</TAG><VALUE>DB</VALUE></SAMPLE_ATTRIBUTE>
      </SAMPLE_ATTRIBUTES>
    </SAMPLE>
    <RUN accession="SRR390728" total_spots="9721384" total_bases="699939648" published="2011-06-24 15:12:07"/>
  </EXPERIMENT_PACKAGE>
</EXPERIMENT_PACKAGE_SET>"""


def _parse():
    tool = NCBISRATool(
        {
            "name": "NCBI_SRA_get_run_info",
            "type": "NCBISRATool",
            "fields": {"operation": "get_run_info"},
            "parameter": {},
        }
    )
    runs = tool._parse_sra_xml(_SRA_XML)
    assert len(runs) == 1
    return runs[0]


def test_sample_attributes_are_surfaced():
    # The biological sample metadata the tool's description promises as
    # "sample information"; dropped entirely before the fix.
    rec = _parse()
    assert rec["sample_attributes"] == [
        {"tag": "DSMZ", "value": "ACC 539"},
        {"tag": "cell_line", "value": "DB"},
    ]
    assert rec["sample_title"] == "human B cell lymphoma cell line DB"


def test_experimental_design_is_surfaced():
    # "understanding experimental design" -- experiment title, free-text
    # design description and library name.
    rec = _parse()
    assert rec["experiment_title"] == "RNA-Seq (polyA+) analysis of DLBCL cell line HS0798"
    assert rec["design_description"].startswith("PolyA+ RNA was purified")
    assert rec["library_name"] == "HS0798"


def test_study_details_are_surfaced():
    # "study details" -- abstract and study type beyond the title.
    rec = _parse()
    assert rec["study_abstract"].startswith("The Office of Cancer Genomics")
    assert rec["study_type"] == "Other"


def test_original_fields_are_retained():
    rec = _parse()
    assert rec["run_accession"] == "SRR390728"
    assert rec["organism"] == "Homo sapiens"
    assert rec["library_strategy"] == "RNA-Seq"
    assert rec["study_title"] == "CGCI: Non-Hodgkin Lymphoma (NHL)"
