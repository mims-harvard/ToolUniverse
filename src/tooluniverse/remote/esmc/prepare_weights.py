"""One-time conversion of the published ESM C checkpoint into what the worker
actually runs. Runs in ESM C's own environment, at install time, once.

WHAT IT DOES AND WHY EACH PART IS HERE.

The published biohub/ESMC-6B checkpoint is six fp32 shards, 23.66 GiB. The
model runs in bf16 on this card -- upstream's own ``from_pretrained`` casts to
bf16 for every non-CPU device. So stock reads 23.66 GiB of fp32, stages all of
it in host memory, casts, and throws the fp32 away. That staging is where
``provider.toml``'s 9.6 GiB of extra VRAM budget comes from; the manifest says
so in a comment and asks for a re-measure rather than an assumption.

This step does the cast once, on disk:

    23.66 GiB fp32, 6 shards, 1048 published keys
      -> 11.83 GiB bf16, 1 file, 808 keys in the model's own spelling

Three things it deliberately does NOT change:

* THE NUMBERS. CPU and CUDA bf16 casts were compared element by element on the
  largest tensor (238,097,920 elements, 0 differing, midpoint rounding agrees),
  and the resulting model's output is bit-identical to stock -- mean
  0.018140374, sum 3111.437012, absmax 37.238937, on a cold process, three
  times. The weights themselves were verified bitwise equal to
  ``raw[k].to(torch.bfloat16)`` on sampled tensors.

* WHICH LAYOUT IS CANONICAL. The file written here is in the model's OWN
  (native) layout, not the published one, because that is what the worker
  loads. ``_normalize_checkpoint_layout`` consumes all 1048 published keys and
  emits 808: it renames every leaf and fuses q/k/v into one tensor per block
  (80 blocks, 3 -> 1) and the gate/up projections into one (80 blocks, 2 -> 1),
  which is exactly the 240 difference. So a start that reads this file skips
  240 ``torch.cat`` calls as well as the cast. None of that changes a number --
  a concatenation is a copy -- and the bytes confirm where the saving is:
  25,408,139,168 -> 12,704,010,368 is 50.00%, every byte of it dtype.

* WHO DECIDES THE KEYS. The target key set is read from the model's own
  ``state_dict()``, built on the meta device so it costs nothing, and passed
  through upstream's own ``_normalize_checkpoint_layout`` and
  ``_adapt_checkpoint_keys``. Nothing about ESM C's naming is restated here.

The one-time cost on the reference host is 70 s and a 27.9 GiB RSS peak, and
it is paid by ``tu remote setup``, not by a request.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

VARIANTS = {"300m": "esmc_300m", "600m": "esmc_600m", "6b": "esmc_6b"}


def say(msg: str) -> None:
    print(f"[esmc-prepare] {msg}", flush=True)


def _load_weights_module():
    """The shared loader/baker, by path -- this process holds ESM C's pinned
    stack and nothing of ToolUniverse, the same rule the worker follows."""
    override = os.environ.get("TOOLUNIVERSE_REMOTE_WEIGHTS") or os.environ.get(
        "TOOLUNIVERSE_FLEET_WEIGHTS"
    )
    here = Path(__file__).resolve()
    # Beside the manifest that declares this script in the installed package,
    # not in it: the provider's environment holds its own pinned stack and
    # nothing of ToolUniverse, so the module is reached by path.
    path = (
        Path(override)
        if override
        else here.parents[2] / "remote_resident" / "weights.py"
    )
    if not path.is_file():
        raise SystemExit(
            f"[esmc-prepare] the shared weights module is not at {path} "
            f"(set TOOLUNIVERSE_REMOTE_WEIGHTS to its path)"
        )
    spec = importlib.util.spec_from_file_location("_tu_weights", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def source_dir(variant: str) -> Path:
    """Upstream's own resolver, the exact route provider.toml's [weights] fetch
    takes. Offline: the snapshot is pinned and verified before this runs."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    from esm.models.hub import resolve_model_dir

    repo = {
        "300m": "EvolutionaryScale/esmc-300m-2024-12",
        "600m": "EvolutionaryScale/esmc-600m-2024-12",
        "6b": "biohub/ESMC-6B",
    }[variant]
    return Path(resolve_model_dir(repo))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--variant", default="6b", choices=sorted(VARIANTS))
    ap.add_argument("--out", required=True, help="directory for the baked checkpoint")
    ap.add_argument(
        "--dtype",
        default="bfloat16",
        help="the dtype the worker runs; bf16 is what upstream casts to",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="re-bake even when the existing one matches the sources",
    )
    args = ap.parse_args(argv)

    W = _load_weights_module()
    T0 = time.time()

    import torch
    from accelerate import init_empty_weights
    from esm.models.esmc.model import EsmcForMaskedLM
    from safetensors.torch import load_file

    dtype = getattr(torch, args.dtype)
    src = source_dir(args.variant)
    shards = sorted(src.glob("*.safetensors"))
    if not shards:
        say(f"REFUSED: no *.safetensors in {src}")
        return 2
    src_bytes = sum(p.stat().st_size for p in shards)
    say(f"source {src}  {len(shards)} shard(s)  {src_bytes / 2**30:.2f} GiB")

    out = Path(args.out).expanduser()
    existing, why = W.baked_state(out, shards)

    # The cheap check compares size and mtime, which a re-download of an
    # IDENTICAL snapshot also changes -- measured here: `resolve_model_dir`
    # re-fetched these shards, every mtime moved, not one byte differed, and the
    # bake that followed produced the same sha256 it had before. 59.5 s and a
    # 27.9 GiB memory peak for nothing. This step is about to read every source
    # byte anyway, so it can afford the digests the cheap check cannot, and it
    # rewrites the fingerprint so later starts stop seeing the false alarm.
    if existing is None and not args.force and W.read_manifest(out) is not None:
        same, detail = W.sources_match_by_digest(out, shards)
        if same:
            say(f"the cheap check said stale, digests disagree: {detail}")
            W.refresh_fingerprint(out, shards)
            existing, why = W.baked_state(out, shards)
            if existing is not None:
                why = f"{why} (sources re-downloaded, bytes unchanged)"
        elif same is False:
            say(f"sources really did change: {detail}")

    if existing is not None and not args.force:
        say(f"PRESENT {existing} -- {why}; nothing to do")
        print(json.dumps({"status": "present", "path": str(existing), "reason": why}))
        return 0
    say(f"baking because: {why}")

    # The target key set, from the model itself, on meta so it costs nothing.
    cfg = EsmcForMaskedLM.config_class.from_pretrained(str(src))
    with torch.device("meta"), init_empty_weights():
        skeleton = EsmcForMaskedLM(cfg)
    want = set(skeleton.state_dict().keys())
    say(f"model declares {len(want)} tensors")

    # mmap the shards: load_file does not copy (0.03 s for a 4.53 GiB shard).
    raw = {}
    for p in shards:
        raw.update(load_file(str(p)))
    say(f"published keys {len(raw)}")
    native = EsmcForMaskedLM._normalize_checkpoint_layout(raw)
    say(f"native keys    {len(native)}")
    adapted = EsmcForMaskedLM._adapt_checkpoint_keys(native, want)
    uncovered = sorted(want - set(adapted))
    say(f"adapted keys   {len(adapted)}   uncovered {len(uncovered)}")
    if uncovered:
        say(
            f"REFUSED: the model wants {len(uncovered)} tensors this checkpoint "
            f"does not provide, e.g. {uncovered[:5]}"
        )
        return 3

    def stream():
        """Hand tensors over one at a time and drop each fp32 original, so the
        fp32 checkpoint and the bf16 copy are never both fully resident --
        which is the stock load's whole problem."""
        for k in sorted(adapted):
            yield k, adapted.pop(k)

    out.mkdir(parents=True, exist_ok=True)
    (out / "config.json").write_text((src / "config.json").read_text())
    manifest = W.bake(
        out,
        stream(),
        shards,
        dtype=dtype,
        extra={
            "provider": "esmc",
            "variant": args.variant,
            "model_class": "esm.models.esmc.model.EsmcForMaskedLM",
            # The repo id and revision, not this machine's absolute path: the
            # path cannot be checked anywhere else and writes the account name
            # into a file that may be copied or shared.
            **W.source_reference(src),
            "source_bytes": src_bytes,
            "published_keys": len(raw),
            "native_keys": len(native),
            "uncovered_keys": [],
            # The shards' own digests, so a human can diff this against
            # provider.toml's [[weights.files]] without re-reading 23 GiB.
            "sha256_sources": {p.name: W.digest(p) for p in shards},
        },
    )
    say(
        f"wrote {out / manifest['weight_file']}  "
        f"{manifest['bytes'] / 2**30:.2f} GiB  {manifest['tensors']} tensors  "
        f"{manifest['dtype']}  in {manifest['seconds']:.1f}s"
    )
    say(
        f"source {src_bytes / 2**30:.2f} GiB -> baked {manifest['bytes'] / 2**30:.2f} GiB "
        f"({manifest['bytes'] / src_bytes * 100:.0f}%)   total {time.time() - T0:.1f}s"
    )
    print(
        json.dumps(
            {
                "status": "baked",
                "path": str(out / manifest["weight_file"]),
                "bytes": manifest["bytes"],
                "tensors": manifest["tensors"],
                "seconds": manifest["seconds"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
