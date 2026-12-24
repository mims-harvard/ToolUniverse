"""An entry without the annotation asked for is described in words, not as a JSON path."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.uniprot_tool import UniProtRESTTool

ENTRY = {
    "entryType": "UniProtKB reviewed (Swiss-Prot)",
    "primaryAccession": "P22303",
    "comments": [],
    "features": [],
}


def _run(path):
    tool = UniProtRESTTool(
        {
            "name": "x",
            "type": "UniProtRESTTool",
            "parameter": {
                "type": "object",
                "properties": {"accession": {"type": "string"}},
            },
            "fields": {
                "endpoint": "https://rest.uniprot.org/uniprotkb/{accession}.json",
                "extract_path": path,
            },
        }
    )
    response = MagicMock(status_code=200, ok=True)
    response.json.return_value = ENTRY
    with patch("tooluniverse.uniprot_tool.requests.get", return_value=response):
        return tool.run({"accession": "P22303"})


@pytest.mark.unit
@pytest.mark.parametrize(
    "path, words",
    [
        ("kinetic_parameters", "enzyme kinetics"),
        ("features[?(@.type=='VARIANT')]", "natural variants"),
        ("proteinDescription.alternativeNames[*].fullName.value", "alternative names"),
    ],
)
def test_the_message_names_the_entry_and_what_it_lacks(path, words):
    answer = _run(path)
    assert answer["status"] == "error"
    assert "P22303 was found" in answer["error"]
    assert words in answer["error"]
    assert "path" not in answer["error"].lower()


def test_every_path_a_shipped_tool_reads_has_words_for_it():
    """A path with no wording falls back to the JSONPath this message replaces.

    The wording map started with seven of the eleven paths the configs use, so
    UniProt_get_features_by_accession still answered an entry with no features
    with the raw "features" path.
    """
    configs = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src/tooluniverse/data/uniprot_tools.json"
        ).read_text()
    )
    paths = {
        (tool.get("fields") or {}).get("extract_path")
        for tool in configs
        if (tool.get("fields") or {}).get("extract_path")
    }
    assert not sorted(paths - set(UniProtRESTTool._WHAT_A_PATH_READS))
