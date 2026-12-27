"""rfd4_proteina declares a VRAM budget; this keeps it coupled to a measurement.

The defect this guards against was real and shipped, and the manifest stated it
itself without anything failing on it: `vram_budget_gb = 6.0`, derived from a
ladder whose only rung was a 100-residue design, beside a comment admitting it
"is NOT a measured ceiling for long inputs". Measured on 2026-12-05 the same
provider needs 13.43 GiB at 1024 residues on the native backend and 15.92 GiB
on bioir -- a 9.92 GiB under-declaration, 2.65x, which on a shared card is the
admission gate waving a second resident in beside a provider that is about to
take two thirds of the pool.

Two things in that manifest were reasoning errors rather than missing work, and
both are the kind a test can hold:

  * "the budget is deliberately above the largest observation rather than fitted
    to it" -- true at 100 residues, where 6.0 sits above 1.90. It mistakes slack
    at one input size for a margin along the length axis. The 670-residue rung
    consumes all of it and 2.33 GiB more.

  * "upstream caps a design at 1024 tokens" -- half true. That ceiling is
    upstream's largest `compile_lengths` bucket and it refuses on the native
    backend only; `generate.py` sets `compile_lengths = None` for bioir, so
    nothing bounds a bioir design. See UPSTREAM_NATIVE_CEILING_RESIDUES.

Nothing here runs the model. These are arithmetic over numbers that live in two
different files, which is exactly where they drifted.
"""

import importlib.util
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
PROVIDER = REPO_ROOT / "src/tooluniverse/remote/rfd4_proteina"

# MEASURED on the card named in the manifest's verified_on, 2026-12-05, one
# design per request, `thinking_medium`, ascending in a worker nothing larger
# had touched. The worker calls torch.cuda.reset_peak_memory_stats() before
# each request, so a figure is that request's high-water mark rather than the
# worker's whole life -- but the reset rebases on what the allocator already
# holds, so a later request still carries pools cached for earlier shapes. The
# manifest's table records which request of its worker each reading was; see
# NON_MONOTONE_SAME_BUCKET below for the one place that is visible here.
#
# Peak reserved GiB by designed residues, per backend. The two backends are
# separate ladders because they are separate envelopes, not one envelope with
# noise: bioir is dearer at every length that was measured on both.
MEASURED_PEAK_GIB = {
    "native": {
        100: 1.90,
        200: 2.26,
        400: 4.00,
        512: 4.67,
        670: 8.33,
        768: 7.49,
        1024: 13.43,
    },
    "bioir": {
        100: 2.73,
        200: 3.22,
        400: 5.21,
        512: 5.91,
        768: 10.06,
        1024: 15.92,
    },
}

# The bioir surcharge over native, which GROWS with length -- 0.83 GiB at 100
# residues against 2.49 at 1024 -- and is why the budget is read off the bioir
# column rather than scaled up from a cheap rung. It is not attributable to
# upstream's CUDA graph capture: capture is off above 511 tokens
# (`cuda_graph_max_tokens: 511`) and the delta is +1.21 at 400 with a graph
# against +1.24 at 512 without one. Those two rungs are the cleanest pair in
# the ladder (400 a second request on both backends, 512 a first on both), so
# that 0.03 GiB is not hiding inside the allocator noise below.
CLEANEST_DELTA_PAIR = {400: 1.21, 512: 1.24}

# THE LADDER IS NOT MONOTONE AND THAT IS NOT AN ERROR. native 670 reads 8.33
# and native 768 reads 7.49, and the two are the SAME SHAPE: upstream pads every
# request up to the smallest `compile_lengths` bucket that fits it, and 670 and
# 768 both land in the 768 bucket. The difference is where each sat in its
# worker -- 670 was a third request and 768 a second -- so the 0.84 GiB between
# them is the caching allocator carrying pools forward from earlier shapes, not
# length. It is the measured size of this ladder's own noise, and it is why
# STANDARD declares a budget from the later requests rather than the cleanest
# one (boltz: 4.31 -> 5.15 -> 5.54). The declared figure below is a second
# request for the same reason, which makes it an upper bound on live need and
# the right side to err on for an admission gate.
NON_MONOTONE_SAME_BUCKET = {670, 768}

# The replicate axis, measured at the cheap rung in one held worker. A name is
# not a measurement: "replicates" sounds like a batch dimension and is not one.
MEASURED_REPLICATE_CORNERS = {
    (100, 1): 1.89,
    (100, 8): 1.89,
}


def _tool_module():
    """The tool module, loaded without registering anything."""
    registry = types.ModuleType("tooluniverse.mcp_tool_registry")
    registry.register_mcp_tool = lambda *_a, **_k: (lambda fn: fn)
    registry.start_mcp_server = mock.Mock()

    path = PROVIDER / "rfd4_proteina_tool.py"
    spec = importlib.util.spec_from_file_location("rfd4_proteina_tool_under_test", path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"tooluniverse.mcp_tool_registry": registry}):
        spec.loader.exec_module(module)
    return module


def _manifest():
    with (PROVIDER / "provider.toml").open("rb") as handle:
        return tomllib.load(handle)


def _declared():
    return _manifest()["gpu"]["vram_budget_gb"]


def _worst_corner():
    """The dearest measured point across both backends and every length."""
    return max(
        peak for ladder in MEASURED_PEAK_GIB.values() for peak in ladder.values()
    )


class VramEnvelopeTests(unittest.TestCase):
    def test_the_declared_budget_covers_the_worst_measured_corner(self):
        """The whole defect in one line. Fails on the shipped 6.0."""
        declared = _declared()
        worst = _worst_corner()
        assert declared >= worst, (
            f"rfd4_proteina declares {declared} GiB and was measured at "
            f"{worst} GiB; the admission gate reserves the declaration"
        )

    def test_every_backend_is_covered_at_every_measured_length(self):
        """A per-backend check, because a budget that covered only the cheaper
        backend would pass the test above if bioir were ever dropped from it."""
        declared = _declared()
        for backend, ladder in MEASURED_PEAK_GIB.items():
            for residues, peak in sorted(ladder.items()):
                assert declared >= peak, (
                    f"{backend} at {residues} residues reserves {peak} GiB "
                    f"against a declared {declared}"
                )

    def test_the_budget_is_not_wasteful_either(self):
        """Over-declaring is not free: the gate refuses co-residents it could
        have admitted. One rung of slack, not three."""
        declared = _declared()
        worst = _worst_corner()
        assert declared <= worst * 1.25, (
            f"{declared} GiB against a measured {worst} GiB is more headroom "
            f"than a measurement justifies"
        )

    def test_the_ladder_reaches_the_length_upstream_will_serve(self):
        """The shipped defect restated: a ladder that stops below the longest
        input the provider accepts leaves every length between the two served
        against a budget nobody measured."""
        tool = _tool_module()
        top = tool.UPSTREAM_NATIVE_CEILING_RESIDUES
        assert tool.MEASURED_RESIDUES_TOTAL == top, (
            "the measured envelope and the ceiling upstream enforces have to "
            "be the same number, or the gap is unmeasured again"
        )
        for backend, ladder in MEASURED_PEAK_GIB.items():
            assert top in ladder, (
                f"{backend} has no rung at {top} residues, the longest design "
                f"upstream's own compile buckets will serve"
            )
            assert max(ladder) == top, (
                f"{backend}'s ladder tops out at {max(ladder)}, not {top}"
            )

    def test_the_replicate_axis_was_measured_to_the_cap_the_tool_allows(self):
        """MAX_REPLICATES is a caller-settable multiplier on the wall clock and
        was measured flat in VRAM. Raising it past what was measured would be
        the same defect on the second axis."""
        tool = _tool_module()
        assert tool.MAX_REPLICATES <= tool.MEASURED_REPLICATES
        assert (100, tool.MEASURED_REPLICATES) in MEASURED_REPLICATE_CORNERS, (
            f"{tool.MEASURED_REPLICATES} replicates is not a measured corner"
        )

    def test_replicates_do_not_multiply_the_peak(self):
        """Recorded so a later change that batches replicates fails here rather
        than in production: today the eight designs run in sequence and the
        peak at eight equals the peak at one."""
        one = MEASURED_REPLICATE_CORNERS[(100, 1)]
        eight = MEASURED_REPLICATE_CORNERS[(100, 8)]
        assert eight == one, (
            "replicates measured flat; if that changes, the budget has to "
            "carry the multiplier"
        )

    def test_the_ladder_is_monotone_except_inside_one_padding_bucket(self):
        """Peak must rise with length, or the ladder is measuring something
        other than length. The one exception is two rungs that pad to the same
        bucket, where the gap is allocator carry-over; anything else appearing
        would mean the ladder had stopped being a length ladder."""
        for backend, ladder in MEASURED_PEAK_GIB.items():
            rungs = sorted(ladder)
            for lo, hi in zip(rungs, rungs[1:]):
                if ladder[hi] >= ladder[lo]:
                    continue
                assert {lo, hi} == NON_MONOTONE_SAME_BUCKET, (
                    f"{backend} falls from {ladder[lo]} GiB at {lo} residues to "
                    f"{ladder[hi]} at {hi}, which is not the known "
                    f"same-bucket pair {sorted(NON_MONOTONE_SAME_BUCKET)}"
                )

    def test_the_bioir_surcharge_grows_with_length(self):
        """The reason the budget may not be scaled from a cheap rung. If a
        later measurement ever flattens this, the declaration can be re-derived
        from a shorter ladder -- until then it cannot."""
        shared = sorted(
            set(MEASURED_PEAK_GIB["native"]) & set(MEASURED_PEAK_GIB["bioir"])
        )
        deltas = [
            round(MEASURED_PEAK_GIB["bioir"][n] - MEASURED_PEAK_GIB["native"][n], 2)
            for n in shared
        ]
        assert deltas[-1] > deltas[0] * 2, (
            f"the surcharge runs {deltas} over lengths {shared}; the budget's "
            f"derivation rests on it growing"
        )

    def test_the_graph_cap_is_not_where_the_surcharge_comes_from(self):
        """Holds the one measurement that refuted the obvious explanation, so a
        later edit cannot quietly reintroduce it. Capture is off above 511
        tokens, and the delta does not step there."""
        for residues, expected in CLEANEST_DELTA_PAIR.items():
            actual = round(
                MEASURED_PEAK_GIB["bioir"][residues]
                - MEASURED_PEAK_GIB["native"][residues],
                2,
            )
            assert actual == expected, f"{residues}: {actual} != {expected}"
        step = abs(CLEANEST_DELTA_PAIR[512] - CLEANEST_DELTA_PAIR[400])
        assert step < 0.1, (
            f"the delta steps by {step:.2f} GiB across the 511-token graph cap; "
            f"if that is real, the surcharge has a graph component after all"
        )

    def test_bioir_is_the_dearer_backend_wherever_both_were_measured(self):
        """Not a property of the model but of this ladder, and it is why the
        budget is declared from the bioir column. If a re-measurement ever
        inverts this, the declaration has to be re-derived rather than kept."""
        shared = set(MEASURED_PEAK_GIB["native"]) & set(MEASURED_PEAK_GIB["bioir"])
        assert shared, "the two ladders share no length; they are not comparable"
        for residues in sorted(shared):
            native = MEASURED_PEAK_GIB["native"][residues]
            bioir = MEASURED_PEAK_GIB["bioir"][residues]
            assert bioir > native, (
                f"at {residues} residues bioir measured {bioir} and native "
                f"{native}; the budget's derivation assumes bioir is dearer"
            )

    def test_the_declared_figure_comes_from_the_backend_that_costs_most(self):
        """Ties the number in the manifest to a specific row, so a later edit
        cannot quietly re-derive it from the cheaper column."""
        declared = _declared()
        bioir_top = MEASURED_PEAK_GIB["bioir"][max(MEASURED_PEAK_GIB["bioir"])]
        native_top = MEASURED_PEAK_GIB["native"][max(MEASURED_PEAK_GIB["native"])]
        assert declared >= bioir_top > native_top
        assert declared == bioir_top, (
            f"declare the measured worst corner: {bioir_top} GiB, not {declared}"
        )


if __name__ == "__main__":
    unittest.main()
