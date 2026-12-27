"""Pre-ranked Gene Set Enrichment Analysis (GSEA, pure NumPy).

Given a ranked gene list (each gene scored by, e.g., a differential-expression
statistic) and one or more gene sets, this tool computes the Kolmogorov-Smirnov
style enrichment of each set at the top or bottom of the ranking — the
"pre-ranked GSEA" of Subramanian et al. (PNAS 2005), the analysis every RNA-seq
study runs after differential expression. It complements the existing
over-representation tools (Enrichr) by using the full ranked list rather than a
hard significance cutoff.

For each gene set it returns:
  * **ES**  — enrichment score (max running-sum deviation; sign = up/down)
  * **NES** — normalized ES (ES / mean |ES| of the matching-sign null)
  * **p_value** — permutation p (gene-label permutation of the ranking)
  * **leading_edge** — the genes driving the signal (those before the ES peak)

This is the deterministic GSEAPreranked algorithm with a seeded permutation null,
so it runs and is testable directly (no R, no MSigDB bundled — the caller
supplies the gene sets, e.g. from Enrichr/MSigDB).

``run()`` returns a ``{status, data, metadata}`` dict and never raises.

Reference
---------
Subramanian A, Tamayo P, Mootha VK, et al. "Gene set enrichment analysis: a
knowledge-based approach for interpreting genome-wide expression profiles."
PNAS 102, 15545-15550 (2005).
"""

from typing import Any, Dict, List, Optional

import numpy as np

from .base_tool import BaseTool
from .tool_registry import register_tool

_N_PERM = 1000
_SEED = 0
# Scores closer than this are equal: rounding must not decide a tie. Real scores
# differ by far more, since one step of the running sum is 1 / (genes not in the set).
_TIE = 1e-10
# Members scored at a time. Small enough for the processor's cache: a million was up
# to 15 times slower than summing the ranking when the sets are large.
_BLOCK = 20_000


@register_tool("GSEAPrerankTool")
class GSEAPrerankTool(BaseTool):
    """Pre-ranked GSEA enrichment of gene sets against a ranked gene list."""

    def __init__(self, tool_config: Optional[Dict[str, Any]] = None):
        super().__init__(tool_config)
        self.tool_config = tool_config or {}

    # ------------------------------------------------------------------ run
    def run(self, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = arguments or {}
        ranking = self._parse_ranking(args)
        if isinstance(ranking, dict):
            return ranking
        genes, scores = ranking  # genes sorted by score, descending

        gene_sets, gs_error = self._parse_gene_sets(args)
        if gs_error is not None:
            return gs_error

        try:
            # 0 is a weight (every member counts the same), not a missing value.
            weight = args.get("weight")
            weight = 1.0 if weight is None else float(weight)
            n_perm = args.get("n_permutations")
            n_perm = _N_PERM if n_perm is None else int(n_perm)
        except (TypeError, ValueError):
            return self._err("weight and n_permutations must be numbers.")
        if not 0 <= weight < np.inf or n_perm < 1:
            return self._err("weight must be 0 or more, n_permutations 1 or more.")
        weights = np.abs(scores) ** weight
        index = {g: i for i, g in enumerate(genes)}
        rng = np.random.default_rng(_SEED)

        results = []
        for name, members in gene_sets.items():
            # dedup members (a set may list a gene twice) so a gene's weight is
            # not double-counted and the miss-step denominator stays correct.
            hits = np.array(
                sorted({index[g] for g in members if g in index}), dtype=int
            )
            if len(hits) < 2:
                results.append(
                    {"gene_set": name, "n_overlap": int(len(hits)), "skipped": True}
                )
                continue
            results.append(self._enrich(name, genes, weights, hits, n_perm, rng))

        results.sort(key=lambda r: (r.get("p_value", 1.0), -abs(r.get("nes", 0.0))))
        return {
            "status": "success",
            "data": {
                "n_genes_ranked": int(len(genes)),
                "n_gene_sets": len(gene_sets),
                "results": results,
            },
            "metadata": {
                "method": "pre-ranked GSEA (Subramanian 2005)",
                "weight": weight,
                "n_permutations": n_perm,
                "note": (
                    "ES sign: positive = set enriched at the top of the ranking "
                    "(e.g. up-regulated), negative = bottom. NES normalizes for set "
                    "size; p is a seeded gene-label permutation. Supply gene sets "
                    "via the caller (e.g. an MSigDB/Enrichr library)."
                ),
            },
        }

    # ----------------------------------------------------------- enrichment
    def _enrich(self, name, genes, weights, hits, n_perm, rng):
        n_hits = len(hits)
        (es,), (point,) = self._enrichment_scores(weights, hits[None, :])
        # Leading edge: the members up to the peak of a rise, or from the bottom
        # of a fall. Points alternate: just before a member, then at it.
        member, at_member = divmod(int(point), 2)
        if es > 0:
            leading = hits[: member + at_member]
        else:
            leading = hits[member:] if es < 0 else []
        # Seeded permutation null: score random sets of the same size, drawn as
        # distinct gene ranks. The draw order is fixed by the seeded rng, so the
        # null (and p-value) is reproducible.
        null = np.empty(n_perm)
        block = max(1, _BLOCK // n_hits)
        for start in range(0, n_perm, block):
            draws = [
                rng.choice(len(genes), n_hits, replace=False)
                for _ in range(min(block, n_perm - start))
            ]
            null[start : start + block], _ = self._enrichment_scores(
                weights, np.sort(np.array(draws), axis=1)
            )
        # NES normalizes ES by the mean |ES| of the same-sign null. If no
        # permutation shares the sign of es, fall back to the full null's mean
        # |ES| (and to 1.0 if even that is zero, to avoid division by zero).
        same_sign = null[null * es >= 0]
        if same_sign.size:
            denom = float(np.mean(np.abs(same_sign)))
        else:
            denom = float(np.mean(np.abs(null))) or 1.0
        nes = es / denom if denom else 0.0
        # Nominal p conditions on the observed ES direction, not the full null.
        # Retain the +1 correction; no matching-sign permutations gives p = 1.
        if es >= 0:
            p = (np.sum(null >= es - _TIE) + 1) / (np.sum(null >= 0) + 1)
        else:
            p = (np.sum(null <= es + _TIE) + 1) / (np.sum(null < 0) + 1)
        return {
            "gene_set": name,
            "n_overlap": int(len(hits)),
            "es": float(es),
            "nes": float(nes),
            "p_value": float(p),
            "direction": "up (top of ranking)"
            if es >= 0
            else "down (bottom of ranking)",
            "leading_edge": [genes[i] for i in leading],
        }

    @staticmethod
    def _enrichment_scores(weights, hits):
        """Weighted KS enrichment score of many sets of one size at a time.

        ``hits`` has one set a row, as ascending gene ranks. The running sum
        rises only at a member and falls everywhere else, so its largest
        deviation is at a member or just before one: looking there costs the size
        of the set, not of the whole ranking. When a rise and a fall are equally
        large, the one met first in the ranking counts.

        Returns the scores and, for each, which point it is (2 * i just before
        member i, 2 * i + 1 at it).
        """
        rows, n_hits = hits.shape
        hit_w = weights[hits]
        total = hit_w.sum(axis=1, keepdims=True)
        # A set whose members all weigh zero has no enrichment.
        scored = total > 0
        inc = np.divide(hit_w, total, out=np.zeros_like(hit_w), where=scored)
        misses = (hits - np.arange(n_hits)) / max(1, len(weights) - n_hits)
        at_member = np.cumsum(inc, axis=1) - misses
        points = np.empty((rows, 2 * n_hits))
        points[:, 0::2] = at_member - inc
        points[:, 1::2] = at_member
        points *= scored
        size = np.abs(points)
        peak = np.argmax(size >= size.max(axis=1, keepdims=True) - _TIE, axis=1)
        return points[np.arange(rows), peak], peak

    # -------------------------------------------------------------- inputs
    def _parse_ranking(self, args: Dict[str, Any]):
        ranked = args.get("ranked_genes")
        genes, scores = None, None
        if isinstance(ranked, dict) and ranked:
            genes = list(ranked.keys())
            try:
                scores = [float(v) for v in ranked.values()]
            except (TypeError, ValueError):
                return self._err("ranked_genes values must be numbers.")
        elif args.get("genes") and args.get("scores"):
            genes = list(args["genes"])
            try:
                scores = [float(v) for v in args["scores"]]
            except (TypeError, ValueError):
                return self._err("scores must be numbers.")
            if len(genes) != len(scores):
                return self._err("genes and scores must have the same length.")
        else:
            return self._err(
                "Provide ranked_genes (a {gene: score} object) or genes + scores lists."
            )
        if len(genes) < 10:
            return self._err("At least 10 ranked genes are required.")
        genes = [str(g) for g in genes]
        order = np.argsort(scores)[::-1]  # descending: highest score first
        genes = [genes[i] for i in order]
        scores = np.asarray(scores, dtype=float)[order]
        return genes, scores

    def _parse_gene_sets(self, args: Dict[str, Any]):
        """Return (gene_sets_dict, None) on success or (None, error_dict)."""
        gs = args.get("gene_sets")
        if isinstance(gs, dict) and gs:
            return {str(k): [str(x) for x in v] for k, v in gs.items()}, None
        single = args.get("gene_set")
        if isinstance(single, (list, tuple)) and single:
            return {"gene_set": [str(x) for x in single]}, None
        return None, self._err(
            "Provide gene_sets ({name: [genes]}) or gene_set ([genes])."
        )

    @staticmethod
    def _err(message: str) -> Dict[str, Any]:
        return {"status": "error", "error": message, "source": "GSEAPrerankTool"}
