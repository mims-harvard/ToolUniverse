"""esmfold2 declares a VRAM budget; this keeps it coupled to a measurement.

The defect this guards against was real and shipped. The manifest declared
25.28 GiB, measured over a ladder that stopped at 800 residues, while the tool
accepted 2000 -- and the tool's own refusal message said so out loud ("the
provider's declared VRAM budget is measured at 800") without anything failing.
Re-measured at 1200 residues the provider needs 38.3 GiB: a 13.0 GiB
under-declaration, which on a shared card is the admission gate letting a
second resident in beside a provider that will take the whole pool.

Nothing here runs the model. These are arithmetic over two numbers that live in
different files, which is exactly where they drifted.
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
PROVIDER = REPO_ROOT / "src/tooluniverse/remote/esmfold2"

# MEASURED on the card named in the manifest's verified_on, one held worker,
# single chain, peak reserved. The last row is the 2026-12-05 extension past
# the ladder the shipped budget was derived from; it is a single request on a
# freshly started worker, so it is live need rather than allocator hoarding.
MEASURED_PEAK_GIB = {
    100: 13.12,
    200: 13.63,
    400: 15.49,
    800: 24.42,
    1200: 38.30,
}


def _esmfold2_tool():
    """The tool module, loaded without registering anything."""
    registry = types.ModuleType("tooluniverse.mcp_tool_registry")
    registry.register_mcp_tool = lambda *_a, **_k: (lambda fn: fn)
    registry.start_mcp_server = mock.Mock()

    path = PROVIDER / "esmfold2_tool.py"
    spec = importlib.util.spec_from_file_location("esmfold2_tool_under_test", path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"tooluniverse.mcp_tool_registry": registry}):
        spec.loader.exec_module(module)
    return module


def _manifest():
    with (PROVIDER / "provider.toml").open("rb") as handle:
        return tomllib.load(handle)


class VramEnvelopeTests(unittest.TestCase):
    def test_the_declared_budget_covers_the_longest_input_the_tool_accepts(self):
        """The whole defect in one line: whatever length the tool will serve,
        the declared budget has to cover what that length was measured to cost."""
        tool = _esmfold2_tool()
        accepted = tool.MAX_RESIDUES_TOTAL
        declared = _manifest()["gpu"]["vram_budget_gb"]

        covered = [n for n in MEASURED_PEAK_GIB if n <= accepted]
        worst = max(MEASURED_PEAK_GIB[n] for n in covered)
        assert declared >= worst, (
            f"esmfold2 serves up to {accepted} residues, measured at "
            f"{worst} GiB, but declares {declared} GiB"
        )

    def test_the_accepted_length_was_actually_measured(self):
        """A cap raised past the ladder is the shipped defect coming back: the
        gate would reserve for a length nobody has ever paid the cost of."""
        tool = _esmfold2_tool()
        assert tool.MEASURED_RESIDUES_TOTAL in MEASURED_PEAK_GIB, (
            f"{tool.MEASURED_RESIDUES_TOTAL} residues is not a row of the "
            f"measured ladder {sorted(MEASURED_PEAK_GIB)}"
        )
        assert tool.MEASURED_RESIDUES_TOTAL == max(MEASURED_PEAK_GIB), (
            "declare at the top of what was measured, not below it"
        )
        assert tool.MAX_RESIDUES_TOTAL <= tool.MEASURED_RESIDUES_TOTAL

    def test_the_budget_is_not_wasteful_either(self):
        """Over-declaring is not free: the gate refuses co-residents it could
        have admitted. One ladder step of slack, not three."""
        declared = _manifest()["gpu"]["vram_budget_gb"]
        worst = MEASURED_PEAK_GIB[max(MEASURED_PEAK_GIB)]
        assert declared <= worst * 1.25, (
            f"{declared} GiB against a measured {worst} GiB is more headroom "
            f"than a measurement justifies"
        )

    def test_an_operator_who_measured_further_can_raise_the_cap(self):
        """The fix narrows the DEFAULT, it does not remove the capability: the
        2000-residue path is still reachable, by someone who says so."""
        with mock.patch.dict(
            os.environ, {"TOOLUNIVERSE_ESMFOLD2_MAX_RESIDUES": "2000"}
        ):
            tool = _esmfold2_tool()
        assert tool.MAX_RESIDUES_TOTAL == 2000

    def test_the_refusal_names_the_envelope_and_the_override(self):
        """A refusal a caller cannot act on is a dead end."""
        tool = _esmfold2_tool()
        with self.assertRaises(ValueError) as caught:
            tool._validate_chains([{"sequence": "A" * (tool.MAX_RESIDUES_TOTAL + 1)}])
        message = str(caught.exception)
        assert str(tool.MEASURED_RESIDUES_TOTAL) in message
        assert "TOOLUNIVERSE_ESMFOLD2_MAX_RESIDUES" in message

    def test_a_length_inside_the_envelope_is_still_served(self):
        """The guard rejects what it should and nothing more."""
        tool = _esmfold2_tool()
        chains = tool._validate_chains([{"sequence": "A" * tool.MAX_RESIDUES_TOTAL}])
        assert len(chains) == 1
        assert chains[0]["msa"] is None


if __name__ == "__main__":
    unittest.main()
