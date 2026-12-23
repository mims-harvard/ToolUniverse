"""The ESM tools must call Biohub: Forge, the old address, shut down on 2026-11-28."""

import sys
import types

import pytest

from tooluniverse import esm_tool

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "build, client",
    [
        (esm_tool._get_client, "ESM3ForgeInferenceClient"),
        (esm_tool._get_esmc_client, "ESMCForgeInferenceClient"),
    ],
)
def test_clients_are_pointed_at_biohub(monkeypatch, build, client):
    made = {}
    forge = types.ModuleType("esm.sdk.forge")
    setattr(forge, client, lambda **kwargs: made.update(kwargs))
    for name in ("esm", "esm.sdk"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "esm.sdk.forge", forge)
    monkeypatch.setenv("ESM_API_KEY", "test-key")

    build("some-model")

    assert made == {
        "model": "some-model",
        "url": "https://biohub.ai",
        "token": "test-key",
    }
