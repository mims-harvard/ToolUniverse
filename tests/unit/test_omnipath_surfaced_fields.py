"""OmniPath wrappers dropped two fields the endpoint returns on every row.

Measured live:

  * The /interactions endpoint returns ``consensus_direction``,
    ``consensus_stimulation`` and ``consensus_inhibition`` on every row (for
    partners=TGFB1 ligrecextra and for signaling alike). The signaling tool
    already surfaced them; the ligand_receptor tool dropped all three, so a
    caller could not tell a ligand->receptor direction the databases agree on
    from one merely asserted -- the directionality the tool's own description
    promises.

  * The /intercell endpoint returns ``plasma_membrane_peripheral`` on every
    row (confirmed for EGFR). The tool carried ``plasma_membrane_transmembrane``
    and ``secreted`` but dropped ``plasma_membrane_peripheral``, although the
    description promises "secreted/transmembrane/peripheral" locational
    annotations; a peripheral membrane protein read as transmembrane=false with
    no way to see it was peripheral at all.
"""

from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit


def _run(endpoint, name, rows, arguments):
    from tooluniverse.omnipath_tool import OmniPathTool

    tool = OmniPathTool({"name": name, "fields": {"endpoint": endpoint}})

    def fake_request(self, path, params):
        return list(rows)

    with patch.object(OmniPathTool, "_make_request", fake_request):
        return tool.run(arguments)


# Shaped like a real /interactions ligrecextra row (TGFB1 -> ACVRL1).
LR_ROWS = [
    {
        "source": "P01137",
        "target": "P37023",
        "source_genesymbol": "TGFB1",
        "target_genesymbol": "ACVRL1",
        "is_directed": True,
        "is_stimulation": False,
        "is_inhibition": False,
        "consensus_direction": True,
        "consensus_stimulation": False,
        "consensus_inhibition": True,
        "sources": ["LRdb", "CellTalkDB"],
        "references": "LRdb:10716993",
        "curation_effort": 15,
        "type": "post_translational",
    }
]

# Shaped like a real /intercell row (EGFR, UniProt_location).
INTERCELL_ROWS = [
    {
        "uniprot": "P00533",
        "genesymbol": "EGFR",
        "category": "transmembrane",
        "parent": "transmembrane",
        "database": "UniProt_location",
        "scope": "generic",
        "aspect": "locational",
        "source": "resource_specific",
        "entity_type": "protein",
        "consensus_score": 7,
        "transmitter": False,
        "receiver": False,
        "secreted": True,
        "plasma_membrane_transmembrane": True,
        "plasma_membrane_peripheral": False,
    }
]


def test_ligand_receptor_surfaces_consensus_flags():
    """The three consensus_* flags the /interactions endpoint returns."""
    result = _run(
        "ligand_receptor",
        "OmniPath_get_ligand_receptor_interactions",
        LR_ROWS,
        {"partners": "TGFB1"},
    )
    row = result["data"][0]
    assert row["consensus_direction"] is True
    assert row["consensus_stimulation"] is False
    assert row["consensus_inhibition"] is True


def test_intercell_surfaces_plasma_membrane_peripheral():
    """The peripheral locational flag the description promises."""
    result = _run(
        "intercell",
        "OmniPath_get_intercell_roles",
        INTERCELL_ROWS,
        {"proteins": "EGFR"},
    )
    row = result["data"][0]
    assert "plasma_membrane_peripheral" in row
    assert row["plasma_membrane_peripheral"] is False
