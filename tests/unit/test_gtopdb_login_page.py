"""GtoPdb's login page must not be read as a table without the drug in it."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import tooluniverse.gtopdb_tool as gtopdb

pytestmark = pytest.mark.unit
CONFIGS = json.loads(
    (Path(__file__).parents[2] / "src/tooluniverse/data/gtopdb_tools.json").read_text()
)
CALLS = {
    "GtoPdb_search_targets": {"name": "EGFR"},
    "GtoPdb_search_ligands": {"name": "aspirin"},
    "GtoPdb_get_interactions": {"gene_symbol": "KRAS"},
    "GtoPdb_get_ligand_properties": {"ligandId": 4139},
}


@pytest.mark.parametrize("name", CALLS)
def test_a_login_page_is_an_error_not_zero_matches(name):
    """Every search answered 'total_matches: 0', for aspirin as well."""
    page = Mock(status_code=200, text="\n\n<!DOCTYPE html>\n<title>GtoPdb Login")
    config = next(t for t in CONFIGS if t["name"] == name)
    gtopdb.clear_bulk_cache()
    with patch.object(gtopdb, "request_with_retry", return_value=page):
        result = gtopdb.GtoPdbRESTTool(config).run(CALLS[name])
    assert result["status"] == "error"
    assert "log in" in result["error"]
    assert not gtopdb._BULK_CACHE
