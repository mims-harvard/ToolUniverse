"""A small CellMarker table in the form the site publishes it."""

import shutil
import zipfile

from tooluniverse import cellmarker_tool

COLUMNS = (
    "species tissue_class tissue_type uberon_id disease_category disease "
    "cell_name_class cell_name cellontology_id marker symbol gene_id gene_type "
    "gene_name uniprot_id technology_seq marker_source pmid title journal year "
    "series_id method_details"
).split()
ROW = {
    "species": "Human",
    "tissue_class": "Bone",
    "tissue_type": "Bone",
    "uberon_id": "UBERON_0002481",
    "disease_category": "Normal",
    "disease": "Normal",
    "cell_name": "B cell",
    "cellontology_id": "CL_0000236",
    "marker": "CD19",
    "symbol": "CD19",
    "gene_id": "930.0",
    "gene_type": "protein_coding",
    "gene_name": "CD19 molecule",
    "uniprot_id": "P15391",
    "technology_seq": "scRNA-seq",
    "marker_source": "Method",
    "pmid": "40670619.0",
    "title": "Localized marker detector",
    "journal": "communications biology",
    "year": "2025.0",
}


def publish(monkeypatch, folder, rows):
    """Let the tool find these records (each a change to ROW) as its download."""
    lines = ["\t".join(COLUMNS)]
    for row in rows:
        lines.append("\t".join({**ROW, **row}.get(c, "") for c in COLUMNS))
    download = folder / "all_cell_marker.zip"
    with zipfile.ZipFile(download, "w") as zf:
        zf.writestr("all_cell_marker.txt", "\n".join(lines) + "\n")
    cache = folder / "cache"
    cache.mkdir(exist_ok=True)
    monkeypatch.setattr(cellmarker_tool, "_data_folder", lambda: str(cache))
    monkeypatch.setattr(cellmarker_tool, "_earlier_download", lambda: None)
    monkeypatch.setattr(
        cellmarker_tool,
        "_download_marker_table",
        lambda path, timeout: shutil.copy(download, path),
    )
    return cache
