"""Guard: ENCORI wrappers must surface the fields ENCORI answers on every row.

Measured live against https://rnasysu.com/encori/api/ (2026-12):

* The miRNATarget module answers a stable miRBase accession (miRNAid), the
  binding-site genomic coordinates (chromosome/strand/narrow*/broad*), a TDMD
  score and a phyloP conservation score, plus the CLIP cell line/tissue -- all
  on every row. The wrapper used to drop all of them, so a caller got a
  miRNA->gene pair with support counts but no site location, no stable id and
  no cell context, and two CLIP sites for the same pair in different cell lines
  collapsed to indistinguishable rows. The sibling RBPTarget handler in the
  same file already surfaces the coordinate and cell_tissue columns.

* The RNARNA module answers interactionLocus (coordinates of both arms of the
  duplex) and alignment (the base-pairing string) -- for an RNA-RNA interaction
  these two columns *are* the interaction. The wrapper dropped both.

Each field below is asserted with a reason; restoring the old narrow selection
turns this red.
"""

import types

import pytest

from tooluniverse.encori_tool import ENCORITool

pytestmark = pytest.mark.unit


def _fake_get_factory(header, row):
    body = "#please cite: test\n" + "\t".join(header) + "\n" + "\t".join(row) + "\n"

    def _fake_get(url, params=None, timeout=None):
        return types.SimpleNamespace(status_code=200, text=body)

    return _fake_get


_MIRNA_HEADER = [
    "miRNAid",
    "miRNAname",
    "geneID",
    "geneName",
    "geneType",
    "chromosome",
    "narrowStart",
    "narrowEnd",
    "broadStart",
    "broadEnd",
    "strand",
    "clipExpNum",
    "degraExpNum",
    "RBP",
    "PITA",
    "RNA22",
    "miRmap",
    "microT",
    "miRanda",
    "PicTar",
    "TargetScan",
    "TDMDScore",
    "phyloP",
    "pancancerNum",
    "cellline/tissue",
]
_MIRNA_ROW = [
    "MIMAT0000076",
    "hsa-miR-21-5p",
    "ENSG00000160075",
    "SSU72",
    "protein_coding",
    "chr1",
    "1563231",
    "1563237",
    "1563230",
    "1563258",
    "-",
    "1",
    "0",
    "AGO2",
    "0",
    "0",
    "1",
    "1",
    "0",
    "0",
    "0",
    "0.6607",
    "0.503",
    "8",
    "22RV1",
]

_RNARNA_HEADER = [
    "geneID",
    "geneName",
    "geneType",
    "pairGeneID",
    "pairGeneName",
    "pairGeneType",
    "interactionNum",
    "totalExpNum",
    "totalSeqTypeNum",
    "totalReadsNum",
    "interactionLocus",
    "alignment",
    "expNum",
    "seqTypeNum",
    "readsNum",
    "FreeEnergy",
    "AlignScore(Smith-Waterman)",
    "CellLine/Tissue",
]
_RNARNA_ROW = [
    "ENSG00000251562",
    "MALAT1",
    "lncRNA",
    "ENSG00000000457",
    "SCYL3",
    "protein_coding",
    "1",
    "1",
    "2",
    "1",
    "chr11:65502708:65502753:+|chr1:169873528:169873591:-",
    "GCUCCUUGGU-GAAUUGAUAAG,|||||:|||: |   |||||||",
    "1",
    "1",
    "1",
    "-33.7",
    "18.0",
    "HeLa",
]

# field -> (expected value, reason it must be surfaced)
_MIRNA_REQUIRED = {
    "mirna_id": ("MIMAT0000076", "stable miRBase accession; name alone is not durable"),
    "gene_type": ("protein_coding", "target biotype"),
    "chromosome": ("chr1", "binding-site chromosome"),
    "strand": ("-", "binding-site strand"),
    "narrow_start": (1563231, "core peak start -- locates the site"),
    "narrow_end": (1563237, "core peak end"),
    "broad_start": (1563230, "broad peak start"),
    "broad_end": (1563258, "broad peak end"),
    "tdmd_score": (0.6607, "target-directed miRNA degradation score"),
    "phylop": (0.503, "evolutionary conservation of the site"),
    "cell_tissue": (
        "22RV1",
        "CLIP cell line/tissue; disambiguates otherwise-identical rows",
    ),
    "degradome_experiments": (0, "degradome-seq support count"),
}

_RNARNA_REQUIRED = {
    "interaction_locus": (
        "chr11:65502708:65502753:+|chr1:169873528:169873591:-",
        "coordinates of both duplex arms -- the interaction itself",
    ),
    "alignment": (
        "GCUCCUUGGU-GAAUUGAUAAG,|||||:|||: |   |||||||",
        "base-pairing string -- direct evidence of how the RNAs pair",
    ),
    "total_seq_types": (2, "distinct sequencing/assay types supporting the duplex"),
}


def test_mirna_target_surfaces_locus_id_and_scores(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.encori_tool.requests.get",
        _fake_get_factory(_MIRNA_HEADER, _MIRNA_ROW),
    )
    tool = ENCORITool({"name": "ENCORI_get_miRNA_targets", "fields": {}})
    result = tool.run({"mirna": "hsa-miR-21-5p"})
    assert result["status"] == "success", result
    row = result["data"][0]
    for field, (expected, reason) in _MIRNA_REQUIRED.items():
        assert field in row, f"{field} dropped ({reason})"
        assert row[field] == expected, (
            f"{field}={row[field]!r} != {expected!r} ({reason})"
        )


def test_rna_rna_surfaces_duplex_locus_and_alignment(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.encori_tool.requests.get",
        _fake_get_factory(_RNARNA_HEADER, _RNARNA_ROW),
    )
    tool = ENCORITool(
        {
            "name": "ENCORI_get_RNA_RNA_interactions",
            "fields": {"encori_endpoint": "RNARNA/"},
        }
    )
    result = tool.run({"rna": "MALAT1"})
    assert result["status"] == "success", result
    row = result["data"][0]
    for field, (expected, reason) in _RNARNA_REQUIRED.items():
        assert field in row, f"{field} dropped ({reason})"
        assert row[field] == expected, (
            f"{field}={row[field]!r} != {expected!r} ({reason})"
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
