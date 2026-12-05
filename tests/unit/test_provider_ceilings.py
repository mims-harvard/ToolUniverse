"""A provider that declares a VRAM budget has to refuse what it never measured.

Three resident providers declared a budget measured over a ladder and then
accepted inputs many times larger, bounded only by a byte limit. Each one said
so in its own manifest -- chai1's reads "THIS IS NOT A CEILING", rosettafold3's
"Past 800 it re-measures", af3_torch's "anything beyond 800 must be
re-measured" -- and nothing failed, because prose in a comment is not a check.

The pool's admission gate reserves from the declared figure, so on a shared
card an unbounded request is the gate waving in a co-tenant beside a provider
about to take the whole pool. Six sibling providers already carried the rule
(af2ig, af3_jax, atlasfold, openfold3, openfold3_ob0 at 800, colabfold at 400);
these three were the ones missing it.

Nothing here runs a model. These are the ladder, the declared figure and the
enforced ceiling, which live in three different files and drifted apart.
"""

import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

try:  # 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - 3.10
    import tomli as tomllib


REPO_ROOT = Path(__file__).resolve().parents[2]
REMOTE = REPO_ROOT / "src/tooluniverse/remote"

# MEASURED, each on the card named in its own manifest's verified_on, one held
# worker. The key is the input size; the value is peak reserved in GiB.
LADDERS = {
    "af3_torch": {100: 1.75, 200: 2.37, 400: 4.04, 800: 9.21},
    "chai1": {256: 9.55, 384: 11.87, 512: 14.53, 768: 20.81},
    "rosettafold3": {100: 3.59, 200: 4.27, 400: 6.00, 800: 13.25},
}

# The constant each provider enforces, and the environment name that raises it.
CEILINGS = {
    "af3_torch": ("MEASURED_RESIDUES_TOTAL", "MAX_RESIDUES_TOTAL",
                  "TOOLUNIVERSE_AF3_TORCH_MAX_RESIDUES"),
    "chai1": ("MEASURED_TOKENS_TOTAL", "MAX_TOKENS_TOTAL",
              "TOOLUNIVERSE_CHAI1_MAX_TOKENS"),
    "rosettafold3": ("MEASURED_RESIDUES_TOTAL", "MAX_RESIDUES_TOTAL",
                     "TOOLUNIVERSE_ROSETTAFOLD3_MAX_RESIDUES"),
}


def _tool(slug, environ=None):
    """The provider's tool module, loaded without registering anything."""
    registry = types.ModuleType("tooluniverse.mcp_tool_registry")
    registry.register_mcp_tool = lambda *_a, **_k: (lambda fn: fn)
    registry.start_mcp_server = mock.Mock()

    path = REMOTE / slug / f"{slug}_tool.py"
    spec = importlib.util.spec_from_file_location(f"{slug}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    stubs = {"tooluniverse.mcp_tool_registry": registry}
    with mock.patch.dict(sys.modules, stubs):
        with mock.patch.dict(os.environ, environ or {}):
            spec.loader.exec_module(module)
    return module


def _budget(slug):
    with (REMOTE / slug / "provider.toml").open("rb") as handle:
        return tomllib.load(handle)["gpu"]["vram_budget_gb"]


class CeilingTests(unittest.TestCase):
    def test_the_declared_budget_covers_the_largest_input_accepted(self):
        """The defect, for each of the three: whatever size the tool will serve,
        the declared figure has to cover what that size was measured to cost."""
        for slug, ladder in LADDERS.items():
            with self.subTest(slug=slug):
                _, cap_name, _ = CEILINGS[slug]
                cap = getattr(_tool(slug), cap_name)
                covered = [n for n in ladder if n <= cap]
                self.assertTrue(covered, f"{slug} serves {cap}, below every rung")
                worst = max(ladder[n] for n in covered)
                self.assertGreaterEqual(
                    _budget(slug), worst,
                    f"{slug} serves up to {cap}, measured at {worst} GiB, "
                    f"but declares {_budget(slug)} GiB",
                )

    def test_the_ceiling_is_a_size_that_was_actually_measured(self):
        """A ceiling above the ladder is the shipped defect: the gate would
        reserve for an input nobody has ever paid the cost of."""
        for slug, ladder in LADDERS.items():
            with self.subTest(slug=slug):
                measured_name, cap_name, _ = CEILINGS[slug]
                module = _tool(slug)
                measured = getattr(module, measured_name)
                self.assertIn(
                    measured, ladder,
                    f"{slug}: {measured} is not a rung of {sorted(ladder)}",
                )
                self.assertEqual(measured, max(ladder), f"{slug}: declare at the top")
                self.assertLessEqual(getattr(module, cap_name), measured)

    def test_an_operator_who_measured_further_can_raise_it(self):
        """These fixes narrow the DEFAULT; they remove no capability outright."""
        for slug in CEILINGS:
            with self.subTest(slug=slug):
                _, cap_name, env = CEILINGS[slug]
                module = _tool(slug, {env: "4096"})
                self.assertEqual(getattr(module, cap_name), 4096)

    def test_an_oversized_request_is_refused_and_told_how(self):
        """A refusal the caller cannot act on is a dead end, so it names the
        measured envelope and the variable that raises it."""
        cases = {
            "af3_torch": lambda n: {
                "fold_input": (
                    '{"dialect": "alphafold3", "sequences": '
                    '[{"protein": {"id": "A", "sequence": "' + "A" * n + '"}}]}'
                ),
                "name": "fold",
            },
            "chai1": lambda n: {"fasta": ">protein|name=A\n" + "A" * n + "\n"},
            "rosettafold3": lambda n: {
                "spec": (
                    '[{"name": "x", "components": [{"seq": "' + "A" * n + '", '
                    '"chain_id": "A", "chain_type": "polypeptide(L)"}]}]'
                )
            },
        }
        for slug, build in cases.items():
            with self.subTest(slug=slug):
                measured_name, cap_name, env = CEILINGS[slug]
                module = _tool(slug)
                tool = self._tool_object(module)
                over = getattr(module, cap_name) + 1
                result = tool.run(build(over))
                self.assertIn("error", result, f"{slug} accepted {over}")
                message = result["error"]
                self.assertIn(str(getattr(module, cap_name)), message)
                self.assertIn(env, message)

    def test_a_request_inside_the_envelope_still_reaches_the_worker(self):
        """The guard refuses what it should and nothing more: at exactly the
        ceiling the request gets past validation and on to the model."""
        cases = {
            "af3_torch": lambda n: {
                "fold_input": (
                    '{"dialect": "alphafold3", "sequences": '
                    '[{"protein": {"id": "A", "sequence": "' + "A" * n + '"}}]}'
                ),
                "name": "fold",
            },
            "chai1": lambda n: {"fasta": ">protein|name=A\n" + "A" * n + "\n"},
            "rosettafold3": lambda n: {
                "spec": (
                    '[{"name": "x", "components": [{"seq": "' + "A" * n + '", '
                    '"chain_id": "A", "chain_type": "polypeptide(L)"}]}]'
                )
            },
        }
        for slug, build in cases.items():
            with self.subTest(slug=slug):
                _, cap_name, _ = CEILINGS[slug]
                module = _tool(slug)
                tool = self._tool_object(module)
                sentinel = RuntimeError("reached the worker")
                with mock.patch.object(module, "_worker", side_effect=sentinel):
                    result = tool.run(build(getattr(module, cap_name)))
                # Whatever it reports, it must not be the size refusal.
                self.assertNotIn(
                    "exceeds this server's", str(result.get("error", "")),
                    f"{slug} refused an input at exactly its ceiling",
                )

    def test_chain_copies_count_against_the_ceiling(self):
        """af3_torch's dialect writes copies as a list of ids, and a copy costs
        what it weighs: a 400-residue homodimer is 800 tokens to the pair
        track. Counting the sequence once would let a dimer through at twice
        the measured cost."""
        module = _tool("af3_torch")
        half = module.MAX_RESIDUES_TOTAL // 2
        self.assertEqual(
            module._polymer_residues(
                [{"protein": {"id": ["A", "B"], "sequence": "A" * half}}]
            ),
            half * 2,
        )

    def test_chai1_counts_polymers_and_not_ligand_smiles(self):
        """Ligand records carry SMILES, not residues. Counting them would
        refuse valid small-molecule complexes; the manifest states the limit."""
        module = _tool("chai1")
        fasta = (
            ">protein|name=A\nAAAA\n"
            ">ligand|name=LIG\nCC(=O)Oc1ccccc1C(=O)O\n"
            ">rna|name=R\nACGU\n"
        )
        self.assertEqual(module._polymer_tokens(fasta), 8)

    def test_rosettafold3_says_it_cannot_count_a_structure(self):
        """A CIF to re-predict is not the JSON dialect. Returning 0 would look
        like a passed check; None says the check does not apply."""
        module = _tool("rosettafold3")
        self.assertIsNone(module._spec_residues("data_x\n_atom_site.id\n1\n"))
        self.assertEqual(
            module._spec_residues(
                '[{"name": "x", "components": [{"seq": "AAA"}]}]'
            ),
            3,
        )

    @staticmethod
    def _tool_object(module):
        import inspect

        for _, obj in vars(module).items():
            if inspect.isclass(obj) and hasattr(obj, "run") and obj.__module__ == module.__name__:
                return obj()
        raise AssertionError("no tool class with a run() in this module")


if __name__ == "__main__":
    unittest.main()
