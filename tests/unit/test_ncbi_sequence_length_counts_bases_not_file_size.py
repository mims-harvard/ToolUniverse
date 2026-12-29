"""NCBI_get_sequence reported the size of the downloaded file as 'length'.

Measured live before the repair: a ten-base GenBank fetch
(``accession='NM_000546', format='gb', start=1, stop=10``) answered
``"length": 11993`` beside a record whose own LOCUS line reads ``10 bp``.
The number was ``len(record_text)`` -- the annotation around the sequence --
reported under a name that, next to ``data``, reads as the sequence length.

The same handler also accepted ``format='embl'`` and ``format='gp'``. NCBI's
nucleotide efetch honours neither: verified live, ``rettype=embl``,
``rettype=gp`` and even ``rettype=notarealformat`` all answer HTTP 200 with
the default GenBank flat file, which the wrapper then labelled with the
format the caller asked for.
"""

import json
import pathlib

import pytest

from tooluniverse.ncbi_nucleotide_tool import NCBINucleotideSearchTool

DATA = (
    pathlib.Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "ncbi_nucleotide_tools.json"
)

# A real ten-base GenBank fetch, shortened: the point is that the annotation
# dwarfs the sequence.
GENBANK_RECORD = """LOCUS       NM_000546                 10 bp    mRNA    linear   PRI 25-AUG-2026
DEFINITION  Homo sapiens tumor protein p53 (TP53), transcript variant 1, mRNA.
ACCESSION   NM_000546 REGION: 1..10
VERSION     NM_000546.6
KEYWORDS    RefSeq; MANE Select.
SOURCE      Homo sapiens (human)
  ORGANISM  Homo sapiens
FEATURES             Location/Qualifiers
     source          1..>10
                     /organism="Homo sapiens"
     gene            1..>10
                     /gene="TP53"
ORIGIN
        1 ctcaaaagtc
//

"""

FASTA_RECORD = (
    ">NM_000546.6:1-10 Homo sapiens tumor protein p53 (TP53), transcript "
    "variant 1, mRNA\nctcaaaagtc\n\n"
)


def _tool():
    for cfg in json.loads(DATA.read_text()):
        if cfg["name"] == "NCBI_get_sequence":
            return NCBINucleotideSearchTool(cfg), cfg
    raise AssertionError("NCBI_get_sequence is not in ncbi_nucleotide_tools.json")


def _answer_with(monkeypatch, tool, text):
    monkeypatch.setattr(
        tool,
        "_make_request",
        lambda endpoint, params: {
            "status": "success",
            "data": text,
            "url": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        },
    )


def test_length_counts_the_bases_in_a_genbank_record_not_its_characters(
    monkeypatch,
):
    tool, _ = _tool()
    _answer_with(monkeypatch, tool, GENBANK_RECORD)

    result = tool.run(
        {
            "operation": "fetch_sequence",
            "accession": "NM_000546",
            "format": "gb",
            "start": 1,
            "stop": 10,
        }
    )

    assert result["status"] == "success"
    assert result["length"] == 10, "length must be the 10 bases the record holds"
    assert result["sequence_length"] == 10
    # The size of the downloaded text is still reported, under its own name.
    assert result["record_characters"] == len(GENBANK_RECORD)
    assert result["record_characters"] > 500


def test_length_counts_the_bases_in_a_fasta_record_not_its_header(monkeypatch):
    tool, _ = _tool()
    _answer_with(monkeypatch, tool, FASTA_RECORD)

    result = tool.run(
        {"operation": "fetch_sequence", "accession": "NM_000546", "format": "fasta"}
    )

    assert result["status"] == "success"
    assert result["length"] == 10
    assert result["record_characters"] == len(FASTA_RECORD)


@pytest.mark.parametrize("seq_format", ["embl", "gp"])
def test_a_format_ncbi_answers_with_genbank_is_refused_not_mislabelled(
    monkeypatch, seq_format
):
    tool, _ = _tool()
    # If the format reached efetch, this is what would come back: a GenBank
    # record, which the caller would receive labelled 'embl' or 'gp'.
    _answer_with(monkeypatch, tool, GENBANK_RECORD)

    result = tool.run(
        {
            "operation": "fetch_sequence",
            "accession": "NM_000546",
            "format": seq_format,
        }
    )

    assert result["status"] == "error"
    assert seq_format in result["error"]
    assert "GenBank" in result["error"]
    assert "data" not in result


def test_the_declared_formats_are_only_the_ones_ncbi_honours():
    _, cfg = _tool()
    assert cfg["parameter"]["properties"]["format"]["enum"] == ["fasta", "gb"]


def test_record_sequence_length_reads_each_flat_file_layout():
    from tooluniverse.ncbi_nucleotide_tool import record_sequence_length

    assert record_sequence_length(GENBANK_RECORD, "gb") == 10
    assert record_sequence_length(FASTA_RECORD, "fasta") == 10
    # Two FASTA records in one answer are counted together.
    assert record_sequence_length(FASTA_RECORD + FASTA_RECORD, "fasta") == 20
    # An unknown layout is not guessed at.
    assert record_sequence_length(GENBANK_RECORD, "gff3") is None
