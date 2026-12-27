"""Guard: MobiDB_get_protein surfaces the merged curated LIP set, not DisProt only.

MobiDB aggregates curated linear interacting peptides (LIPs) from seven sources
(DisProt, DIBS, ELM, IDEAL, LMPID, MFIB, MoMAP) into ``curated-lip-merge``.
``curated-lip-disprot`` is a single source among those and is frequently a
strict subset -- and for some proteins it is absent entirely while the merged
set has regions. Reading only the DisProt key therefore dropped curated LIPs
the description ("linear interacting peptides") promises, reporting an empty
list for a protein MobiDB does curate.

Measured live on mobidb.org before the fix:

    accession   curated-lip-disprot   curated-lip-merge   wrapper reported
    P04637      2 regions             4 regions           2 regions (dropped 2)
    Q9Y6K9      absent                5 regions           [] (dropped all 5)

The payload below is the shape MobiDB returns for Q9Y6K9: a merged LIP set with
five regions and no DisProt LIP entry. A DisProt-only read yields [] (red); the
merged read yields all five (green).
"""

from unittest.mock import patch

import pytest

from tooluniverse.mobidb_tool import MobiDBTool

pytestmark = pytest.mark.unit

# Minimal MobiDB payload mirroring Q9Y6K9: merged curated LIP present, the
# single-source DisProt LIP key absent.
_PAYLOAD = {
    "acc": "Q9Y6K9",
    "gene": "IKBKG",
    "name": "NEMO",
    "organism": "Homo sapiens",
    "length": 419,
    "sequence": "M" * 419,
    "curated-lip-merge": {
        "regions": [[49, 109], [194, 201], [227, 234], [300, 306], [385, 395]],
        "content_fraction": 0.227,
        "content_count": 95,
    },
    # Note: no "curated-lip-disprot" key -- MobiDB has no DisProt LIP entry here.
}


def test_get_protein_reports_merged_curated_lips():
    tool = MobiDBTool(
        {"name": "MobiDB_get_protein", "fields": {"endpoint": "get_protein"}}
    )
    with patch.object(MobiDBTool, "_fetch_protein_json", return_value=_PAYLOAD):
        result = tool.run({"accession": "Q9Y6K9"})

    assert result["status"] == "success"
    lip = result["data"]["curated_lip"]
    assert lip["regions"] == [
        [49, 109],
        [194, 201],
        [227, 234],
        [300, 306],
        [385, 395],
    ], "curated_lip must come from curated-lip-merge, not DisProt alone"
    assert lip["content_count"] == 95
    assert lip["content_fraction"] == 0.227
