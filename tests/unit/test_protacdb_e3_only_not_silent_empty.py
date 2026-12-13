"""PROTAC-DB E3-ligase-only search must not report a silent empty success.

`ProtacDB_search_protacs` advertised filtering "by target protein and/or E3
ligase" and the use case "comparing CRBN vs VHL-based PROTACs", so e3_ligase on
its own was an advertised query. But PROTAC-DB has no endpoint that lists PROTACs
by E3 ligase: the E3-only path browsed `/browse/compound`, whose records carry no
`e3_ligase` field at all (and which ignores an e3 filter), then filtered
client-side on that absent field. The filter matched nothing on every record, so
every E3-only query returned ``num_results: 0`` with ``status: success`` -- a
confidently empty answer for CRBN, which has thousands of PROTACs.

Measured live: ``/browse/compound`` returns all 15,502 compounds, 0 of the first
100 carry e3_ligase ('None' on every record), so e3_ligase='CRBN' alone returned
an empty success. The fix fails loudly and points the caller at target+e3_ligase
(which hits the target-search endpoint that does carry e3_ligase). The same
response now discloses the single-page cap: ``returned``, ``total_matching``
(matches for THIS query, not the database -- the old ``total_in_db`` was
mislabelled), ``truncated`` / ``has_more`` and ``result_limit``.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from jsonschema import validate

from tooluniverse.protacdb_tool import ProtacDBTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "protacdb_tools.json"
)

# A target-search compound (carries e3_ligase) plus the trailing meta element.
COMPOUND = {
    "id_in_database": "4308",
    "short_target_name": "BRD4",
    "uniprot": "O60885",
    "e3_ligase": "CRBN",
    "smiles_canonical": "CC1=...",
    "dc50": 0.022,
}
META = {"total": 533, "start_page": 1, "end_page": 5}


def _config(name):
    return next(c for c in json.loads(CONFIG_PATH.read_text()) if c["name"] == name)


def _fake_session(payload):
    session = MagicMock()
    session.cookies.get.return_value = "xsrf-token"
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    session.post.return_value = response
    return session


def test_e3_only_returns_an_error_not_an_empty_success():
    """e3_ligase with no target errors loudly instead of returning []."""
    tool = ProtacDBTool(_config("ProtacDB_search_protacs"))
    result = tool.run({"operation": "search_protacs", "e3_ligase": "CRBN"})
    assert result["status"] == "error"
    assert "target" in result["error"].lower()
    # The defect was status=success with an empty data list; neither may appear.
    assert "data" not in result
    validate(result, _config("ProtacDB_search_protacs")["return_schema"])


def test_target_search_discloses_truncation_and_match_total():
    """A capped target search reports returned/total_matching/truncated."""
    tool = ProtacDBTool(_config("ProtacDB_search_protacs"))
    with patch.object(
        ProtacDBTool, "_get_session_with_xsrf", return_value=_fake_session([COMPOUND, META])
    ):
        result = tool.run(
            {"operation": "search_protacs", "target": "BRD4", "max_results": 5}
        )
    assert result["status"] == "success"
    assert result["returned"] == 1
    assert result["total_matching"] == 533  # matches this query, not the DB size
    assert result["truncated"] is True and result["has_more"] is True
    assert result["result_limit"] == 5
    assert result["data"][0]["e3_ligase"] == "CRBN"
    validate(result["data"], _config("ProtacDB_search_protacs")["return_schema"])
