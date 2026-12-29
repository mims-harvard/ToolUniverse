"""IBM RXN's two predictions survived the shutdown of the service they called.

The hosted RXN for Chemistry service ended on 2026-10-28: neither
`rxn.res.ibm.com` nor `rxn.app.accelerate.science` resolves, the registration
page for `RXN4CHEMISTRY_API_KEY` went with it, and the two tools that spoke to
it could not be made to work by any caller. Deleting them would have removed
the only reaction prediction and retrosynthesis in the catalogue, so the
capability moved instead: IBM's own self-hosted release, rxn-sandbox, serves
the same two predictions from the same Pistachio 2025Q2 checkpoints through the
`rxn-sandbox` remote provider.

What this file holds to is the *move*, not either half of it: a retired name
with no replacement pointer, or a replacement that is not registered, is the
failure worth catching. The provider's own refusals are checked too, because an
operator meets those long before they meet a prediction, and the two that
matter -- no checkout configured, and a Git LFS pointer file where a 155 MB
checkpoint belongs -- are exactly the two that torch reports as something else
entirely.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "src" / "tooluniverse"
RETIRED = ("RXNChemistry_predict_reaction", "RXNChemistry_predict_retrosynthesis")
REPLACEMENTS = ("run_rxn_forward_prediction", "run_rxn_retrosynthesis")


def _every_shipped_tool_name() -> set[str]:
    names: set[str] = set()
    for path in (PACKAGE / "data").rglob("*.json"):
        if "broken_apis" in path.parts:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(payload, list):
            names.update(
                entry["name"]
                for entry in payload
                if isinstance(entry, dict) and isinstance(entry.get("name"), str)
            )
    return names


def test_the_retired_hosted_tools_are_gone_with_their_key():
    shipped = _every_shipped_tool_name()
    assert not [name for name in RETIRED if name in shipped]
    assert not (PACKAGE / "rxn_chemistry_tool.py").exists()
    catalog = json.loads(
        (PACKAGE / "data" / "api_keys_catalog.json").read_text(encoding="utf-8")
    )
    assert "RXN4CHEMISTRY_API_KEY" not in {entry["name"] for entry in catalog}


def test_the_retirement_record_points_at_what_replaced_it():
    """A dead API is documented; a dead *capability* would be the real loss."""
    record = json.loads(
        (PACKAGE / "data" / "broken_apis" / "rxn4chemistry.json").read_text(
            encoding="utf-8"
        )
    )
    assert sorted(record["affected_tools"]) == sorted(RETIRED)
    assert record["retry_after"] == "never"
    for replacement in REPLACEMENTS:
        assert replacement in record["workaround"]


def test_the_two_predictions_are_served_by_a_registered_provider():
    from tooluniverse.remote_runtime import REMOTE_BY_SLUG

    deployment = REMOTE_BY_SLUG["rxn-sandbox"]
    assert sorted(deployment.operations) == sorted(REPLACEMENTS)
    assert deployment.required_env == ("RXN_SANDBOX_DIR",)
    module = REPO / "src" / Path(*deployment.module.split(".")).with_suffix(".py")
    assert module.is_file()

    published = {
        entry["name"]: entry
        for entry in json.loads(
            (PACKAGE / "data" / "remote_tools" / "rxn_sandbox_tools.json").read_text(
                encoding="utf-8"
            )
        )
    }
    assert sorted(published) == sorted(REPLACEMENTS)
    for entry in published.values():
        # The weights are the answer's provenance: a result that cannot be tied
        # to the checkpoint it came from is the thing an operator cannot audit
        # after upstream publishes new ones.
        success = entry["return_schema"]["oneOf"][0]["properties"]
        assert "checkpoint_sha256" in success


@pytest.fixture()
def provider(monkeypatch):
    # Imported, not `importorskip`-ed: this module is the one provider whose
    # entry point depends on nothing but ToolUniverse itself -- the model stack
    # is reached lazily, from the operator's checkout -- so an ImportError here
    # is a defect to report, never a reason to skip.
    from tooluniverse.remote.rxn_sandbox import rxn_sandbox_tool as module

    monkeypatch.delenv("RXN_SANDBOX_DIR", raising=False)
    for name in (
        "RXN_SANDBOX_FORWARD_CKPT",
        "RXN_SANDBOX_RETRO_CKPT",
        "RXN_SANDBOX_VOCAB",
    ):
        monkeypatch.delenv(name, raising=False)
    return module


def test_without_a_checkout_both_operations_say_so_instead_of_failing(provider):
    for tool, arguments in (
        (provider.RxnSandboxForwardTool(), {"reactants": "CCO.CC(=O)O"}),
        (provider.RxnSandboxRetrosynthesisTool(), {"product": "CC(=O)Oc1ccccc1C(=O)O"}),
    ):
        answer = tool.run(arguments)
        assert "RXN_SANDBOX_DIR" in answer["error"]
        assert "predictions" not in answer and "routes" not in answer


def test_an_argument_is_refused_before_any_model_is_touched(provider):
    """Every one of these must be refused with no checkout configured at all.

    A bound checked after the checkout is resolved reports "set RXN_SANDBOX_DIR"
    for an out-of-range `topn`, which sends an operator to the wrong problem.
    """
    forward = provider.RxnSandboxForwardTool()
    retro = provider.RxnSandboxRetrosynthesisTool()
    assert "reactants" in forward.run({})["error"]
    assert "topn" in forward.run({"reactants": "CCO", "topn": 99})["error"]
    assert "topn" in forward.run({"reactants": "CCO", "topn": 0})["error"]
    assert "num_beams" in forward.run({"reactants": "CCO", "num_beams": 11})["error"]
    assert "whitespace" in forward.run({"reactants": "C C O"})["error"]
    assert "product" in retro.run({"product": "   "})["error"]
    assert "topn" in retro.run({"product": "CCO", "topn": 16})["error"]
    # A boolean is an int in Python, and `topn: True` would otherwise mean 1.
    assert "topn" in forward.run({"reactants": "CCO", "topn": True})["error"]


def test_a_checkout_cloned_without_git_lfs_is_named_as_such(provider, tmp_path):
    """The pointer file is 130 bytes of text where 155 MB of weights belong.

    torch's own failure on one names neither LFS nor the file, and this is the
    first thing a new operator hits: `git clone` without `git lfs install`
    succeeds and leaves every .ckpt a pointer.
    """
    checkout = tmp_path / "rxn-sandbox"
    (checkout / "worker").mkdir(parents=True)
    (checkout / "worker" / "tasks.py").write_text("", encoding="utf-8")
    (checkout / "models" / "forward").mkdir(parents=True)
    pointer = checkout / "models" / "forward" / "Pistachio2025Q2-Forward.ckpt"
    pointer.write_text(
        "version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 155080231\n",
        encoding="utf-8",
    )

    with pytest.raises(provider.ProviderUnavailable) as refusal:
        provider._artifact(checkout, provider._FORWARD_CKPT)
    assert "Git LFS pointer" in str(refusal.value)
    assert "git lfs pull" in str(refusal.value)

    missing = checkout / "models" / "retrosynthesis"
    missing.mkdir(parents=True)
    with pytest.raises(provider.ProviderUnavailable) as absent:
        provider._artifact(checkout, provider._RETRO_CKPT)
    assert "RXN_SANDBOX_RETRO_CKPT" in str(absent.value)


def test_a_directory_that_is_not_the_checkout_is_refused_by_name(
    provider, tmp_path, monkeypatch
):
    monkeypatch.setenv("RXN_SANDBOX_DIR", str(tmp_path))
    with pytest.raises(provider.ProviderUnavailable) as refusal:
        provider._checkout()
    assert "worker/tasks.py" in str(refusal.value)

    monkeypatch.setenv("RXN_SANDBOX_DIR", str(tmp_path / "nowhere"))
    with pytest.raises(provider.ProviderUnavailable):
        provider._checkout()
