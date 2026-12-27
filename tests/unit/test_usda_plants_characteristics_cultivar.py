"""Regression guard: USDA_plants_get_characteristics must carry the cultivar.

USDA's PlantCharacteristics endpoint records characteristics per cultivar for
crop and forage species, stamping each row with ``CultivarName`` (and
``SynonymName``). The wrapper selected only name/value/category, so the same
characteristic name recurred many times with different values and nothing to
tell them apart.

Measured live: tall fescue (FEAR3) answers 2001 characteristic rows, and
"Bloom Period" appears 25 times across 24 cultivars with values ranging from
"Early Spring" to "Spring". Before the fix those 25 rows came back as
contradictory, indistinguishable duplicates. The join key that makes them
readable -- ``cultivar_name`` -- is what this test pins.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.usda_plants_tool import USDAPlantsCharacteristicsTool

pytestmark = pytest.mark.unit


def _tool():
    return USDAPlantsCharacteristicsTool({"name": "USDA_plants_get_characteristics"})


def _responses(profile, chars):
    prof_resp = MagicMock()
    prof_resp.raise_for_status.return_value = None
    prof_resp.json.return_value = profile
    chars_resp = MagicMock()
    chars_resp.raise_for_status.return_value = None
    chars_resp.json.return_value = chars
    return [prof_resp, chars_resp]


# A trimmed FEAR3-shaped response: one characteristic recorded for two
# cultivars with different values, plus a species-level row.
_PROFILE = {"Id": 25394, "Symbol": "FEAR3", "ScientificName": "Festuca arundinacea"}
_CHARS = [
    {
        "PlantCharacteristicName": "Bloom Period",
        "PlantCharacteristicValue": "Early Spring",
        "PlantCharacteristicCategory": "Reproduction",
        "CultivarName": "Alta",
        "SynonymName": None,
    },
    {
        "PlantCharacteristicName": "Bloom Period",
        "PlantCharacteristicValue": "Late Spring",
        "PlantCharacteristicCategory": "Reproduction",
        "CultivarName": "Arid",
        "SynonymName": None,
    },
    {
        "PlantCharacteristicName": "Active Growth Period",
        "PlantCharacteristicValue": "Spring and Summer",
        "PlantCharacteristicCategory": "Morphology/Physiology",
        "CultivarName": None,
        "SynonymName": None,
    },
]


def test_cultivar_name_disambiguates_duplicate_rows():
    tool = _tool()
    with patch(
        "tooluniverse.usda_plants_tool.requests.get",
        side_effect=_responses(_PROFILE, _CHARS),
    ):
        result = tool.run({"symbol": "FEAR3"})

    rows = result["data"]
    bloom = [r for r in rows if r["name"] == "Bloom Period"]
    assert len(bloom) == 2
    # The per-row join key that was dropped before the fix.
    assert {r["cultivar_name"] for r in bloom} == {"Alta", "Arid"}
    by_cultivar = {r["cultivar_name"]: r["value"] for r in bloom}
    assert by_cultivar["Alta"] == "Early Spring"
    assert by_cultivar["Arid"] == "Late Spring"
    # Every row exposes both qualifiers.
    for r in rows:
        assert "cultivar_name" in r
        assert "synonym_name" in r


def test_metadata_lists_cultivars_and_flags_per_cultivar_data():
    tool = _tool()
    with patch(
        "tooluniverse.usda_plants_tool.requests.get",
        side_effect=_responses(_PROFILE, _CHARS),
    ):
        result = tool.run({"symbol": "FEAR3"})
    meta = result["metadata"]
    assert meta["cultivars"] == ["Alta", "Arid"]
    assert "note" in meta


def test_species_without_cultivars_unaffected():
    tool = _tool()
    chars = [
        {
            "PlantCharacteristicName": "Active Growth Period",
            "PlantCharacteristicValue": "Spring and Summer",
            "PlantCharacteristicCategory": "Morphology/Physiology",
            "CultivarName": None,
            "SynonymName": None,
        }
    ]
    with patch(
        "tooluniverse.usda_plants_tool.requests.get",
        side_effect=_responses({"Id": 15309, "Symbol": "ABBA"}, chars),
    ):
        result = tool.run({"symbol": "ABBA"})
    assert result["data"][0]["cultivar_name"] is None
    assert "cultivars" not in result["metadata"]
