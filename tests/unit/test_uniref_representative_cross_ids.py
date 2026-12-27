"""UniRef_get_cluster's representative member must carry its cross-threshold ids.

Every member row carries `uniref50Id`, `uniref100Id` and `uniparcId` -- the
same sequence's clusters at the other identity thresholds and its UniParc id --
through the shared `_member` helper. The representative member, built by a
separate hand-written dict, dropped all three. The representative is the
sequence the cluster is named for and is NOT repeated in the members list
(UniRef90_P05067 answers 253 members beside a 254th that is the
representative), so those join keys had no path to the caller at all.

Measured live before the fix: UniRef90_P05067's representative_member returned
member_id/organism/accessions/sequence_length only, while the raw
representativeMember held uniref50Id UniRef50_P05067, uniref100Id
UniRef100_P05067 and uniparcId UPI000002DB1C, and A4_HUMAN was absent from the
253-row members list.

Mocks the HTTP layer against the real cluster shape. Red on origin/main: the
three ids are absent from the output and undeclared in the schema.
"""

import json
from pathlib import Path

import tooluniverse.uniref_tool as uniref_mod
from tooluniverse.uniref_tool import UniRefTool

_CLUSTER = {
    "id": "UniRef90_P05067",
    "name": "Cluster: Amyloid-beta precursor protein",
    "entryType": "UniRef90",
    "memberCount": 254,
    "updated": "2024-01-01",
    "seedId": "P05067",
    "commonTaxon": {"scientificName": "Amniota", "taxonId": 32524},
    "representativeMember": {
        "memberId": "A4_HUMAN",
        "memberIdType": "UniProtKB ID",
        "organismName": "Homo sapiens",
        "organismTaxId": 9606,
        "sequenceLength": 770,
        "proteinName": "Amyloid-beta precursor protein",
        "accessions": ["P05067"],
        "uniref50Id": "UniRef50_P05067",
        "uniref100Id": "UniRef100_P05067",
        "uniparcId": "UPI000002DB1C",
        "sequence": {"value": "MLP", "length": 770},
    },
    # The representative (A4_HUMAN) is deliberately NOT in members.
    "members": [
        {
            "memberId": "G3SBH9_GORGO",
            "memberIdType": "UniProtKB ID",
            "accessions": ["G3SBH9"],
            "organismName": "Gorilla gorilla gorilla",
            "organismTaxId": 9595,
            "proteinName": "APP",
            "sequenceLength": 770,
            "uniref50Id": "UniRef50_P05067",
            "uniref100Id": "UniRef100_G3SBH9",
            "uniparcId": "UPI0001D5E1AA",
        }
    ],
}


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_representative_member_carries_cross_threshold_ids(monkeypatch):
    monkeypatch.setattr(
        uniref_mod.requests, "get", lambda *a, **k: _FakeResp(_CLUSTER)
    )
    tool = UniRefTool({"fields": {"endpoint": "get_cluster"}})
    out = tool.run({"cluster_id": "UniRef90_P05067"})
    rep = out["data"]["representative_member"]
    assert rep["uniref50_id"] == "UniRef50_P05067"
    assert rep["uniref100_id"] == "UniRef100_P05067"
    assert rep["uniparc_id"] == "UPI000002DB1C"
    # And the representative is genuinely not reachable via members.
    assert "A4_HUMAN" not in [m["member_id"] for m in out["data"]["members"]]


def test_representative_schema_declares_cross_threshold_ids():
    cfg = json.loads(
        (
            Path(uniref_mod.__file__).parent / "data" / "uniref_tools.json"
        ).read_text()
    )
    tool = [t for t in cfg if t["name"] == "UniRef_get_cluster"][0]
    rep_props = tool["return_schema"]["oneOf"][0]["properties"][
        "representative_member"
    ]["properties"]
    for field in ("uniref50_id", "uniref100_id", "uniparc_id"):
        assert field in rep_props, f"representative_member schema missing {field}"
