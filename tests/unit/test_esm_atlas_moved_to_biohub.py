"""The ESM Atlas tools reach Biohub, and only MGYP lookups need a key.

``api.esmatlas.com`` answers 410 Gone for every path and its own body names the
replacements. Two of them are used here, and which one answers decides whether
a key is needed, so these tests pin the routing rather than only the parsing:

* the public Atlas API serves a protein identified by UniProt accession,
  sequence or hash, with **no credentials at all**;
* only an MGYP accession falls to the legacy route, which needs ``ESM_API_KEY``.

A regression that quietly sent the keyless identifiers down the legacy route
would turn three working tools into three that ask for a key, and nothing but a
routing test catches that.
"""

import json
import os
from pathlib import Path

import pytest

from tooluniverse.esm_atlas_tool import (
    ATLAS_API,
    LEGACY_MGYP_STRUCTURE,
    ESMAtlasTool,
    parse_pdb_backbone,
    sequence_hash,
)

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"
CONFIGS = {
    config["name"]: config
    for config in json.loads((DATA / "esm_atlas_tools.json").read_text())
}

SEQUENCE = "MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSH"
HASH = sequence_hash(SEQUENCE)

PDB_TEXT = "\n".join(
    [
        "REMARK   0 TEST",
        "ATOM      1  N   MET A   1      00.000  0.000  0.000  1.00  0.53           N",
        "ATOM      2  CA  MET A   1      00.000  0.000  0.000  1.00  0.53           C",
        "ATOM      3  CA  VAL A   2      00.000  0.000  0.000  1.00  0.67           C",
        "ATOM      4  CA  LEU A   3      00.000  0.000  0.000  1.00  0.91           C",
        "END",
    ]
)

RECORD = {
    "protein_hash": HASH,
    "sequence": SEQUENCE,
    "sequence_length": len(SEQUENCE),
    "pdb": PDB_TEXT,
    "residues_plddt": [0.53, 0.67, 0.91],
    "mean_plddt": 0.7033,
    "ptm": 0.75,
    "accession": "639342735",
    "source": "img_m",
    "folded_on_demand": False,
}


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else json.dumps(payload or {})

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


@pytest.fixture
def calls(monkeypatch):
    """Record every request the tool makes, and answer from a fixture."""
    seen = []

    def fake_get(url, headers=None, timeout=None):
        seen.append({"url": url, "headers": dict(headers or {})})
        if url.startswith(f"{ATLAS_API}/uniprot/"):
            return FakeResponse(
                payload={
                    "accession": "P69905",
                    "sequence": SEQUENCE,
                    "protein_hash": HASH,
                }
            )
        if url.startswith(f"{ATLAS_API}/proteins/"):
            return FakeResponse(payload=RECORD)
        if url.startswith(LEGACY_MGYP_STRUCTURE):
            return FakeResponse(text=PDB_TEXT)
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr("tooluniverse.esm_atlas_tool.requests.get", fake_get)
    return seen


def run(tool_name, **arguments):
    return ESMAtlasTool(CONFIGS[tool_name]).run(arguments)


# ---------------------------------------------------------------------------
# the address itself
# ---------------------------------------------------------------------------


def test_no_tool_still_points_at_the_retired_host():
    """api.esmatlas.com answers 410 for every path, so nothing may name it."""
    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "esm_atlas_tool.py"
    ).read_text()
    # The module names the retired host in prose, to explain why it moved; what
    # must not survive is a URL anything could still be sent to.
    assert "https://api.esmatlas.com" not in source
    assert ATLAS_API.startswith("https://biohub.ai/")
    assert LEGACY_MGYP_STRUCTURE.startswith("https://biohub.ai/")


def test_the_hash_is_the_md5_of_the_sequence():
    """The Atlas key is derivable locally, which is what keeps lookups keyless.

    Checked against the live resolver: GET /uniprot/P69905 returns a sequence
    and a protein_hash, and the hash is the MD5 of that sequence.
    """
    import hashlib

    assert sequence_hash(SEQUENCE) == hashlib.md5(SEQUENCE.encode()).hexdigest()
    assert sequence_hash(f"  {SEQUENCE.lower()}  ") == sequence_hash(SEQUENCE)


# ---------------------------------------------------------------------------
# routing: which identifiers cost a key
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tool_name",
    ["ESMAtlas_get_structure", "ESMAtlas_get_confidence", "ESMAtlas_get_sequence"],
)
@pytest.mark.parametrize(
    "identifier",
    [{"uniprot_id": "P69905"}, {"protein_hash": HASH}],
)
def test_the_public_identifiers_send_no_credentials(
    tool_name, identifier, calls, monkeypatch
):
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    result = run(tool_name, **identifier)
    assert result["status"] == "success", result
    assert calls, "the tool made no request"
    for call in calls:
        assert call["url"].startswith(ATLAS_API), call["url"]
        assert "Authorization" not in call["headers"], call


def test_a_sequence_is_resolved_without_any_lookup_call(calls, monkeypatch):
    """The MD5 is computed locally, so a sequence costs one request, not two."""
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    result = run("ESMAtlas_get_confidence", sequence=f">header\n{SEQUENCE}\n")
    assert result["status"] == "success"
    assert [call["url"] for call in calls] == [f"{ATLAS_API}/proteins/{HASH}"]
    assert result["data"]["resolved_from"] == "sequence"


def test_an_mgyp_accession_without_a_key_names_the_keyless_identifiers(monkeypatch):
    """The error has to be actionable: three identifiers work with no key."""
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    result = run("ESMAtlas_get_structure", mgnify_id="MGYP000911143359")
    assert result["status"] == "error"
    assert "ESM_API_KEY" in result["error"]
    assert "https://biohub.ai/api-access/api-keys" in result["error"]
    for keyless in ("uniprot_id", "sequence", "protein_hash"):
        assert keyless in result["error"]


def test_an_mgyp_accession_with_a_key_uses_the_legacy_route(calls, monkeypatch):
    monkeypatch.setenv("ESM_API_KEY", "test-token")
    result = run("ESMAtlas_get_structure", mgnify_id="MGYP000911143359")
    assert result["status"] == "success"
    assert calls[0]["url"] == f"{LEGACY_MGYP_STRUCTURE}/MGYP000911143359.pdb"
    assert calls[0]["headers"]["Authorization"] == "Bearer test-token"
    assert "legacy" in result["source_api"]


def test_a_malformed_mgyp_is_refused_before_a_request_is_made(monkeypatch):
    """The legacy route answers 400 for anything but MGYP + twelve digits."""
    monkeypatch.setenv("ESM_API_KEY", "test-token")
    result = run("ESMAtlas_get_structure", mgnify_id="MGYP123")
    assert result["status"] == "error"
    assert "twelve digits" in result["error"]


def test_no_identifier_at_all_lists_the_four(monkeypatch):
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    result = run("ESMAtlas_get_sequence")
    assert result["status"] == "error"
    for name in ("mgnify_id", "uniprot_id", "protein_hash"):
        assert name in result["error"]


# ---------------------------------------------------------------------------
# what each operation returns
# ---------------------------------------------------------------------------


def test_confidence_reports_the_scale_it_is_on(calls, monkeypatch):
    """0-1 and 0-100 pLDDT both exist in this API; an unlabelled array is a trap."""
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    data = run("ESMAtlas_get_confidence", protein_hash=HASH)["data"]
    assert data["plddt_scale"] == "0-1"
    assert data["plddt"] == RECORD["residues_plddt"]
    assert data["ptm"] == RECORD["ptm"]
    assert data["num_residues"] == 3


def test_a_pae_request_is_refused_rather_than_quietly_dropped(monkeypatch):
    """The retired API served a PAE matrix; neither replacement does."""
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    result = run("ESMAtlas_get_confidence", protein_hash=HASH, include_pae=True)
    assert result["status"] == "error"
    assert "PAE" in result["error"]


def test_the_legacy_route_says_ptm_is_not_available_there(calls, monkeypatch):
    monkeypatch.setenv("ESM_API_KEY", "test-token")
    data = run("ESMAtlas_get_confidence", mgnify_id="MGYP000911143359")["data"]
    assert data["ptm"] is None
    assert data["plddt"] == [0.53, 0.67, 0.91]
    assert data["plddt_precision"] == "two decimals"
    assert "pTM is not in the structure" in data["note"]


def test_the_legacy_route_reads_the_sequence_out_of_the_structure(calls, monkeypatch):
    monkeypatch.setenv("ESM_API_KEY", "test-token")
    result = run("ESMAtlas_get_sequence", mgnify_id="MGYP000911143359")
    assert result["sequence"] == "MVL"
    assert result["length"] == 3
    assert "read from the residue names" in result["note"]


def test_parse_pdb_backbone_counts_one_residue_per_ca():
    sequence, plddt = parse_pdb_backbone(PDB_TEXT)
    assert sequence == "MVL"
    assert plddt == [0.53, 0.67, 0.91]


def test_mmcif_is_refused_on_the_public_route_with_the_route_that_has_it(
    calls, monkeypatch
):
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    result = run("ESMAtlas_get_structure", protein_hash=HASH, format="mmcif")
    assert result["status"] == "error"
    assert "mgnify_id" in result["error"]


def test_every_success_says_which_route_answered(calls, monkeypatch):
    monkeypatch.delenv("ESM_API_KEY", raising=False)
    for tool_name in CONFIGS:
        result = run(tool_name, uniprot_id="P69905")
        payload = result.get("data", result)
        assert "no key required" in payload["source_api"], tool_name


# ---------------------------------------------------------------------------
# against the live service
# ---------------------------------------------------------------------------

pytestmark_live = pytest.mark.skipif(
    os.environ.get("TOOLUNIVERSE_LIVE_TESTS") != "1",
    reason="set TOOLUNIVERSE_LIVE_TESTS=1 to call the live Atlas API",
)


@pytest.mark.network
@pytestmark_live
def test_live_public_route_needs_no_key_and_carries_every_field():
    """The whole point of the repoint: three fields, one request, no key."""
    os.environ.pop("ESM_API_KEY", None)
    result = run("ESMAtlas_get_sequence", uniprot_id="P69905")
    assert result["status"] == "success"
    assert result["sequence"].startswith("MVLSPADKTNVKAAWGK")
    confidence = run("ESMAtlas_get_confidence", sequence=result["sequence"])["data"]
    assert confidence["ptm"] is not None
    assert len(confidence["plddt"]) == result["length"]
    structure = run("ESMAtlas_get_structure", protein_hash=result["protein_hash"])
    assert structure["status"] == "success"
    parsed_sequence, parsed_plddt = parse_pdb_backbone(structure["structure"])
    # The structure, the sequence and the confidence are the same protein.
    assert parsed_sequence == result["sequence"]
    assert len(parsed_plddt) == len(confidence["plddt"])
