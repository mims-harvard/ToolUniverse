"""Single-sample Gene Set Enrichment Analysis (ssGSEA, pure NumPy).

ssGSEA (Barbie et al., Nature 2009) scores, *for each sample independently*, how
enriched a gene set is among that sample's highly-expressed genes — turning an
expression matrix + gene sets into a (gene_set x sample) signature-score matrix.
It is the basis of per-sample signature scoring (immune infiltration, pathway
activity, molecular subtyping). Unlike GSEA-prerank (one ranked contrast), this
takes a full expression matrix and needs no phenotype labels.

For each sample the genes are ranked by expression; for each gene set the score
is the integrated (summed) difference between the rank-weighted cumulative
distribution of set genes and that of the remaining genes — a positive score
means the set's genes sit among the sample's top-expressed genes.

Deterministic rank-based math (no R, no permutation), so it runs and is testable
directly. ``run()`` returns a ``{status, data, metadata}`` dict and never raises.

Reference
---------
Barbie DA, Tamayo P, Boehm JS, et al. "Systematic RNA interference reveals that
oncogenic KRAS-driven cancers require TBK1." Nature 462, 108-112 (2009).
"""

from typing import Any, Dict, List, Optional

import numpy as np

from .base_tool import BaseTool
from .gsva_tool import _rankdata_avg
from .tool_registry import register_tool


@register_tool("SSGSEATool")
class SSGSEATool(BaseTool):
    """Single-sample GSEA: per-sample enrichment score for each gene set."""

    def __init__(self, tool_config: Optional[Dict[str, Any]] = None):
        super().__init__(tool_config)
        self.tool_config = tool_config or {}

    # ------------------------------------------------------------------ run
    def run(self, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = arguments or {}
        parsed = self._parse_expression(args)
        if isinstance(parsed, dict) and "error" in parsed:
            return parsed
        genes, samples, matrix = parsed  # matrix: genes x samples

        gene_sets, gs_error = self._parse_gene_sets(args)
        if gs_error is not None:
            return gs_error

        alpha_arg = args.get("alpha")
        try:
            alpha = 0.25 if alpha_arg is None else float(alpha_arg)
        except (TypeError, ValueError):
            return self._err("alpha must be a number.")
        if not 0 <= alpha < float("inf"):
            return self._err("alpha must be zero or positive.")
        index = {g: i for i, g in enumerate(genes)}
        set_idx = {
            name: np.array(sorted({index[g] for g in members if g in index}), dtype=int)
            for name, members in gene_sets.items()
        }

        scores: Dict[str, Dict[str, float]] = {}
        skipped = []
        for name, idx in set_idx.items():
            # A set holding every gene leaves nothing to compare it with.
            if len(idx) < 2 or len(idx) == len(genes):
                skipped.append(name)
                continue
            scores[name] = {
                samples[j]: self._ssgsea(matrix[:, j], idx, alpha)
                for j in range(matrix.shape[1])
            }

        if not scores:
            return self._err(
                "No gene set has >= 2 genes present in the expression matrix "
                "(a set holding every gene cannot be scored either)."
            )
        return {
            "status": "success",
            "data": {
                "n_genes": int(len(genes)),
                "n_samples": int(len(samples)),
                "samples": samples,
                "enrichment_scores": scores,
                "skipped_sets": skipped,
            },
            "metadata": {
                "method": "ssGSEA (Barbie et al. 2009)",
                "alpha": alpha,
                "note": (
                    "enrichment_scores[set][sample]; positive = the set's genes are "
                    "among that sample's highly-expressed genes. Scores are "
                    "comparable across samples for a given set."
                ),
            },
        }

    # --------------------------------------------------------------- ssgsea
    @staticmethod
    def _ssgsea(expr: np.ndarray, set_idx: np.ndarray, alpha: float) -> float:
        """ssGSEA enrichment score for one sample (expr) and one gene set."""
        n = len(expr)
        rank = _rankdata_avg(expr)  # highest expression = largest rank, ties averaged
        in_set = np.zeros(n, dtype=bool)
        in_set[set_idx] = True
        w = np.where(in_set, rank**alpha, 0.0)
        step = w / w.sum() - (~in_set) / (n - len(set_idx))
        # Genes with equal expression have no order among themselves, so each
        # takes the mean step of its tied group. Otherwise the score depends on
        # the row order of the matrix (zeros are a large tied group in RNA-seq).
        _, group = np.unique(-rank, return_inverse=True)
        mean_step = np.bincount(group, weights=step) / np.bincount(group)
        return float(np.sum(np.cumsum(mean_step[np.sort(group)])))

    # -------------------------------------------------------------- inputs
    def _parse_expression(self, args: Dict[str, Any]):
        expr = args.get("expression")
        if isinstance(expr, dict) and expr:
            genes = [str(g) for g in expr]
            try:
                rows = [
                    [
                        float(v)
                        for v in (vals if isinstance(vals, (list, tuple)) else [vals])
                    ]
                    for vals in expr.values()
                ]
            except (TypeError, ValueError):
                return self._err("expression values must be numbers (per sample).")
            widths = {len(r) for r in rows}
            if len(widths) != 1:
                return self._err(
                    "every gene must have the same number of sample values."
                )
            matrix = np.asarray(rows, dtype=float)
            n_samples = matrix.shape[1]
            samples = [str(s) for s in (args.get("samples") or [])]
            if not samples:
                samples = [f"sample_{j + 1}" for j in range(n_samples)]
            if len(samples) != n_samples or len(set(samples)) != n_samples:
                return self._err(
                    f"samples must be {n_samples} different names, one per value "
                    f"of each gene (got {len(samples)}, {len(set(samples))} different)."
                )
            if not np.all(np.isfinite(matrix)):
                return self._err("expression contains a missing or infinite value.")
        else:
            return self._err(
                "Provide expression ({gene: [value_per_sample]}) — a genes x samples matrix."
            )
        if len(genes) < 10:
            return self._err("At least 10 genes are required.")
        return genes, samples, matrix

    def _parse_gene_sets(self, args: Dict[str, Any]):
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
        return {"status": "error", "error": message, "source": "SSGSEATool"}
