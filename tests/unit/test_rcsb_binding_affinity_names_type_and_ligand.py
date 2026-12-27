"""get_binding_affinity_by_pdb_id must surface the measurement type and ligand.

RCSB's `rcsb_binding_affinity` records carry `type` (Kd, Ki, IC50, EC50 or
&Delta;G), `comp_id` (the ligand the affinity was measured for) and
`reference_sequence_identity` (how closely the assayed construct matches the
entry). Measured live on 1STP (2026-12-12): every record is biotin (BTN) and
the twelve BindingDB rows are &Delta;G in kJ/mol while the thirteenth is a Kd of
0.0 nM.

Before the fix the GraphQL query selected only value, unit, provenance_code and
symbol, so every value came back unlabelled -- a binding "value" with no way to
tell a &Delta;G from a Kd, from a tool whose own description names "Kd, Ki,
IC50". The `type` is to a binding constant what a unit is to a measurement: the
answer is uninterpretable without it, and `comp_id` says which of several
ligands it belongs to.

This guards the config selection (the GraphQL path reads it); it is RED against
the pre-fix config, which lacked both fields.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "rcsb_pdb_tools.json"
)


def _binding_affinity_return_fields():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    tool = next(t for t in cfg if t["name"] == "get_binding_affinity_by_pdb_id")
    return tool["fields"]["return_fields"]


# field -> why it is the substance of a binding-affinity answer, not decoration.
REQUIRED = {
    "rcsb_binding_affinity.type": (
        "Kd/Ki/IC50/EC50/&Delta;G -- a value is uninterpretable without it, and "
        "the tool's description promises exactly these constants."
    ),
    "rcsb_binding_affinity.comp_id": (
        "the ligand the affinity was measured for; an entry can carry several."
    ),
    "rcsb_binding_affinity.reference_sequence_identity": (
        "how closely the assayed construct matches this entry's sequence."
    ),
}


def test_binding_affinity_selects_type_ligand_and_identity():
    selected = set(_binding_affinity_return_fields())
    missing = {f: why for f, why in REQUIRED.items() if f not in selected}
    assert not missing, f"binding-affinity query drops substance fields: {missing}"
