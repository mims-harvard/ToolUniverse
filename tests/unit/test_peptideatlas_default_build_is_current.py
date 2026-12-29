"""PeptideAtlas answered from a build two years behind the newest Human one.

The `atlas_build_id` select on the live GetPeptides form listed these Human
core builds on 2026-12-28:

    526 Human 2022-01   550 Human 2023-01   572 Human 2024-01
    592 Human 2025-01   607 Human 2026-01

572 (Human 2024-01) was the tool's default and still answers; 607 is the newest
Human build. A caller who did not pass `atlas_build_id` got the 2024 atlas.

Offline: `requests.get` is patched and the params it was handed are asserted.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import peptideatlas_tool as P

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"

CURRENT_BUILD = 607


def _response():
    response = MagicMock()
    response.status_code = 200
    response.url = "https://db.systemsbiology.net/sbeams/cgi/PeptideAtlas/GetPeptides"
    response.json.return_value = [
        {"peptide_accession": "PAp00000092", "peptide_sequence": "AAAAAAAAAAAAAK"}
    ]
    return response


def _tool():
    return P.PeptideAtlasGetObservedPeptidesTool(
        {
            "name": "PeptideAtlas_get_observed_peptides",
            "type": "PeptideAtlasGetObservedPeptidesTool",
        }
    )


def test_the_build_actually_sent_is_the_newest_human_build():
    with patch.object(P.requests, "get", return_value=_response()) as get:
        result = _tool().run({"biosequence_name": "P02768"})

    assert result["status"] == "success"
    assert get.call_args.kwargs["params"]["atlas_build_id"] == CURRENT_BUILD
    assert result["metadata"]["atlas_build_id"] == CURRENT_BUILD


def test_a_caller_can_still_ask_for_an_older_build():
    """572 still answers; only the default moved."""
    with patch.object(P.requests, "get", return_value=_response()) as get:
        result = _tool().run({"biosequence_name": "P02768", "atlas_build_id": 572})

    assert get.call_args.kwargs["params"]["atlas_build_id"] == 572
    assert result["metadata"]["atlas_build_id"] == 572


def test_every_place_that_names_the_default_names_the_same_build():
    """Four places told the caller the default was Human 2024-01 / 572."""
    config = next(
        t
        for t in json.loads((DATA / "peptideatlas_tools.json").read_text())
        if t["name"] == "PeptideAtlas_get_observed_peptides"
    )
    blurb = config["description"]
    build_param = config["parameter"]["properties"]["atlas_build_id"]["description"]
    module = Path(P.__file__).read_text()

    for text in (blurb, build_param):
        assert str(CURRENT_BUILD) in text and "2026-01" in text
        assert "572" not in text and "2024-01" not in text
    assert "572" not in module and "2024-01" not in module
    assert f"_DEFAULT_BUILD_ID = {CURRENT_BUILD}" in module
