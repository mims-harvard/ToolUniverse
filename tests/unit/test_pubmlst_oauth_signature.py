"""The PubMLST OAuth 1.0a signer is hand-rolled (stdlib only, no oauthlib), so
it is pinned against a published worked example and its surrounding behaviour.

PubMLST gates sequence queries behind OAuth 1.0a (RFC 5849, HMAC-SHA1). The
signature cannot be exercised against the live service without a registered
account, so correctness is proved against the canonical OAuth 1.0a example
(Twitter's "Creating a signature" guide): its signature base string is
published, so independently HMAC-SHA1-hashing that string with the published
signing key is the ground truth ``_oauth_signature`` must reproduce from the
same request inputs. A wrong percent-encoding, sort order or base-string
assembly inside the signer would give a different result.
"""

import base64
import hashlib
import hmac

import pytest

from tooluniverse.pubmlst_tool import (
    PubMLSTTool,
    _authorization_header,
    _oauth_signature,
    _pct,
)

pytestmark = pytest.mark.unit

# Published request parameters and secrets from the canonical example.
_EXAMPLE_URL = "https://api.twitter.com/1.1/statuses/update.json"
_EXAMPLE_PARAMS = {
    "status": "Hello Ladies + Gentlemen, a signed OAuth request!",
    "include_entities": "true",
    "oauth_consumer_key": "xvz1evFS4wEEPTGEFPHBog",
    "oauth_nonce": "kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg",
    "oauth_signature_method": "HMAC-SHA1",
    "oauth_timestamp": "1318622958",
    "oauth_token": "370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
    "oauth_version": "1.0",
}
_EXAMPLE_CONSUMER_SECRET = "kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Y7uY"
_EXAMPLE_TOKEN_SECRET = "LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE"
# The published signature base string for the request above (ground truth).
_CANONICAL_BASE = (
    "POST&https%3A%2F%2Fapi.twitter.com%2F1.1%2Fstatuses%2Fupdate.json"
    "&include_entities%3Dtrue%26oauth_consumer_key%3Dxvz1evFS4wEEPTGEFPHBog"
    "%26oauth_nonce%3DkYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg"
    "%26oauth_signature_method%3DHMAC-SHA1%26oauth_timestamp%3D1318622958"
    "%26oauth_token%3D370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb"
    "%26oauth_version%3D1.0%26status%3DHello%2520Ladies%2520%252B%2520"
    "Gentlemen%252C%2520a%2520signed%2520OAuth%2520request%2521"
)


def test_signature_matches_an_independent_hmac_of_the_canonical_base_string():
    """The signer reproduces HMAC-SHA1 over the published base string."""
    key = f"{_EXAMPLE_CONSUMER_SECRET}&{_EXAMPLE_TOKEN_SECRET}"
    expected = base64.b64encode(
        hmac.new(key.encode(), _CANONICAL_BASE.encode(), hashlib.sha1).digest()
    ).decode()
    got = _oauth_signature(
        "POST",
        _EXAMPLE_URL,
        _EXAMPLE_PARAMS,
        _EXAMPLE_CONSUMER_SECRET,
        _EXAMPLE_TOKEN_SECRET,
    )
    assert got == expected


def test_percent_encoding_is_rfc3986():
    """Reserved characters are encoded; the unreserved set (incl. ~) is not."""
    assert _pct("Ladies + Gentlemen") == "Ladies%20%2B%20Gentlemen"
    assert _pct("~-._azAZ09") == "~-._azAZ09"
    assert _pct("a/b!c") == "a%2Fb%21c"


def test_authorization_header_is_well_formed_and_signed():
    """The header carries every quoted oauth parameter and leaks no secret."""
    header = _authorization_header(
        "GET",
        "https://rest.pubmlst.org/db/pubmlst_neisseria_seqdef/oauth/get_session_token",
        "ck",
        "cs",
        "tok",
        "toksecret",
    )
    assert header.startswith("OAuth ")
    assert 'oauth_consumer_key="ck"' in header
    assert 'oauth_token="tok"' in header
    assert 'oauth_signature_method="HMAC-SHA1"' in header
    assert "oauth_signature=" in header
    # The signing secrets must never appear in the header.
    assert "toksecret" not in header


def test_type_sequence_without_credentials_names_them(monkeypatch):
    """With no PubMLST credentials, the tool errors and names each one."""
    for name in (
        "PUBMLST_CONSUMER_KEY",
        "PUBMLST_CONSUMER_SECRET",
        "PUBMLST_ACCESS_TOKEN",
        "PUBMLST_ACCESS_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    tool = PubMLSTTool(
        {"name": "PubMLST_type_sequence", "fields": {"operation": "type_sequence"}}
    )
    result = tool.run({"database": "pubmlst_neisseria_seqdef", "sequence": "ACGTACGT"})
    assert result["status"] == "error"
    assert "PUBMLST_CONSUMER_KEY" in result["error"]
    assert "PUBMLST_ACCESS_SECRET" in result["error"]
