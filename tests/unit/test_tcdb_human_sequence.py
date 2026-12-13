"""Regression: TCDB human_info carries the protein sequence human.csv answers.

TCDB's ``human.csv`` has six columns -- Name, Symbol, Aliases, Accession,
TCID, Sequence. The parser read only the first five and dropped the sequence,
so a ``TCDB_get_transporter`` lookup that returned "human gene info" withheld
the amino-acid sequence, which is the one piece of that info not reproducible
from the TC number and has no other route through this tool.

The guard parses a six-column row the way live human.csv is shaped and asserts
the sequence reaches the parsed record. It fails on the pre-fix parser.
"""

import pytest

from tooluniverse.tcdb_tool import TCDBTool

pytestmark = pytest.mark.unit

# One header row plus one data row, mirroring the live human.csv column order.
_HUMAN_CSV = (
    "Name,Symbol,Aliases,Accession,TCID,Sequence\r\n"
    '"ATP-binding cassette A2",ABCA2,,Q9BZC7,3.A.1.211.3,MGFLHQLQLLLWK\r\n'
)


def _human_dict(monkeypatch):
    # Isolate from the shared class-level cache so the parse runs fresh.
    monkeypatch.setattr(TCDBTool, "_cache", {})
    tool = TCDBTool({"name": "TCDB_get_transporter", "fields": {}})
    monkeypatch.setattr(tool, "_fetch_and_cache", lambda key, url: _HUMAN_CSV)
    return tool._get_human_transporters()


def test_human_info_includes_sequence(monkeypatch):
    humans = _human_dict(monkeypatch)
    rec = humans["Q9BZC7"]
    assert rec["sequence"] == "MGFLHQLQLLLWK"
    # The columns it always carried are untouched.
    assert rec["symbol"] == "ABCA2"
    assert rec["tc_number"] == "3.A.1.211.3"
