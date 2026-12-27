"""arrayexpress_get_experiment_files dropped each file's BioStudies ``attributes``.

The tool's description promises to distinguish "raw data files, processed data
files, and MAGE-TAB annotation files", but BioStudies records that role ONLY in
the file's ``attributes`` list (Description "Processed Data", Type "SDRF File" /
"IDF File", Format "tab-delimited text"); the top-level ``type`` is the bare
literal "file" for every entry. The wrapper kept name/size/type and dropped
``attributes``, so a caller could not tell a processed-data matrix from a
MAGE-TAB annotation file. Shapes below are trimmed from the real study record
E-GEOD-26319 as the live BioStudies API returns it.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.arrayexpress_tool import ArrayExpressRESTTool

pytestmark = pytest.mark.unit


def _tool():
    return ArrayExpressRESTTool({"name": "arrayexpress_get_experiment_files"})


SECTION = {
    "type": "Study",
    "files": [
        [
            {
                "path": "GSM646313_sample_table.txt",
                "size": 843671,
                "type": "file",
                "attributes": [{"name": "Description", "value": "Processed Data"}],
            },
            {
                "path": "E-GEOD-26319.sdrf.txt",
                "size": 5000,
                "type": "file",
                "attributes": [
                    {"name": "Type", "value": "SDRF File"},
                    {"name": "Format", "value": "tab-delimited text"},
                    {
                        "name": "Description",
                        "value": "Sample and Data Relationship Format (SDRF)",
                    },
                ],
            },
        ]
    ],
}


def _attr(file_obj, name):
    for a in file_obj.get("attributes", []):
        if a.get("name") == name:
            return a.get("value")
    return None


def test_file_role_attributes_reach_the_caller():
    files = _tool()._extract_files_from_section(SECTION)
    assert len(files) == 2

    # The top-level type is uninformative for both, so the role has to come
    # from attributes.
    assert all(f["type"] == "file" for f in files)

    processed, sdrf = files
    assert _attr(processed, "Description") == "Processed Data"
    # The MAGE-TAB annotation file is distinguishable only via its attributes.
    assert _attr(sdrf, "Type") == "SDRF File"
    assert _attr(sdrf, "Format") == "tab-delimited text"


def test_missing_attributes_become_an_empty_list_not_a_dropped_key():
    section = {"type": "Study", "files": [{"path": "a.txt", "size": 1, "type": "file"}]}
    files = _tool()._extract_files_from_section(section)
    assert files[0]["attributes"] == []
