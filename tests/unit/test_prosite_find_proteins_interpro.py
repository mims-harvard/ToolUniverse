"""PROSITE reverse lookup reads InterPro, not a live whole-proteome scan.

find_proteins_with_motif used to POST the signature to ScanProsite, which scans
all of Swiss-Prot server-side and streams every match; for a common signature
that response breaks the connection (measured: ChunkedEncodingError after 60s
for PS00029). InterPro already stores which proteins carry each PROSITE
signature, served paginated with match positions, so the tool reads that. These
tests pin the request shape (member database per accession, fallback, cursor)
and the response mapping, with the network stubbed.
"""

import pytest

from tooluniverse import prosite_tool
from tooluniverse.prosite_tool import PROSITETool

pytestmark = pytest.mark.unit


class _FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.text = ""

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(f"unexpected HTTP {self.status_code}")


def _tool():
    return PROSITETool(
        {
            "name": "ScanProsite_find_proteins_with_motif",
            "fields": {"endpoint": "find_proteins_with_motif"},
            "timeout": 10,
        }
    )


def test_maps_proteins_positions_and_cursor(monkeypatch):
    """A protein's metadata, every match fragment, and the next cursor map through."""
    payload = {
        "count": 42,
        "next": "https://www.ebi.ac.uk/interpro/api/x/?cursor=NEXT123&page_size=1",
        "results": [
            {
                "metadata": {
                    "accession": "P12345",
                    "name": "Example protein",
                    "gene": "EX1",
                    "length": 100,
                    "source_organism": {"scientificName": "Homo sapiens"},
                },
                "entries": [
                    {
                        "entry_protein_locations": [
                            {"fragments": [{"start": 5, "end": 10}]},
                            {"fragments": [{"start": 20, "end": 25}]},
                        ]
                    }
                ],
            }
        ],
    }
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append((url, params))
        return _FakeResponse(200, payload)

    monkeypatch.setattr(prosite_tool.requests, "get", fake_get)
    result = _tool().run({"signature_ac": "PS00022", "max_results": 1})

    assert result["status"] == "success"
    # A PS00xxx pattern is queried under the "prosite" member database.
    assert "/protein/reviewed/entry/prosite/PS00022/" in calls[0][0]
    protein = result["data"][0]
    assert protein["sequence_ac"] == "P12345"
    assert protein["gene"] == "EX1"
    assert protein["organism"] == "Homo sapiens"
    assert protein["match_count"] == 2
    assert protein["positions"] == [
        {"start": 5, "stop": 10},
        {"start": 20, "stop": 25},
    ]
    assert result["metadata"]["member_database"] == "prosite"
    assert result["metadata"]["next_cursor"] == "NEXT123"
    assert result["metadata"]["has_more"] is True


def test_falls_back_to_profile_member_db_on_204(monkeypatch):
    """A pattern accession with no 'prosite' hits retries under 'profile'."""
    responses = [
        _FakeResponse(204),
        _FakeResponse(
            200,
            {
                "count": 1,
                "next": None,
                "results": [
                    {
                        "metadata": {
                            "accession": "Q1",
                            "name": "n",
                            "length": 1,
                            "source_organism": {},
                        },
                        "entries": [],
                    }
                ],
            },
        ),
    ]
    urls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        urls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(prosite_tool.requests, "get", fake_get)
    result = _tool().run({"signature_ac": "PS00022"})

    assert result["status"] == "success"
    assert "/entry/prosite/" in urls[0]
    assert "/entry/profile/" in urls[1]
    assert result["metadata"]["member_database"] == "profile"


def test_empty_result_when_both_member_dbs_have_no_matches(monkeypatch):
    """PS00029 (leucine zipper) carries no InterPro protein annotations."""
    monkeypatch.setattr(
        prosite_tool.requests,
        "get",
        lambda url, params=None, timeout=None, headers=None: _FakeResponse(204),
    )
    result = _tool().run({"signature_ac": "PS00029"})
    assert result["status"] == "success"
    assert result["data"] == []
    assert result["metadata"]["total_matches"] == 0
    assert "PS00029" in result["metadata"]["note"]


def test_profile_accession_is_tried_under_profile_first(monkeypatch):
    """A PS5xxxx accession (a profile) is queried under 'profile' before 'prosite'."""
    urls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        urls.append(url)
        return _FakeResponse(200, {"count": 0, "next": None, "results": []})

    monkeypatch.setattr(prosite_tool.requests, "get", fake_get)
    _tool().run({"signature_ac": "PS50157"})
    assert "/entry/profile/PS50157/" in urls[0]


def test_missing_signature_is_an_error(monkeypatch):
    """No signature accession -> structured error before any network call."""
    monkeypatch.setattr(
        prosite_tool.requests,
        "get",
        lambda *a, **k: pytest.fail("should not call the network"),
    )
    result = _tool().run({})
    assert result["status"] == "error"
    assert "signature_ac" in result["error"]


def test_invalid_signature_prefix_is_rejected(monkeypatch):
    """A signature not starting with PS is rejected before any network call."""
    monkeypatch.setattr(
        prosite_tool.requests,
        "get",
        lambda *a, **k: pytest.fail("should not call the network"),
    )
    result = _tool().run({"signature_ac": "ZZ123"})
    assert result["status"] == "error"
    assert "PS" in result["error"]
