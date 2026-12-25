"""Each EMA tool has one operation, so the caller need not name it."""

import json
from pathlib import Path
from unittest.mock import patch

import jsonschema
import pytest

from tooluniverse.ema_medicines_tool import EMAMedicinesTool

pytestmark = pytest.mark.unit
CONFIGS = json.loads(
    (
        Path(__file__).parents[2] / "src/tooluniverse/data/ema_medicines_tools.json"
    ).read_text()
)


@pytest.mark.parametrize(
    "name,arguments,method",
    [
        ("EMA_search_medicines", {"query": "semaglutide"}, "_search"),
        ("EMA_get_medicine_details", {"medicine_name": "Eliquis"}, "_get_details"),
    ],
)
def test_the_operation_may_be_left_out(name, arguments, method):
    """'semaglutide' alone was refused: 'operation' is a required property."""
    config = next(t for t in CONFIGS if t["name"] == name)
    jsonschema.validate(arguments, config["parameter"])
    with patch.object(EMAMedicinesTool, method, return_value={"ok": 1}) as called:
        assert EMAMedicinesTool(config).run(arguments) == {"ok": 1}
    called.assert_called_once()
