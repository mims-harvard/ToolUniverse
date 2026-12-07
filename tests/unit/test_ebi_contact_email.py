"""EBI Job Dispatcher submissions carry a fair-use contact email.

EBI asks clients to send a real address so it can warn a heavy user before it
throttles them. The tools used a shared placeholder with no way to override it
except per call. ``_contact_email`` lets a deployment set ``EBI_EMAIL`` once,
while still honouring an address passed with the call and falling back to the
placeholder so the tools keep working unconfigured.
"""

import pytest

from tooluniverse.ebi_alignment_tool import _DEFAULT_EMAIL, _contact_email

pytestmark = pytest.mark.unit


def test_falls_back_to_the_placeholder_when_nothing_is_set(monkeypatch):
    """With no call argument and no EBI_EMAIL, the placeholder is used."""
    monkeypatch.delenv("EBI_EMAIL", raising=False)
    assert _contact_email() == _DEFAULT_EMAIL


def test_an_explicit_address_wins(monkeypatch):
    """An address passed with the call takes precedence over everything."""
    monkeypatch.setenv("EBI_EMAIL", "env@lab.org")
    assert _contact_email("call@lab.org") == "call@lab.org"


def test_ebi_email_is_used_when_no_argument_is_given(monkeypatch):
    """EBI_EMAIL is read from the environment when the call omits an address."""
    monkeypatch.setenv("EBI_EMAIL", "env@lab.org")
    assert _contact_email() == "env@lab.org"
    # A blank argument is not an override.
    assert _contact_email("   ") == "env@lab.org"
