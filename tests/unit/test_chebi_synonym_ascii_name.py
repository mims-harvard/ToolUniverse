"""Guard: ChEBI_get_compound surfaces each synonym's ASCII transliteration.

ChEBI stores an ``ascii_name`` beside every name in ``names``. It diverges
from the display ``name`` for any synonym carrying Greek letters or accents --
"alpha-dextrose" for "α-dextrose", "Acetylsalicylsaeure" for
"Acetylsalicylsäure". The compound-level ``ascii_name`` was already surfaced,
but the per-synonym ``ascii_name`` was dropped from ``synonym_details``, so a
caller text-matching the ASCII form had no field to match against. This fails
on the pre-fix wrapper, where ``synonym_details`` rows had no ``ascii_name``
key at all.
"""

from unittest.mock import Mock

import pytest

from tooluniverse.chebi_tool import ChEBITool

pytestmark = pytest.mark.unit


def _tool():
    return ChEBITool(
        {
            "name": "ChEBI_get_compound",
            "fields": {"endpoint_type": "get_compound"},
        }
    )


def test_synonym_details_carry_the_ascii_transliteration(monkeypatch):
    response = Mock()
    response.json.return_value = {
        "id": 17925,
        "names": {
            "SYNONYM": [
                {
                    "name": "α-dextrose",
                    "ascii_name": "alpha-dextrose",
                    "type": "SYNONYM",
                    "source": "ChemIDplus",
                },
                {
                    "name": "glucose",
                    "ascii_name": "glucose",
                    "type": "SYNONYM",
                    "source": "KEGG",
                },
            ],
        },
    }
    response.raise_for_status.return_value = None
    monkeypatch.setattr(
        "tooluniverse.chebi_tool.requests.get", lambda *a, **k: response
    )

    data = _tool().run({"chebi_id": 17925, "synonym_limit": 500})["data"]
    details = {row["name"]: row for row in data["synonym_details"]}

    # The field must exist on every row...
    assert all("ascii_name" in row for row in data["synonym_details"])
    # ...and carry the ASCII form that diverges from the display name, which is
    # the whole point: "α-dextrose" is unsearchable as "alpha-dextrose" without
    # it.
    assert details["α-dextrose"]["ascii_name"] == "alpha-dextrose"
    assert details["glucose"]["ascii_name"] == "glucose"
