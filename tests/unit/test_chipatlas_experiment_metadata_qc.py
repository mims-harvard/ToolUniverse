"""ChIP-Atlas get_experiment_metadata must surface the processing-log QC and
the cell/tissue provenance that exp_metadata.json returns.

ChIP-Atlas returns two fields the detail tool used to drop silently:
  - readInfo:        comma-separated processing log -- number of reads,
                     percent mapped, percent duplicates, number of peaks.
  - clSubClassInfo:  pipe-delimited cell/tissue provenance, e.g.
                     "Primary Tissue=Kidney|Tissue Diagnosis=Normal".

Both are core single-experiment metadata; neither can be reconstructed from the
antigen/cell-type/attributes fields the tool already exposed.
"""

from unittest.mock import Mock, patch

from tooluniverse.chipatlas_tool import ChIPAtlasTool

# One real-shaped exp_metadata.json record for SRX080331.
_RECORD = [
    {
        "expid": "SRX080331",
        "genome": "hg38",
        "agClass": "TFs and others",
        "agSubClass": "CTCF",
        "clClass": "Kidney",
        "clSubClass": "293",
        "clSubClassInfo": "Primary Tissue=Kidney|Tissue Diagnosis=Normal",
        "readInfo": "60743622,43.5,27.1,64215",
        "title": "GSM749668: Stam HEK293 CTCF 1",
        "attributes": "source_name=HEK293\tcell=HEK293",
    }
]


def _run():
    response = Mock(status_code=200)
    response.raise_for_status.return_value = None
    response.json.return_value = _RECORD
    response.url = "https://chip-atlas.org/data/exp_metadata.json?expid=SRX080331"
    tool = ChIPAtlasTool(
        {"name": "test", "fields": {"operation": "get_experiment_metadata"}}
    )
    with patch("tooluniverse.chipatlas_tool.requests.get", return_value=response):
        return tool.run(
            {"operation": "get_experiment_metadata", "experiment_id": "SRX080331"}
        )


def test_processing_log_qc_is_surfaced():
    exp = _run()["data"]["experiments"][0]
    assert exp["read_info_raw"] == "60743622,43.5,27.1,64215"
    assert exp["read_info"] == {
        "number_of_reads": 60743622,
        "percent_mapped": 43.5,
        "percent_duplicates": 27.1,
        "number_of_peaks": 64215,
    }


def test_cell_tissue_provenance_is_surfaced():
    exp = _run()["data"]["experiments"][0]
    assert exp["cell_type_info_raw"] == "Primary Tissue=Kidney|Tissue Diagnosis=Normal"
    assert exp["cell_type_info"] == {
        "Primary Tissue": "Kidney",
        "Tissue Diagnosis": "Normal",
    }
