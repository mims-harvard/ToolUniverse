"""PHI-base records must surface the experimental strain and interaction outcome.

PHI-base is the Pathogen-HOST Interactions database, and its records are
strain-specific experiments: the same gene can behave differently in Salmonella
Typhimurium SL1344 vs LT2. The wrapper returned ``pathogen_species`` /
``pathogen_taxid`` but dropped the experimental strain (``Experimental_strain`` /
``Pathogen_NCBI_strain_Taxonomy_ID``) under a comment that called every unmapped
column "internal curation bookkeeping" -- which the strain, the host-side
interaction outcome, the experimental evidence and the companion-record link are
not. These are the substance of a pathogen-host interaction record, so they are
surfaced.

Measured live on PHI:553 (Salmonella enterica, gene ssaV): strain
"subsp. enterica serovar Typhimurium strain SL1344" / taxid 216597,
multiple_mutation "PHI:554", experimental_evidence "Other evidence"; and on real
records PHI:3 (strain "SB111"), PHI:531 (interaction_phenotype) and PHI:526
(host_response). None reached the caller before this change.
"""

import csv
import io
from pathlib import Path

import pytest

from tooluniverse import phibase_tool
from tooluniverse.phibase_tool import PHIbaseTool, _FIELD_MAP

pytestmark = pytest.mark.unit

# source CSV column -> returned field, and why each is the substance of a
# PHI-base interaction record rather than curation bookkeeping.
MEASURED_FIELDS = {
    "pathogen_strain": ("Experimental_strain", "the experimental strain; a virulence result is strain-specific"),
    "pathogen_strain_taxid": ("Pathogen_NCBI_strain_Taxonomy_ID", "the strain's NCBI taxid, beside the species taxid"),
    "host_taxid": ("Host_NCBI_Taxonomy_ID", "the host taxid, mirroring pathogen_taxid"),
    "interaction_phenotype": ("Interaction phenotype", "the host-side outcome of the interaction"),
    "host_response": ("Host_response", "the host response observed"),
    "experimental_evidence": ("Experimental_evidence", "evidence type backing the finding"),
    "multiple_mutation": ("Multiple_mutation", "companion-record accession of a multi-gene mutant"),
}

# A one-row CSV with the real PHI-base header names (values chosen distinct so a
# wrong column mapping would show). The header carries every mapped source column.
_SRC_COLS = [src for src, _ in _FIELD_MAP]
_ROW = {
    "PHI_MolConn_ID": "PHI:553",
    "Gene_name": "ssaV",
    "Pathogen_species": "Salmonella enterica",
    "Pathogen_NCBI_species_Taxonomy ID": "28901",
    "Experimental_strain": "serovar Typhimurium strain SL1344",
    "Pathogen_NCBI_strain_Taxonomy_ID": "216597",
    "Experimental_host_species": "Mus musculus",
    "Host_NCBI_Taxonomy_ID": "10090",
    "Interaction phenotype": "reduced colonisation",
    "Host_response": "indications of a plant response",
    "Experimental_evidence": "Other evidence",
    "Multiple_mutation": "PHI:554",
}


def _write_csv(tmp_path: Path) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_SRC_COLS)
    writer.writeheader()
    writer.writerow({c: _ROW.get(c, "") for c in _SRC_COLS})
    path = tmp_path / "phibase.csv"
    path.write_text(buf.getvalue(), encoding="utf-8")
    return str(path)


@pytest.fixture
def fake_dataset(tmp_path, monkeypatch):
    """Point the loader at a one-row CSV instead of downloading the release."""
    monkeypatch.setattr(phibase_tool, "_CACHE_PATH", _write_csv(tmp_path))
    monkeypatch.setattr(phibase_tool, "_ROWS", None)
    yield
    monkeypatch.setattr(phibase_tool, "_ROWS", None)


def test_field_map_carries_each_measured_source_column():
    """Each measured source column maps to its returned field in _FIELD_MAP."""
    mapping = dict(_FIELD_MAP)
    for dst, (src, reason) in MEASURED_FIELDS.items():
        assert mapping.get(src) == dst, f"{src} -> {dst} missing ({reason})"


def test_get_entry_surfaces_strain_and_interaction(fake_dataset):
    """get_entry returns the strain, interaction outcome, evidence and companion link."""
    tool = PHIbaseTool(
        {"fields": {"operation": "get_entry"}, "parameter": {"properties": {}, "required": ["phi_base_id"]}}
    )
    result = tool.run({"phi_base_id": "PHI:553"})
    assert result["status"] == "success"
    rec = result["data"]["records"][0]
    for dst, (_src, reason) in MEASURED_FIELDS.items():
        assert dst in rec, f"{dst} missing ({reason})"
    assert rec["pathogen_species"] == "Salmonella enterica"
    assert rec["pathogen_strain"] == "serovar Typhimurium strain SL1344"
    assert rec["pathogen_strain_taxid"] == "216597"
    assert rec["host_taxid"] == "10090"
    assert rec["interaction_phenotype"] == "reduced colonisation"
    assert rec["host_response"] == "indications of a plant response"
    assert rec["experimental_evidence"] == "Other evidence"
    assert rec["multiple_mutation"] == "PHI:554"
