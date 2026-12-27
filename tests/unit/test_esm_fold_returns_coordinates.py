"""Guard: ESM_fold_protein returns the predicted structure, not just its shape.

ESM_fold_protein's description promises "backbone atom coordinates ... (L, 37, 3)
backbone atom positions in Angstroms" and names "structure-guided design" as a
use case. The wrapper computed those coordinates and then returned only
``coordinates_shape`` -- the dimension triple ``[L, 37, 3]``, which is derivable
from the sequence length alone -- discarding the structure the model produced.
A tool whose own description promises the coordinates cannot answer with their
shape.

This is a measured field-axis guard: it mocks the Forge client (the real ESM
SDK and ESM_API_KEY are not available in CI) so the assertion is on the wrapper
layer, which is where the information was lost. On the pre-fix wrapper the
output has no ``coordinates`` key; after the fix it carries the same (L, 37, 3)
array the model returned.
"""

import sys
import types

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture
def fake_esm_sdk(monkeypatch):
    """Make the lazy ``from esm.sdk.api import ...`` succeed without the package."""
    esm = types.ModuleType("esm")
    sdk = types.ModuleType("esm.sdk")
    api = types.ModuleType("esm.sdk.api")

    class ESMProtein:
        def __init__(self, sequence=None, **_):
            self.sequence = sequence

    class GenerationConfig:
        def __init__(self, **_):
            pass

    api.ESMProtein = ESMProtein
    api.GenerationConfig = GenerationConfig
    monkeypatch.setitem(sys.modules, "esm", esm)
    monkeypatch.setitem(sys.modules, "esm.sdk", sdk)
    monkeypatch.setitem(sys.modules, "esm.sdk.api", api)
    return api


def _run_fold(monkeypatch, length):
    """Run fold_protein with a mocked Forge client returning an (L, 37, 3) fold."""
    import tooluniverse.esm_tool as esm_tool

    # A deterministic non-trivial structure so a shape-only answer cannot
    # masquerade as the coordinates.
    coords = [[[float(r), float(a), 0.5] for a in range(37)] for r in range(length)]

    class FakeProtein:
        coordinates = coords
        ptm = 0.82
        plddt = [90.0] * length

    class FakeClient:
        def generate(self, protein, config):
            return FakeProtein()

    monkeypatch.setattr(esm_tool, "_get_client", lambda model: FakeClient())

    tool = esm_tool.ESMTool(
        {"name": "ESM_fold_protein", "fields": {"operation": "fold_protein"}}
    )
    return tool.run({"sequence": "M" * length, "num_steps": 1}), coords


def test_fold_protein_returns_the_coordinates_not_only_their_shape(
    monkeypatch, fake_esm_sdk
):
    """fold_protein surfaces the model's (L, 37, 3) structure, not only its shape."""
    length = 6
    result, coords = _run_fold(monkeypatch, length)

    assert result.get("status") == "success", result

    # The defect: coordinates were computed and dropped, leaving only the shape.
    assert "coordinates" in result, (
        "ESM_fold_protein dropped the predicted structure; the description "
        "promises backbone atom coordinates, not just their shape."
    )
    assert result["coordinates"] == coords, (
        "coordinates must be the (L, 37, 3) array the model returned"
    )

    # The shape summary stays alongside the real thing.
    assert result.get("coordinates_shape") == [length, 37, 3]
    # And the confidence arrays that were always present are untouched.
    assert result.get("pTM_score") == 0.82
    assert result.get("plddt_per_residue") == [90.0] * length


def test_fold_protein_coordinates_declared_in_return_schema():
    """The contract the agent reads must declare the field the tool now returns."""
    import json
    from pathlib import Path

    import tooluniverse

    cfg_path = (
        Path(tooluniverse.__file__).parent / "data" / "esm_tools.json"
    )
    tools = {t["name"]: t for t in json.loads(cfg_path.read_text())}
    schema = tools["ESM_fold_protein"]["return_schema"]
    success_branch = next(
        b
        for b in schema["oneOf"]
        if b.get("properties", {}).get("status", {}).get("enum") == ["success"]
    )
    assert "coordinates" in success_branch["properties"], (
        "return_schema must declare 'coordinates' now that fold_protein returns it"
    )
