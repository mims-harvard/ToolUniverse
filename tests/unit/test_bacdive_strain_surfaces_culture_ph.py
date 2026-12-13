"""BacDive_get_strain dropped the culture pH it promises.

The tool's description says it returns "culture temperatures, pH, and media",
and BacDive curates a "culture pH" block (pH value, ability, min/max type, and a
tolerance class such as "acidophile") right beside "culture temp" under "Culture
and growth conditions". The wrapper extracted "culture temp" but never read
"culture pH", so every strain with pH data returned it silently dropped. It is
now surfaced as data["culture_pH"]; nothing else changes.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.bacdive_tool import BacDiveTool

pytestmark = pytest.mark.unit

# Shape mirrors the live /fetch/131 record (Alicyclobacillus): a "culture pH"
# list sits beside "culture temp" in "Culture and growth conditions".
RECORD = {
    "General": {"BacDive-ID": 131, "description": "Test strain"},
    "Name and taxonomic classification": {"genus": "Alicyclobacillus"},
    "Morphology": {},
    "Culture and growth conditions": {
        "culture temp": [{"temperature": "37", "growth": "positive", "type": "growth"}],
        "culture pH": [
            {"ability": "positive", "type": "maximum", "pH": "6"},
            {
                "ability": "positive",
                "type": "minimum",
                "pH": "3",
                "PH range": "acidophile",
            },
        ],
    },
    "Physiology and metabolism": {},
    "Isolation, sampling and environmental information": {},
    "Safety information": {},
}

API_BODY = {"results": {"131": RECORD}}


def _run():
    tool = BacDiveTool(
        {"name": "BacDive_get_strain", "fields": {"operation": "get_strain"}}
    )
    resp = MagicMock(status_code=200)
    resp.json.return_value = API_BODY
    with patch("tooluniverse.bacdive_tool.requests.get", return_value=resp):
        return tool.run({"bacdive_id": 131})


def test_culture_ph_block_is_surfaced():
    """The curated culture pH block is read and surfaced, not dropped."""
    data = _run()["data"]
    assert "culture_pH" in data, "culture pH was dropped by the wrapper"
    ph = data["culture_pH"]
    assert [p["pH"] for p in ph] == ["6", "3"]
    assert ph[1]["type"] == "minimum"
    assert ph[1]["ability"] == "positive"
    assert ph[1]["ph_range"] == "acidophile"


def test_temperatures_still_surfaced():
    """Adding culture pH does not disturb the existing temperature block."""
    data = _run()["data"]
    assert data["culture_temperatures"][0]["temperature"] == "37"
