"""The checkpoint loader and the install-time bake it reads.

These run on the CPU and need no card and no model: what is testable without a
GPU is the part that decides CORRECTNESS -- whether the right bytes end up in
the right tensor, whether a stale bake is refused, and whether the loader
declines a file it cannot read as views instead of returning something wrong.
The parts that need a card (O_DIRECT into pinned memory, the device slab) are
measured in the provider's own smoke, not here.
"""

import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "tooluniverse"


def _load_weights_module():
    """By path, the way a provider's worker loads it -- so the test exercises
    the same entry point and not an import the worker cannot perform."""
    path = SRC / "remote_resident" / "weights.py"
    spec = importlib.util.spec_from_file_location("_tu_weights_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


try:
    import torch  # noqa: F401
    from safetensors.torch import save_file  # noqa: F401

    HAVE_TORCH = True
except Exception:  # noqa: BLE001 - the dev extra may not carry torch
    HAVE_TORCH = False

# Unconditional, and that is the point. weights.py imports torch lazily, inside
# the functions that need it, so the module and its constants load anywhere --
# which is what lets a worker read it out of an environment ToolUniverse is not
# installed in. CI is where it matters: ManifestWiringTests checks the manifest
# against the loader's own DEFAULT_BAKE_ROOT and has to run with no torch at
# all. Gating this on HAVE_TORCH made those three tests raise AttributeError on
# a None instead of running.
W = _load_weights_module()


class TheLoaderNeedsNoTorchToBeREADTests(unittest.TestCase):
    """The module's own claim, made checkable. If a module-level `import torch`
    ever lands in weights.py, three manifest tests stop running in CI and start
    failing on a None -- which is exactly what happened once."""

    def test_the_module_loads_in_an_environment_with_no_torch(self):
        path = SRC / "remote_resident" / "weights.py"
        program = (
            "import importlib.abc, importlib.util, sys\n"
            "class Block(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, name, *a):\n"
            "        if name == 'torch' or name.startswith('torch.'):\n"
            "            raise ImportError('torch is blocked for this test')\n"
            "        return None\n"
            "sys.meta_path.insert(0, Block())\n"
            "sys.modules.pop('torch', None)\n"
            f"spec = importlib.util.spec_from_file_location('w', r'{path}')\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "assert 'torch' not in sys.modules, 'weights.py imported torch at module level'\n"
            "print(mod.DEFAULT_BAKE_ROOT)\n"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-c", program],
            capture_output=True,
            text=True,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), W.DEFAULT_BAKE_ROOT)


@unittest.skipUnless(HAVE_TORCH, "torch and safetensors are needed")
class PlanTests(unittest.TestCase):
    def _write(self, tmp, tensors):
        from safetensors.torch import save_file

        p = Path(tmp) / "model.safetensors"
        save_file(tensors, os.fspath(p))
        return p

    def test_plan_reads_only_the_header(self):
        import tempfile

        import torch

        with tempfile.TemporaryDirectory() as tmp:
            p = self._write(
                tmp,
                {
                    "a": torch.ones(4, 8, dtype=torch.bfloat16),
                    "b": torch.zeros(3, dtype=torch.float32),
                },
            )
            plan = W.plan(p)
            self.assertEqual(len(plan), 2)
            names = {e[0] for e in plan.entries}
            self.assertEqual(names, {"a", "b"})
            # 4*8 bf16 + 3 fp32
            self.assertEqual(plan.nbytes, 4 * 8 * 2 + 3 * 4)
            self.assertEqual(plan.data_start + plan.nbytes, p.stat().st_size)

    def test_plan_refuses_a_file_that_is_not_safetensors(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nope.safetensors"
            p.write_bytes(b"not a header at all, not even eight good bytes")
            with self.assertRaises(ValueError):
                W.plan(p)

    def test_an_all_one_dtype_file_is_viewable_out_of_one_slab(self):
        import tempfile

        import torch

        with tempfile.TemporaryDirectory() as tmp:
            p = self._write(
                tmp,
                {f"t{i}": torch.ones(i + 1, dtype=torch.bfloat16) for i in range(8)},
            )
            self.assertEqual(W._aligned_for_views(W.plan(p)), "")

    def test_a_misaligned_wide_tensor_is_reported_not_silently_loaded(self):
        """The slab route needs every offset to be a multiple of its item size.

        safetensors packs tensors back to back, so a 2-byte tensor followed by
        a 4-byte one lands the latter on an odd multiple of 2. The loader must
        say so and fall back rather than hand back a wrongly-strided view.
        """
        import tempfile

        import torch

        with tempfile.TemporaryDirectory() as tmp:
            # one bf16 element = 2 bytes, so the fp32 that follows starts at 2
            p = self._write(
                tmp,
                {
                    "a_first": torch.ones(1, dtype=torch.bfloat16),
                    "b_second": torch.ones(2, dtype=torch.float32),
                },
            )
            plan = W.plan(p)
            offsets = {e[0]: e[3] for e in plan.entries}
            if offsets["b_second"] % 4 == 0:
                self.skipTest("this safetensors build padded the tensor")
            why = W._aligned_for_views(plan)
            self.assertIn("b_second", why)
            # and the public entry point must take the fallback, on CPU too
            sd, report = W.load(p, device="cpu")
            self.assertEqual(report["route"], "safetensors_load_file")
            self.assertTrue(torch.equal(sd["b_second"], torch.ones(2)))


@unittest.skipUnless(HAVE_TORCH, "torch and safetensors are needed")
class BakeTests(unittest.TestCase):
    def test_bake_casts_writes_and_records_what_it_read(self):
        import tempfile

        import torch
        from safetensors.torch import load_file, save_file

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            shard = src / "model.safetensors"
            original = {
                "w": torch.arange(12, dtype=torch.float32).reshape(3, 4),
                "ids": torch.arange(5, dtype=torch.int64),
            }
            save_file(original, os.fspath(shard))

            out = Path(tmp) / "baked"
            man = W.bake(
                out,
                iter(list(load_file(os.fspath(shard)).items())),
                [shard],
                dtype=torch.bfloat16,
                extra={"source_dir": os.fspath(src), "provider": "test"},
            )
            self.assertEqual(man["dtype"], "torch.bfloat16")
            self.assertEqual(man["tensors"], 2)
            self.assertEqual(man["sources"][0]["size"], shard.stat().st_size)

            got = load_file(os.fspath(out / "model.safetensors"))
            # the float was cast, the integer index was NOT
            self.assertEqual(got["w"].dtype, torch.bfloat16)
            self.assertEqual(got["ids"].dtype, torch.int64)
            self.assertTrue(torch.equal(got["w"], original["w"].to(torch.bfloat16)))
            self.assertTrue(torch.equal(got["ids"], original["ids"]))

    def test_a_stale_bake_is_refused_and_says_why(self):
        import tempfile
        import time

        import torch
        from safetensors.torch import load_file, save_file

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            shard = src / "model.safetensors"
            save_file({"w": torch.ones(4)}, os.fspath(shard))
            out = Path(tmp) / "baked"
            W.bake(
                out,
                iter(list(load_file(os.fspath(shard)).items())),
                [shard],
                dtype=torch.bfloat16,
                extra={"source_dir": os.fspath(src)},
            )

            path, why = W.baked_state(out)
            self.assertIsNotNone(path, why)

            # the published checkpoint changes under us
            time.sleep(0.01)
            save_file({"w": torch.zeros(4)}, os.fspath(shard))
            path, why = W.baked_state(out)
            self.assertIsNone(path)
            self.assertIn("changed", why)

    def test_a_missing_bake_is_a_reason_not_an_exception(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path, why = W.baked_state(Path(tmp) / "never-made")
            self.assertIsNone(path)
            self.assertTrue(why)

    def test_a_manifest_without_a_source_dir_cannot_be_rechecked(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "baked"
            out.mkdir()
            (out / "model.safetensors").write_bytes(b"x")
            (out / "baked.json").write_text(json.dumps({"format": 1, "sources": []}))
            path, why = W.baked_state(out)
            self.assertIsNone(path)
            self.assertIn("no source to re-check", why)

    def test_a_hub_snapshot_is_recorded_as_a_repo_and_revision(self):
        """Not as an absolute path: that pins the bake to one machine and writes
        the account name into a file that may be copied or shared."""
        fake = Path(
            "/tmp/hubroot/models--biohub--ESMC-6B/snapshots/"
            "94605596759c3216963f6b7e5ff7adc1994c95f0"
        )
        ref = W.hub_reference(fake)
        self.assertEqual(
            ref,
            {
                "repo": "biohub/ESMC-6B",
                "revision": "94605596759c3216963f6b7e5ff7adc1994c95f0",
            },
        )
        recorded = W.source_reference(fake)
        self.assertEqual(recorded["source_hub"], ref)
        self.assertNotIn("/home/", recorded["source_dir"])

    def test_a_path_outside_a_hub_cache_has_no_reference(self):
        self.assertIsNone(W.hub_reference("/data/checkpoints/mine"))
        recorded = W.source_reference("/data/checkpoints/mine")
        self.assertNotIn("source_hub", recorded)
        self.assertEqual(recorded["source_dir"], "/data/checkpoints/mine")

    def test_a_home_path_is_recorded_without_the_account_name(self):
        under_home = Path.home() / "somewhere" / "ckpt"
        self.assertTrue(W.redact_home(under_home).startswith("~/"))
        self.assertNotIn(Path.home().name, W.redact_home(under_home))

    def test_a_pinned_revision_ignores_mtime_entirely(self):
        """A hub snapshot is named after the commit it is, so a re-fetch of the
        same revision changes every mtime and nothing else.

        Leaving mtime in made the fallback STICKY: one stock start calls the
        model package's resolver, the resolver re-fetches, and from then on
        every start calls the bake stale and pays the slow path. Measured that
        way round on this machine before this check existed.
        """
        import os
        import tempfile

        import torch
        from safetensors.torch import save_file

        with tempfile.TemporaryDirectory() as tmp:
            # the shape hub_reference reads: .../models--org--name/snapshots/<sha>
            snap = (
                Path(tmp)
                / "hub"
                / "models--acme--thing"
                / "snapshots"
                / "0123456789abcdef0123456789abcdef01234567"
            )
            snap.mkdir(parents=True)
            src = snap / "shard.safetensors"
            save_file({"a": torch.ones(4, 4)}, str(src))
            out = Path(tmp) / "baked"
            os.environ["HF_HUB_CACHE"] = str(Path(tmp) / "hub")
            try:
                # extra= is how a recipe records where it read from; bake
                # itself does not look at the paths it was handed.
                W.bake(
                    out,
                    [("a", torch.ones(4, 4))],
                    [src],
                    extra=W.source_reference(snap),
                )
                man = W.read_manifest(out)
                self.assertEqual(man["source_hub"]["repo"], "acme/thing")

                # a re-fetch of the same revision: new mtime, same bytes
                os.utime(src, ns=(0, 0))
                path, why = W.baked_state(out)
                self.assertIsNotNone(path, why)

                # a size change under the same revision is still caught
                save_file({"a": torch.ones(8, 8)}, str(src))
                path, why = W.baked_state(out)
                self.assertIsNone(path)
                self.assertIn("pinned revision", why)
            finally:
                os.environ.pop("HF_HUB_CACHE", None)

    def test_a_source_that_is_not_hub_pinned_still_reports_an_mtime_change(self):
        """Without a revision there is nothing to vouch for the bytes, so the
        cheap check has to keep being suspicious."""
        import os
        import tempfile

        import torch
        from safetensors.torch import save_file

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "loose" / "shard.safetensors"
            src.parent.mkdir()
            save_file({"a": torch.ones(4, 4)}, str(src))
            out = Path(tmp) / "baked"
            W.bake(
                out,
                [("a", torch.ones(4, 4))],
                [src],
                extra=W.source_reference(src.parent),
            )
            self.assertNotIn("source_hub", W.read_manifest(out))

            os.utime(src, ns=(0, 0))
            path, why = W.baked_state(out)
            self.assertIsNone(path)
            self.assertIn("different mtimes", why)

    def test_a_re_download_is_told_apart_from_a_real_change(self):
        """Measured: re-fetching an identical snapshot rewrote every mtime and
        the cheap check called it a change, costing a needless bake."""
        import tempfile

        import torch
        from safetensors.torch import save_file

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "shard.safetensors"
            save_file({"a": torch.ones(4, 4)}, str(src))
            out = Path(tmp) / "baked"
            W.bake(
                out,
                [("a", torch.ones(4, 4))],
                [src],
                extra={"sha256_sources": {src.name: W.digest(src)}},
            )

            # Same bytes, new mtime -- exactly what a re-download leaves behind.
            os.utime(src, ns=(0, 0))
            path, why = W.baked_state(out, [src])
            self.assertIsNone(path)
            self.assertIn("different mtimes", why)

            ok, detail = W.sources_match_by_digest(out, [src])
            self.assertTrue(ok, detail)

            W.refresh_fingerprint(out, [src])
            path, why = W.baked_state(out, [src])
            self.assertIsNotNone(path, why)

    def test_digest_disagreement_is_not_excused(self):
        import tempfile

        import torch
        from safetensors.torch import save_file

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "shard.safetensors"
            save_file({"a": torch.ones(4, 4)}, str(src))
            out = Path(tmp) / "baked"
            W.bake(
                out,
                [("a", torch.ones(4, 4))],
                [src],
                extra={"sha256_sources": {src.name: W.digest(src)}},
            )

            save_file({"a": torch.zeros(4, 4)}, str(src))  # genuinely different
            ok, detail = W.sources_match_by_digest(out, [src])
            self.assertFalse(ok)
            self.assertIn("differ", detail)

    def test_a_manifest_with_no_digests_answers_unknown_not_no(self):
        """None and False are different answers; a caller must not conflate them."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "baked"
            out.mkdir()
            (out / "baked.json").write_text(json.dumps({"format": 1}))
            ok, detail = W.sources_match_by_digest(out, [])
            self.assertIsNone(ok)
            self.assertIn("no source digests", detail)


@unittest.skipUnless(HAVE_TORCH, "torch and safetensors are needed")
class LoadTests(unittest.TestCase):
    def test_cpu_load_returns_the_same_bytes_as_safetensors(self):
        import tempfile

        import torch
        from safetensors.torch import load_file, save_file

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "model.safetensors"
            want = {f"t{i}": torch.randn(7, 11).to(torch.bfloat16) for i in range(6)}
            save_file(want, os.fspath(p))
            sd, report = W.load(p, device="cpu")
            self.assertEqual(report["route"], "safetensors_load_file")
            ref = load_file(os.fspath(p))
            for k in want:
                self.assertTrue(torch.equal(sd[k], ref[k]), k)

    def test_drop_page_cache_is_not_an_error_on_an_ordinary_file(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "f"
            p.write_bytes(b"0" * 8192)
            self.assertEqual(W.drop_page_cache(p), 0)


@unittest.skipUnless(HAVE_TORCH, "torch and safetensors are needed")
class TruncationTests(unittest.TestCase):
    def test_a_truncated_artifact_is_caught_by_a_stat_not_by_the_reader(self):
        """A bake killed partway must not get as far as the read.

        A start cannot afford to hash the artifact, so the manifest records its
        size and the start compares it. Without this the first symptom is a
        failure deep inside the loader, which reads like a loader defect.
        """
        import tempfile

        import torch
        from safetensors.torch import load_file, save_file

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            shard = src / "model.safetensors"
            save_file({"w": torch.ones(256, 256)}, os.fspath(shard))
            out = Path(tmp) / "baked"
            man = W.bake(
                out,
                iter(list(load_file(os.fspath(shard)).items())),
                [shard],
                dtype=torch.bfloat16,
                extra={"source_dir": os.fspath(src)},
            )
            target = out / man["weight_file"]
            self.assertEqual(man["file_bytes"], target.stat().st_size)

            path, why = W.baked_state(out)
            self.assertIsNotNone(path, why)

            with open(target, "r+b") as fh:
                fh.truncate(man["file_bytes"] - 4096)
            path, why = W.baked_state(out)
            self.assertIsNone(path)
            self.assertIn("truncated", why)


class ManifestWiringTests(unittest.TestCase):
    """[weights] prepare has to reach the step that runs it."""

    def test_every_provider_manifest_still_parses(self):
        from tooluniverse.remote_resident import manifest as M

        found = sorted((SRC / "remote").glob("*/provider.toml"))
        self.assertGreater(len(found), 20)
        for p in found:
            M.load(p)

    def test_esmc_declares_a_prepare_step_that_names_a_script_that_exists(self):
        from tooluniverse.remote_resident import manifest as M

        m = M.load(SRC / "remote" / "esmc" / "provider.toml")
        self.assertTrue(m.weights_prepare)
        self.assertTrue(m.weights_prepare_dir)
        self.assertIn("{prepared}", m.weights_prepare)
        self.assertIn("{python}", m.weights_prepare)
        # the placeholders the step actually fills, and nothing else
        m.weights_prepare.format(
            python="p",
            weights_root="w",
            prepared="b",
            provider_dir="d",
            kit="k",
            slug="s",
        )
        self.assertTrue((m.directory / "prepare_weights.py").is_file())

    def test_a_provider_without_prepare_skips_the_step(self):
        from tooluniverse.remote_resident import manifest as M
        from tooluniverse.remote_resident import setup as S

        m = M.load(SRC / "remote" / "proteinmpnn" / "provider.toml")
        self.assertIsNone(m.weights_prepare)
        result = S.step_prepare(m)
        self.assertEqual(result.verdict, S.SKIPPED)
        self.assertTrue(result.ok)

    def test_the_manifest_and_the_worker_agree_on_where_the_bake_LIVES(self):
        """The one coupling that fails silently and costs 170 s a start.

        The step writes where `prepare_dir` says; the worker reads where
        `weights.default_bake_dir` says. Nothing connects them at runtime, so
        when the default moved, a draft of this change left the manifest
        pointing at the old location: setup reported success, the worker found
        nothing, and every start quietly paid the stock load again.
        """
        from tooluniverse.remote_resident import manifest as M

        m = M.load(SRC / "remote" / "esmc" / "provider.toml")
        declared = Path(m.weights_prepare_dir).expanduser()
        self.assertEqual(declared, Path(W.DEFAULT_BAKE_ROOT).expanduser() / "esmc-6b")

    def test_the_declared_budget_covers_the_BOUNDED_reserve(self):
        """The arithmetic that turns 28.75 from a coincidence into a guarantee.

        Measured on the card in `verified_on`, prepared checkpoint, through the
        worker's own socket, at the worker's OWN ceiling rather than the 1600
        residues an earlier ladder stopped at:

          4096 residues, what the request actually had live   18.26 GiB
          the hoard the trim is allowed to leave behind        4.00 GiB
          strictly ascending 76 -> 4096, unbounded            41.73 GiB
          the same run with the trim in place                 23.53 GiB

        The worker hands cached blocks back when the pool holds more than the
        work used plus that slack, so the worst reserve is live + slack + one
        request's growth. If someone raises the slack or the residue limit
        without re-measuring, this fails here rather than by handing the
        admission gate a job that does not fit.
        """
        import re

        from tooluniverse.remote_resident import manifest as M

        worker = (
            SRC / "remote" / "esmc" / "resident" / "esmc_resident_worker.py"
        ).read_text()
        slack = float(
            re.search(
                r"^RESERVE_SLACK_GIB = float\(\s*os\.environ\.get\("
                r'"TOOLUNIVERSE_ESMC_RESERVE_SLACK_GIB"\) or ([\d.]+)\)',
                worker,
                re.M,
            ).group(1)
        )
        max_residues = int(
            re.search(r"^MAX_RESIDUES = ([\d_]+)", worker, re.M)
            .group(1)
            .replace("_", "")
        )
        self.assertEqual(max_residues, 4096, "re-measure the live term")

        LIVE_AT_THE_CEILING_GIB = 18.26  # 4096 residues, measured
        MEASURED_WORST_RESERVE_GIB = 23.53  # ascending, with the trim in place
        m = M.load(SRC / "remote" / "esmc" / "provider.toml")
        self.assertGreaterEqual(
            m.vram_budget_gb,
            MEASURED_WORST_RESERVE_GIB,
            f"budget {m.vram_budget_gb} is below a measured reserve",
        )
        self.assertGreaterEqual(
            m.vram_budget_gb,
            LIVE_AT_THE_CEILING_GIB + slack,
            f"budget {m.vram_budget_gb} does not cover {LIVE_AT_THE_CEILING_GIB} "
            f"GiB of live tensors plus the {slack} GiB hoard the trim allows",
        )

    def test_the_trim_fires_on_the_hoard_and_not_on_the_total(self):
        """Measured: trimming whenever the reserve passed a line cost eight
        consecutive 4096-residue requests 3.53-6.53 s each instead of
        2.81-2.85 s, on a workload whose reserve never grew on its own. The
        quantity that separates hoarding from need is reserved MINUS live."""
        worker = (
            SRC / "remote" / "esmc" / "resident" / "esmc_resident_worker.py"
        ).read_text()
        self.assertIn("reserved - live", worker)
        self.assertNotIn("RESERVE_CEILING_GIB", worker)

    def test_the_prepared_location_is_not_a_cache_directory(self):
        """`~/.cache` tells other tools, and anyone short of disk, that the
        contents are disposable. Regenerating this one needs the 23.66 GiB
        source still present, or a 462 s download, and a 28 GiB memory peak."""
        from tooluniverse.remote_resident import manifest as M

        m = M.load(SRC / "remote" / "esmc" / "provider.toml")
        self.assertNotIn(".cache", m.weights_prepare_dir)
        self.assertNotIn(".cache", W.DEFAULT_BAKE_ROOT)
        worker = (
            SRC / "remote" / "esmc" / "resident" / "esmc_resident_worker.py"
        ).read_text()
        self.assertNotIn(".cache/tooluniverse/baked", worker)

    def test_a_bake_left_in_the_old_location_is_still_found(self):
        """Moving the default must not orphan a bake a host already has."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            fresh, legacy = Path(tmp) / "new", Path(tmp) / "old"
            saved = (W.DEFAULT_BAKE_ROOT, W.LEGACY_BAKE_ROOT)
            W.DEFAULT_BAKE_ROOT, W.LEGACY_BAKE_ROOT = str(fresh), str(legacy)
            try:
                self.assertEqual(W.default_bake_dir("p-6b"), fresh / "p-6b")

                (legacy / "p-6b").mkdir(parents=True)
                (legacy / "p-6b" / "baked.json").write_text("{}")
                self.assertEqual(W.default_bake_dir("p-6b"), legacy / "p-6b")

                (fresh / "p-6b").mkdir(parents=True)
                (fresh / "p-6b" / "baked.json").write_text("{}")
                self.assertEqual(W.default_bake_dir("p-6b"), fresh / "p-6b")
            finally:
                W.DEFAULT_BAKE_ROOT, W.LEGACY_BAKE_ROOT = saved

    def test_every_step_can_be_selected_with_only(self):
        """A step the CLI cannot name is a step nobody can re-run on its own.

        `--only` carries a literal tuple, because deriving it would import a
        provider-only module on every `tu` startup. That is fine; drifting
        from the steps that exist is not, and `prepare` did exactly that.
        """
        from tooluniverse.cli import build_parser
        from tooluniverse.remote_resident import setup as S

        action = None
        for a in build_parser()._actions:
            if a.dest == "command":
                remote = a.choices["remote"]
                for b in remote._actions:
                    if b.dest == "remote_command":
                        for c in b.choices["setup"]._actions:
                            if c.dest == "only":
                                action = c
        self.assertIsNotNone(action, "could not find `tu remote setup --only`")
        offered = set(action.choices)
        exist = {
            f.__name__.removeprefix("step_")
            for f in tuple(S.STEPS) + tuple(S.CONTAINER_STEPS)
        }
        self.assertEqual(
            offered,
            exist,
            f"--only offers {sorted(offered)} but the steps are {sorted(exist)}",
        )

    def test_the_prepare_step_runs_in_the_pipeline_after_weights(self):
        from tooluniverse.remote_resident import setup as S

        names = [f.__name__ for f in S.STEPS]
        self.assertIn("step_prepare", names)
        self.assertLess(names.index("step_weights"), names.index("step_prepare"))
        self.assertLess(names.index("step_prepare"), names.index("step_smoke"))


if __name__ == "__main__":
    unittest.main()
