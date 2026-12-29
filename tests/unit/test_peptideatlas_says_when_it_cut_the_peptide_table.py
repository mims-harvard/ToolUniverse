"""PeptideAtlas returned a full page of peptides as if it were all of them.

``GetPeptides`` honours ``row_limit`` exactly and reports no total, so a full
page was indistinguishable from a complete answer. The tool's own description
says P02768 (serum albumin) has "several thousand" observed peptides, yet a
default call returned 500 rows with ``returned_count: 500`` and nothing saying
more existed. Measured live on 2026-12-29 against build 607:

    row_limit=500 -> 500 records
    row_limit=501 -> 501 records

One row more than the caller asked for is now requested; the extra row proves
there is another page and is not returned.

No network: the CGI response is faked and the request is asserted on.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.peptideatlas_tool import PeptideAtlasGetObservedPeptidesTool

pytestmark = pytest.mark.unit


def _peptides(count):
    return [
        {
            "peptide_accession": f"PAp{index:08d}",
            "peptide_sequence": "PEPTIDE",
            "n_observations": index,
        }
        for index in range(count)
    ]


def _tool():
    return PeptideAtlasGetObservedPeptidesTool(
        {
            "name": "PeptideAtlas_get_observed_peptides",
            "parameter": {"properties": {}, "required": []},
        }
    )


@pytest.fixture
def served(monkeypatch):
    """Answer with as many rows as row_limit asks for, up to `available`."""
    state = {"available": 0, "row_limit": None}

    def fake_get(url, params=None, headers=None, timeout=None):
        asked = int(params["row_limit"])
        state["row_limit"] = asked
        return SimpleNamespace(
            status_code=200,
            url=url,
            text="",
            json=lambda: _peptides(min(asked, state["available"])),
        )

    monkeypatch.setattr("tooluniverse.peptideatlas_tool.requests.get", fake_get)
    return state


def test_a_cut_table_says_so_and_returns_the_asked_for_number(served):
    served["available"] = 4000

    result = _tool().run({"biosequence_name": "P02768", "row_limit": 500})

    assert result["status"] == "success"
    # The extra probe row is not passed on.
    assert len(result["data"]) == 500
    assert served["row_limit"] == 501

    meta = result["metadata"]
    assert meta["returned_count"] == 500
    # Both of these are absent on origin/main.
    assert meta["has_more"] is True
    assert meta["truncated"] is True
    assert "more than 500" in meta["warning"]
    assert "P02768" in meta["warning"]


def test_a_complete_table_is_not_marked_truncated(served):
    served["available"] = 120

    result = _tool().run({"biosequence_name": "Q00001", "row_limit": 500})

    assert len(result["data"]) == 120
    meta = result["metadata"]
    assert meta["returned_count"] == 120
    assert meta["has_more"] is False
    assert meta["truncated"] is False
    assert "warning" not in meta


def test_exactly_row_limit_available_is_not_marked_truncated(served):
    """The off-by-one case the +1 probe exists to get right."""
    served["available"] = 500

    result = _tool().run({"biosequence_name": "Q00002", "row_limit": 500})

    assert len(result["data"]) == 500
    assert result["metadata"]["has_more"] is False


def test_no_peptides_at_all_is_still_an_error(served):
    served["available"] = 0

    result = _tool().run({"biosequence_name": "NOTAPROTEIN", "row_limit": 5})

    assert result["status"] == "error"
    assert "NOTAPROTEIN" in result["error"]
