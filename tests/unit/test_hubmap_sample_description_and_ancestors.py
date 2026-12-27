"""Guard: HuBMAP_get_sample returns the specimen description and its ancestors.

Measured against the live HuBMAP search API on 2026-12-13. ``HuBMAP_get_sample``
promises the "full record" of a tissue Sample, yet:

* it dropped the specimen's own free-text ``description`` (e.g. "Tissue block
  from right upper lobe, embedded and frozen in OCT.") on every call; and
* it surfaced ``descendants`` (what was derived from the sample) but not the
  mirror -- ``ancestors`` / ``immediate_ancestor_ids`` -- so a section's parent
  block, the organ and the donor it came from were unreachable, even though the
  same record carries them.

The fixture is the shape the live record has. The pre-fix wrapper returns a
dict with no ``description`` and no ancestor keys, so both assertions are RED on
origin/main.
"""

from unittest.mock import patch

import pytest

from tooluniverse.hubmap_sample_tool import HuBMAPSampleTool

pytestmark = pytest.mark.unit


def _tool():
    return HuBMAPSampleTool(
        {"name": "HuBMAP_get_sample", "fields": {"operation": "get_sample"}}
    )


# A Section record as the HuBMAP search API returns it (trimmed to the keys
# under test). It carries its own description, the full ancestor chain and the
# immediate parent id.
_SAMPLE = {
    "hubmap_id": "HBM945.KBTV.884",
    "uuid": "sec-uuid",
    "entity_type": "Sample",
    "sample_category": "section",
    "description": "20 micron section cut from the parent block.",
    "origin_samples": [{"organ": "LU"}],
    "donor": {"hubmap_id": "HBM.DONOR.9"},
    "descendants": [{"uuid": "ds-1", "dataset_type": "CODEX"}],
    "descendant_ids": ["ds-1", "ds-2"],
    "immediate_descendant_ids": ["ds-1"],
    "ancestors": [
        {"uuid": "don-uuid", "hubmap_id": "HBM.DONOR.9", "entity_type": "Donor"},
        {
            "uuid": "org-uuid",
            "hubmap_id": "HBM123.ORGAN.1",
            "entity_type": "Sample",
            "sample_category": "organ",
            "organ": "LU",
        },
        {
            "uuid": "blk-uuid",
            "hubmap_id": "HBM456.BLCK.2",
            "entity_type": "Sample",
            "sample_category": "block",
        },
    ],
    "ancestor_ids": ["don-uuid", "org-uuid", "blk-uuid"],
    "immediate_ancestor_ids": ["blk-uuid"],
}


def _hit():
    return {"hits": {"hits": [{"_source": _SAMPLE}]}}


@patch.object(HuBMAPSampleTool, "_post")
def test_get_sample_returns_specimen_description(mock_post):
    """The specimen's own free-text description reaches the caller."""
    mock_post.return_value = _hit()
    data = _tool().run({"hubmap_id": "HBM945.KBTV.884"})["data"]
    assert data["description"] == "20 micron section cut from the parent block."


@patch.object(HuBMAPSampleTool, "_post")
def test_get_sample_returns_upstream_provenance(mock_post):
    """Ancestors / immediate_ancestor_ids mirror the descendants linkage."""
    mock_post.return_value = _hit()
    data = _tool().run({"hubmap_id": "HBM945.KBTV.884"})["data"]

    assert data["immediate_ancestor_ids"] == ["blk-uuid"]
    assert data["ancestor_count"] == 3
    # Parent block is reachable through the ancestors rows.
    parents = {a.get("hubmap_id") for a in data["ancestors"]}
    assert "HBM456.BLCK.2" in parents
    # Each row carries only the keys the index actually stores.
    organ_row = next(a for a in data["ancestors"] if a.get("sample_category") == "organ")
    assert organ_row["organ"] == "LU"
