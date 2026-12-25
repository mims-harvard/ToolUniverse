"""Transcription-factor / pathway activity inference by univariate linear model.

Given a per-gene statistic (e.g. a differential-expression t-statistic or
log-fold-change) and a regulatory network (source = TF or pathway, target =
gene, weight = mode of regulation), this tool infers an **activity score** per
source — the ``ulm`` (univariate linear model) method of decoupleR (Badia-i-
Mompel et al., Bioinformatics Advances 2022). It pairs naturally with the
DoRothEA / PROGENy networks already exposed via the OmniPath tools.

For each source it regresses the gene statistic on that source's edge weights
(weight for its targets, 0 otherwise) across all genes, and reports the
**t-value of the slope** as the activity: positive = the source's positive
targets are coordinately up (active), negative = repressed. This is exactly the
deterministic linear algebra decoupleR runs, reimplemented in NumPy, so it needs
no extra dependency and is testable directly.

``run()`` returns a ``{status, data, metadata}`` dict and never raises.

Reference
---------
Badia-i-Mompel P, Vélez Santiago J, Braunger J, et al. "decoupleR: ensemble of
computational methods to infer biological activities from omics data."
Bioinformatics Advances 2, vbac016 (2022).
"""

import math
from typing import Any, Dict, List, Optional

import numpy as np

from .base_tool import BaseTool
from .tool_registry import register_tool


def _incomplete_beta_reg(x: float, a: float, b: float) -> float:
    """Regularized incomplete beta I_x(a, b) by continued fraction (no SciPy)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    if x > (a + 1.0) / (a + b + 2.0):
        return 1.0 - _incomplete_beta_reg(1.0 - x, b, a)
    ln_beta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
    front = math.exp(a * math.log(x) + b * math.log(1.0 - x) - ln_beta)
    tiny = 1e-300
    c = 1.0
    d = 1.0 - (a + b) * x / (a + 1.0)
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        num = m * (b - m) * x / ((a - 1.0 + m2) * (a + m2))
        d = 1.0 + num * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + num / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        num = -(a + m) * (a + b + m) * x / ((a + m2) * (a + 1.0 + m2))
        d = 1.0 + num * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + num / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return front * h / a


def _t_p(t: np.ndarray, df: int) -> np.ndarray:
    """Two-sided p-values from Student's t on df degrees of freedom.

    decoupleR takes these from the t distribution. A normal approximation was
    used here instead, which for the small gene sets this tool accepts (10
    genes, df = 8) understates p by orders of magnitude in the tail: t = 4
    gives 6.3e-5 under the normal and 3.9e-3 under t(8).
    """
    if df <= 0:
        return np.full(len(t), float("nan"))
    return np.array(
        [_incomplete_beta_reg(df / (df + float(x) ** 2), df / 2.0, 0.5) for x in t]
    )


@register_tool("DecouplerULMTool")
class DecouplerULMTool(BaseTool):
    """Infer TF/pathway activities from a gene statistic + a regulatory network."""

    def __init__(self, tool_config: Optional[Dict[str, Any]] = None):
        super().__init__(tool_config)
        self.tool_config = tool_config or {}

    # ------------------------------------------------------------------ run
    def run(self, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = arguments or {}
        stats = self._parse_stats(args)
        if isinstance(stats, dict) and "error" in stats:
            return stats
        genes, y = stats

        net = args.get("network")
        if not isinstance(net, (list, tuple)) or not net:
            return self._err(
                "network must be a non-empty list of {source, target, weight?} edges."
            )
        min_targets = int(args.get("min_targets") or 5)

        index = {g: i for i, g in enumerate(genes)}
        sources: Dict[str, Dict[int, float]] = {}
        for edge in net:
            if not isinstance(edge, dict):
                continue
            s, tgt = edge.get("source"), edge.get("target")
            if s is None or tgt is None or str(tgt) not in index:
                continue
            w = edge.get("weight", edge.get("mor", 1.0))
            try:
                w = float(w)
            except (TypeError, ValueError):
                w = 1.0
            sources.setdefault(str(s), {})[index[str(tgt)]] = w

        usable = {s: tw for s, tw in sources.items() if len(tw) >= min_targets}
        if not usable:
            return self._err(
                f"No source has >= {min_targets} targets present among the ranked "
                "genes. Check that network targets use the same gene IDs."
            )

        activities = self._ulm(y, usable, len(genes))
        activities.sort(key=lambda r: abs(r["activity"]), reverse=True)
        return {
            "status": "success",
            "data": {
                "n_genes": int(len(genes)),
                "n_sources_tested": len(activities),
                "activities": activities,
            },
            "metadata": {
                "method": "decoupleR ULM (univariate linear model)",
                "min_targets": min_targets,
                "note": (
                    "activity = t-value of the slope regressing the gene statistic "
                    "on the source's target weights. Positive = source active "
                    "(its positive targets are up); p is two-sided from "
                    "Student's t on (number of genes - 2) degrees of freedom."
                ),
            },
        }

    # ------------------------------------------------------------- ulm math
    @staticmethod
    def _ulm(y: np.ndarray, sources: Dict[str, Dict[int, float]], n_genes: int):
        """Univariate linear regression of y on each source's weight vector."""
        n = n_genes
        ybar = float(y.mean())
        syy = float(np.sum((y - ybar) ** 2))
        out = []
        for s, tw in sources.items():
            x = np.zeros(n)
            for gi, w in tw.items():
                x[gi] = w
            xbar = x.mean()
            sxx = float(np.sum((x - xbar) ** 2))
            if sxx <= 0:
                continue
            sxy = float(np.sum((x - xbar) * (y - ybar)))
            b1 = sxy / sxx
            rss = max(syy - b1 * sxy, 0.0)
            se = math.sqrt((rss / (n - 2)) / sxx) if n > 2 and sxx > 0 else 0.0
            t = b1 / se if se > 0 else 0.0
            out.append(
                {
                    "source": s,
                    "n_targets": int(len(tw)),
                    "activity": float(t),
                    "p_value": float(_t_p(np.array([t]), n - 2)[0]),
                }
            )
        return out

    # -------------------------------------------------------------- inputs
    def _parse_stats(self, args: Dict[str, Any]):
        gs = args.get("gene_stats")
        if isinstance(gs, dict) and gs:
            genes = [str(k) for k in gs]
            try:
                y = np.asarray([float(v) for v in gs.values()], dtype=float)
            except (TypeError, ValueError):
                return self._err("gene_stats values must be numbers.")
        elif args.get("genes") and args.get("stats"):
            genes = [str(g) for g in args["genes"]]
            try:
                y = np.asarray([float(v) for v in args["stats"]], dtype=float)
            except (TypeError, ValueError):
                return self._err("stats must be numbers.")
            if len(genes) != len(y):
                return self._err("genes and stats must have the same length.")
        else:
            return self._err(
                "Provide gene_stats ({gene: statistic}) or genes + stats lists."
            )
        if len(genes) < 10:
            return self._err("At least 10 genes are required.")
        return genes, y

    @staticmethod
    def _err(message: str) -> Dict[str, Any]:
        return {"status": "error", "error": message, "source": "DecouplerULMTool"}
