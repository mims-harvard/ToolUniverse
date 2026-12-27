"""Regression guard: EnrichrTool must not print to stdout.

EnrichrTool emitted diagnostic lines via print() (e.g.
"[enrichr_api] Using the official gene name: 'IL6' instead of IL6" and
"Official gene names: [...]"). Because tool output is consumed as JSON by the
CLI / MCP / SDK, those lines polluted stdout and broke `tu run ... | jq`. The
messages were moved to logger.debug so they no longer contaminate stdout.
"""

import io
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.enrichr_tool import EnrichrTool


def _tool():
    return EnrichrTool(
        {
            "name": "enrichr_gene_enrichment_analysis",
            "type": "EnrichrTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


@pytest.mark.unit
def test_source_has_no_print_calls():
    src = Path("src/tooluniverse/enrichr_tool.py").read_text()
    assert "print(" not in src


@pytest.mark.unit
def test_resolving_gene_names_writes_nothing_to_stdout():
    class _Resp:
        status_code = 200
        ok = True

        def json(self):
            return [{"query": "il6", "symbol": "IL6", "alias": ["IFNB2"]}]

        def raise_for_status(self):
            return None

    buf = io.StringIO()
    with patch("tooluniverse.enrichr_tool.requests.post", return_value=_Resp()):
        with redirect_stdout(buf):
            symbols = _tool()._official_symbols(["il6"])
    assert symbols == {"il6": "IL6"}
    assert buf.getvalue() == ""
