"""IBM RXN reaction prediction, served from a local rxn-sandbox checkout — MCP server.

IBM's hosted *RXN for Chemistry* service ended on 2026-10-28, which left
``RXNChemistry_predict_reaction`` and ``RXNChemistry_predict_retrosynthesis``
calling an address that no longer resolves.  IBM published the same capability
as a self-hosted release, `rxn4chemistry/rxn-sandbox
<https://github.com/rxn4chemistry/rxn-sandbox>`_, under OpenMDW-1.1, weights
included.  This provider serves the two operations those tools used to serve
from that release: forward product prediction and single-step retrosynthesis.

What this module owns and what upstream owns
--------------------------------------------
Upstream owns the chemistry.  Every prediction here is produced by upstream's
own ``forward_reaction`` and ``retro_single_step``, imported from the operator's
checkout; this module owns only the parts a long-lived server needs and a
Celery worker does not: resolving the checkout, loading each checkpoint once
instead of once per request, bounding the beam parameters, and reporting the
digest of the weights that answered.

The checkout is operator-supplied code, so it is treated as such: the path
comes from ``RXN_SANDBOX_DIR`` and never from a caller, nothing is downloaded
here, and the digest of each artifact that loads is reported with the answer so
an operator can tell which weights produced it.  Upstream's retrosynthesis
filter scores candidates with SCScore, which deserializes a NumPy pickle that
ships inside the checkout; a provider that imports upstream's code is already
running upstream's code, so this adds no trust that pinning the checkout does
not already cover.  Pin it, as the setup skill does.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict

from tooluniverse.mcp_tool_registry import register_mcp_tool, start_mcp_server

# Upstream's own worker caps this at 1 thread when the variable is unset, which
# is right for a Celery worker per core and wrong for one server on a quiet
# host; it is left to the operator either way, and only defaulted here so the
# import of upstream's `tasks` does not decide it for them.
os.environ.setdefault("RXN_TORCH_NUM_THREADS", os.environ.get("OMP_NUM_THREADS", "1"))

_FORWARD_CKPT = (
    "RXN_SANDBOX_FORWARD_CKPT",
    "models/forward/Pistachio2025Q2-Forward.ckpt",
)
_RETRO_CKPT = (
    "RXN_SANDBOX_RETRO_CKPT",
    "models/retrosynthesis/Pistachio2025Q2-Retro.ckpt",
)
_VOCAB = ("RXN_SANDBOX_VOCAB", "vocab/Pistachio2025Q2.txt")

# A dot-separated reactant string, a product SMILES: both are small.  The cap is
# the one upstream tokenizes to (`data_max_length` 278) with room to spare, so a
# longer string is refused here rather than silently truncated there.
_MAX_SMILES = 512
_MAX_TOPN_FORWARD = 5
_MAX_BEAMS_FORWARD = 10
_MAX_TOPN_RETRO = 15
_MAX_BEAMS_RETRO = 20

_LOCK = threading.Lock()
_UPSTREAM: Dict[str, Any] = {}
_MODELS: Dict[str, Any] = {}
_DIGESTS: Dict[str, str] = {}


class ProviderUnavailable(RuntimeError):
    """The checkout this provider serves from is absent or incomplete."""


def _checkout() -> Path:
    configured = os.environ.get("RXN_SANDBOX_DIR", "").strip()
    if not configured:
        raise ProviderUnavailable(
            "the provider must set RXN_SANDBOX_DIR to a checkout of "
            "https://github.com/rxn4chemistry/rxn-sandbox"
        )
    try:
        root = Path(configured).expanduser().resolve(strict=True)
    except OSError:
        raise ProviderUnavailable(
            "RXN_SANDBOX_DIR does not name a readable directory"
        ) from None
    if not (root / "worker" / "tasks.py").is_file():
        raise ProviderUnavailable(
            "RXN_SANDBOX_DIR does not look like an rxn-sandbox checkout: "
            "worker/tasks.py is not there"
        )
    return root


def _artifact(root: Path, spec: tuple) -> Path:
    env_name, relative = spec
    override = os.environ.get(env_name, "").strip()
    try:
        path = (
            Path(override).expanduser().resolve(strict=True)
            if override
            else (root / relative).resolve(strict=True)
        )
    except OSError:
        raise ProviderUnavailable(
            f"{relative} is not in the checkout (set {env_name} to point elsewhere). "
            "The .ckpt files are Git LFS objects: a checkout cloned without LFS holds "
            "pointer files, not weights."
        ) from None
    if not path.is_file():
        raise ProviderUnavailable(f"{path} is not a file")
    # An LFS pointer is a few hundred bytes of text where 155 MB of weights
    # belong, and torch's failure on one names neither LFS nor the file.
    if path.suffix == ".ckpt" and path.stat().st_size < 1_000_000:
        raise ProviderUnavailable(
            f"{path} is {path.stat().st_size} bytes, which is a Git LFS pointer rather "
            "than a checkpoint: run `git lfs install && git lfs pull` in the checkout"
        )
    return path


def _digest(path: Path) -> str:
    key = str(path)
    cached = _DIGESTS.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    _DIGESTS[key] = digest.hexdigest()
    return _DIGESTS[key]


def _upstream() -> Dict[str, Any]:
    """Upstream's prediction entry points, imported from the operator's checkout."""
    if _UPSTREAM:
        return _UPSTREAM
    root = _checkout()
    worker = str(root / "worker")
    if worker not in sys.path:
        sys.path.insert(0, worker)
    try:
        from model_loading import load_forward_model, load_retro_model  # type: ignore
        from prediction import forward_reaction  # type: ignore
        from tasks import retro_single_step  # type: ignore
    except ImportError as exc:
        raise ProviderUnavailable(
            f"the rxn-sandbox checkout at {root} does not import: {exc}. Install this "
            "provider's requirements.txt into the interpreter that runs this server."
        ) from None
    _UPSTREAM.update(
        root=root,
        load_forward_model=load_forward_model,
        load_retro_model=load_retro_model,
        forward_reaction=forward_reaction,
        retro_single_step=retro_single_step,
    )
    return _UPSTREAM


def _model(kind: str, num_beams: int, topn: int):
    """One checkpoint, loaded once, with this request's beam settings applied.

    ``num_beams`` and ``topn`` reach generation through ``lit.hparams``, so they
    are set per request rather than baked into a separate load each time: a
    reload costs about a second and 650 MB of churn for two numbers.
    """
    upstream = _upstream()
    root = upstream["root"]
    loaded = _MODELS.get(kind)
    if loaded is None:
        spec = _FORWARD_CKPT if kind == "forward" else _RETRO_CKPT
        ckpt = _artifact(root, spec)
        vocab = _artifact(root, _VOCAB)
        loader = upstream[
            "load_forward_model" if kind == "forward" else "load_retro_model"
        ]
        loaded = {
            "lit": loader(
                ckpt_path=str(ckpt),
                vocab_path=str(vocab),
                num_beams=num_beams,
                topn=topn,
                device=os.environ.get("RXN_SANDBOX_DEVICE") or None,
            ),
            "checkpoint": ckpt.name,
            "checkpoint_sha256": _digest(ckpt),
            "vocabulary": vocab.name,
        }
        _MODELS[kind] = loaded
    lit = loaded["lit"]
    lit.hparams.num_beams = num_beams
    lit.hparams.topn = topn
    return loaded


def _whole_number(
    arguments: Dict[str, Any], name: str, default: int, highest: int
) -> int:
    value = arguments.get(name)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a whole number from 1 to {highest}.")
    if not 1 <= value <= highest:
        raise ValueError(f"{name} must be a whole number from 1 to {highest}.")
    return value


def _smiles(arguments: Dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing required parameter: {name}")
    value = value.strip()
    if len(value) > _MAX_SMILES:
        raise ValueError(f"{name} is longer than {_MAX_SMILES} characters.")
    if any(character.isspace() for character in value):
        raise ValueError(f"{name} must be a single SMILES string without whitespace.")
    return value


_MCP = {
    "server_name": "IBM RXN (rxn-sandbox) MCP Server",
    "host": "127.0.0.1",
    "port": 8065,
    "transport": "http",
}


@register_mcp_tool(
    tool_type_name="run_rxn_forward_prediction",
    config={
        "description": (
            "Predict the product of an organic reaction from its reactant and reagent "
            "SMILES with IBM's RXN transformer, run on this machine from the "
            "rxn-sandbox release."
        ),
        "parameter_schema": {
            "type": "object",
            "properties": {
                "reactants": {
                    "type": "string",
                    "maxLength": _MAX_SMILES,
                    "description": "Reactant and reagent SMILES joined by '.', e.g. 'CC(=O)OC(C)=O.OC(=O)c1ccccc1O'.",
                },
                "topn": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_TOPN_FORWARD,
                    "default": 1,
                    "description": "How many candidate products to return, most confident first.",
                },
                "num_beams": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_BEAMS_FORWARD,
                    "default": 3,
                    "description": "Beam width; raised to topn when smaller.",
                },
            },
            "required": ["reactants"],
        },
    },
    mcp_config=_MCP,
)
class RxnSandboxForwardTool:
    """Forward reaction prediction from the local checkpoint."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(arguments, dict):
            return {"error": "Arguments must be an object."}
        try:
            reactants = _smiles(arguments, "reactants")
            topn = _whole_number(arguments, "topn", 1, _MAX_TOPN_FORWARD)
            num_beams = max(
                _whole_number(arguments, "num_beams", 3, _MAX_BEAMS_FORWARD), topn
            )
        except ValueError as exc:
            return {"error": str(exc)}
        try:
            with _LOCK:
                upstream = _upstream()
                loaded = _model("forward", num_beams, topn)
                started = time.monotonic()
                predictions = upstream["forward_reaction"](
                    smiles_list=[reactants], lit=loaded["lit"]
                )
                elapsed = time.monotonic() - started
        except ProviderUnavailable as exc:
            return {"error": str(exc)}
        except Exception:
            return {"error": "The forward prediction failed on the provider."}
        return {
            "reactants": reactants,
            "predictions": [
                {
                    "product": str(item.get("product")),
                    "confidence": float(item.get("confidence")),
                    "reaction_smiles": str(item.get("smiles")),
                }
                for item in predictions
                if item.get("product")
            ],
            "checkpoint": loaded["checkpoint"],
            "checkpoint_sha256": loaded["checkpoint_sha256"],
            "elapsed_seconds": round(elapsed, 2),
        }


@register_mcp_tool(
    tool_type_name="run_rxn_retrosynthesis",
    config={
        "description": (
            "Propose one retrosynthetic step for a target molecule with IBM's RXN "
            "transformer, run on this machine from the rxn-sandbox release. Each "
            "candidate set of precursors is kept only if the forward model predicts "
            "the target back from it."
        ),
        "parameter_schema": {
            "type": "object",
            "properties": {
                "product": {
                    "type": "string",
                    "maxLength": _MAX_SMILES,
                    "description": "Target product SMILES, e.g. 'CC(=O)Oc1ccccc1C(=O)O' (aspirin).",
                },
                "topn": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_TOPN_RETRO,
                    "default": 5,
                    "description": "How many candidate precursor sets to generate before filtering.",
                },
                "num_beams": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_BEAMS_RETRO,
                    "default": 15,
                    "description": "Beam width; raised to topn when smaller.",
                },
            },
            "required": ["product"],
        },
    },
    mcp_config=_MCP,
)
class RxnSandboxRetrosynthesisTool:
    """Single-step retrosynthesis from the local checkpoints."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(arguments, dict):
            return {"error": "Arguments must be an object."}
        try:
            product = _smiles(arguments, "product")
            topn = _whole_number(arguments, "topn", 5, _MAX_TOPN_RETRO)
            num_beams = max(
                _whole_number(arguments, "num_beams", 15, _MAX_BEAMS_RETRO), topn
            )
        except ValueError as exc:
            return {"error": str(exc)}
        try:
            with _LOCK:
                upstream = _upstream()
                retro = _model("retro", num_beams, topn)
                # Upstream's filter asks the forward model for its top two
                # products, so the forward model is used at (2, 2) here whatever
                # the forward operation last left it at.
                forward = _model("forward", 2, 2)
                started = time.monotonic()
                accepted = upstream["retro_single_step"](
                    product=product,
                    retro_lit=retro["lit"],
                    forward_lit=forward["lit"],
                )
                elapsed = time.monotonic() - started
        except ProviderUnavailable as exc:
            return {"error": str(exc)}
        except Exception:
            return {"error": "The retrosynthesis prediction failed on the provider."}
        return {
            "product": product,
            "routes": [
                {
                    "precursors": str(item.get("reactants")),
                    "confidence": float(item.get("confidence")),
                    "reaction_smiles": str(item.get("smiles")),
                }
                for item in accepted
                if item.get("reactants")
            ],
            "candidates_generated": topn,
            "candidates_accepted": len(accepted),
            "checkpoint": retro["checkpoint"],
            "checkpoint_sha256": retro["checkpoint_sha256"],
            "forward_checkpoint_sha256": forward["checkpoint_sha256"],
            "elapsed_seconds": round(elapsed, 2),
        }


if __name__ == "__main__":
    start_mcp_server()
