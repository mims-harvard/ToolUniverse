"""cellosaurus_get_cell_line_info refused 94% of Cellosaurus.

The declared parameter pattern was ``^CVCL_[0-9]{4}$``, but a Cellosaurus
accession is ``CVCL_`` plus four *alphanumeric* characters. Measured against the
service's own index on 2026-12-29 through this family's own search tool:

    q=ac:/CVCL_..../                  -> total 169026
    q=ac:/CVCL_[0-9][0-9][0-9][0-9]/  -> total   9838

so 159,188 cell lines could not be asked for at all. ToolUniverse enforced the
pattern before the wrapper ran, and the refusal came back as a validation error:

    {"accession": "CVCL_A2EX"}
    -> "Parameter validation failed for 'accession': 'CVCL_A2EX' does not
        match '^CVCL_[0-9]{4}$'"

while the service serves that record (``CVCL_A2EX`` is "AS-FPH0", Felis catus).
The pattern also contradicted its own description ("must start with 'CVCL_'")
and the wrapper's runtime check (``accession.startswith("CVCL_")``), and it
refused rows the sibling search returns: ``cellosaurus_search_cell_lines(q=
"HeLa", size=3)`` gives ``CVCL_WH96`` ("HeLa 292") as its third row, and feeding
that accession to the detail tool was rejected.

On current origin/main ``test_declared_pattern_accepts_a_lettered_accession``
fails on the first assertion, with the committed pattern refusing CVCL_A2EX.
No network: the pattern is read from the committed config.
"""

import json
import re
from pathlib import Path

import pytest

_CONFIG = (
    Path(__file__).parent.parent.parent
    / "src"
    / "tooluniverse"
    / "data"
    / "cellosaurus_tools.json"
)

# Live accessions. The first two are lettered, which is the normal case; the
# third is HeLa, which the old pattern happened to allow.
_REAL_ACCESSIONS = ["CVCL_A2EX", "CVCL_WH96", "CVCL_0030"]


def _accession_pattern():
    tools = json.loads(_CONFIG.read_text(encoding="utf-8"))
    tool = next(t for t in tools if t["name"] == "cellosaurus_get_cell_line_info")
    return tool["parameter"]["properties"]["accession"]["pattern"]


def test_declared_pattern_accepts_a_lettered_accession():
    pattern = re.compile(_accession_pattern())
    for accession in _REAL_ACCESSIONS:
        assert pattern.match(accession), f"{accession} refused by {pattern.pattern}"


def test_declared_pattern_still_refuses_a_non_accession():
    pattern = re.compile(_accession_pattern())
    for junk in ("HeLa", "CVCL_", "CVCL_123", "CVCL_ABCDE", "ACH-000001", "cvcl_0030"):
        assert not pattern.match(junk), f"{junk} accepted by {pattern.pattern}"


def test_the_wrappers_own_check_agrees_with_the_declared_pattern():
    """The runtime check must not be laxer than the schema, or the two drift."""
    from tooluniverse.cellosaurus_tool import CellosaurusGetCellLineInfoTool

    tool = CellosaurusGetCellLineInfoTool(
        {
            "name": "cellosaurus_get_cell_line_info",
            "type": "CellosaurusGetCellLineInfoTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )
    result = tool.run({"accession": "CVCL_TOO_LONG"})
    assert result["status"] == "error"
    assert "CVCL_" in result["error"]


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
