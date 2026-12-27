"""
Community / Ecological Diversity Analysis Tool

Alpha diversity (within one sample), beta diversity (between samples) and
Hurlbert rarefaction, computed in closed form from a caller-supplied vector of
abundances or counts. These are the standard measures used across community
ecology, microbiome / metagenomics (16S, shotgun), and immune-repertoire
clonality (TCR/BCR): Shannon, the Simpson family, Pielou evenness, Chao1 and
ACE richness estimators, Fisher's alpha, Hill numbers, Good's coverage;
Bray-Curtis, Jaccard, Sorensen, Morisita-Horn, Canberra, Euclidean and
Whittaker dissimilarity; and expected species richness at a rarefied depth.

Every result is a deterministic function of the caller's own counts and
textbook mathematics - no reference community, no distribution, and no model of
ours is assumed. No external API calls; stdlib math only.
"""

import math
from typing import Any, Dict, List, Optional, Tuple

from .base_tool import BaseTool
from .tool_registry import register_tool


def _lcomb(n: int, k: int) -> float:
    """Natural log of C(n, k); -inf when the combination is zero."""
    if k < 0 or k > n:
        return float("-inf")
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _is_integer_counts(counts: List[float]) -> bool:
    """True when every value is a (near-)integer, so count-based estimators apply."""
    return all(abs(c - round(c)) < 1e-9 for c in counts)


@register_tool("DiversityAnalysisTool")
class DiversityAnalysisTool(BaseTool):
    """Alpha/beta community diversity and rarefaction from caller-supplied abundance data."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}
        handlers = {
            "alpha": self._alpha,
            "beta": self._beta,
            "rarefaction": self._rarefaction,
        }
        handler = handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
                "available_operations": list(handlers.keys()),
            }
        try:
            return handler(arguments)
        except Exception as e:  # errors are values, never raised
            return {"status": "error", "error": f"Calculation failed: {e}"}

    # ------------------------------------------------------------------
    # Input parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _as_counts(
        arguments: Dict[str, Any], key: str
    ) -> Tuple[Optional[List[float]], Optional[Dict[str, Any]]]:
        """Parse a non-negative abundance vector; return (counts, error_dict)."""
        raw = arguments.get(key)
        if raw is None:
            return None, {"status": "error", "error": f"Missing required parameter: {key}"}
        if not isinstance(raw, (list, tuple)) or len(raw) == 0:
            return None, {
                "status": "error",
                "error": f"{key} must be a non-empty list of abundances.",
            }
        out: List[float] = []
        for i, v in enumerate(raw):
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None, {
                    "status": "error",
                    "error": f"{key}[{i}] is not a number (got {v!r}).",
                }
            if f < 0 or math.isnan(f) or math.isinf(f):
                return None, {
                    "status": "error",
                    "error": f"{key}[{i}] must be a finite non-negative number (got {f}).",
                }
            out.append(f)
        if sum(out) <= 0:
            return None, {
                "status": "error",
                "error": f"{key} must contain at least one positive abundance.",
            }
        return out, None

    @staticmethod
    def _log_base(base: Any) -> Tuple[Optional[float], Optional[str]]:
        """Return (ln(base), label) for the Shannon logarithm base; default natural log."""
        if base is None or base == "e":
            return 1.0, "nats"
        try:
            b = float(base)
        except (TypeError, ValueError):
            return None, None
        if b <= 1:
            return None, None
        label = {2.0: "bits", 10.0: "decits"}.get(b, f"log{b:g}")
        return math.log(b), label

    # ------------------------------------------------------------------
    # Alpha diversity (one sample)
    # ------------------------------------------------------------------

    def _alpha(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        counts, err = self._as_counts(arguments, "counts")
        if err:
            return err
        ln_base, base_label = self._log_base(arguments.get("base"))
        if ln_base is None:
            return {
                "status": "error",
                "error": "base must be 'e', or a number > 1 (e.g. 2 or 10).",
            }

        present = [c for c in counts if c > 0]
        s_obs = len(present)
        n_total = sum(present)
        props = [c / n_total for c in present]

        # Shannon and the Simpson family (defined for any non-negative abundances).
        shannon_nats = -sum(p * math.log(p) for p in props)
        shannon = shannon_nats / ln_base
        simpson_d = sum(p * p for p in props)  # dominance, Sum p_i^2
        gini_simpson = 1.0 - simpson_d
        inverse_simpson = (1.0 / simpson_d) if simpson_d > 0 else None
        pielou = (shannon_nats / math.log(s_obs)) if s_obs > 1 else None

        # Hill numbers (effective number of species).
        hill_q0 = float(s_obs)
        hill_q1 = math.exp(shannon_nats)
        hill_q2 = inverse_simpson

        data: Dict[str, Any] = {
            "observed_species": s_obs,
            "individuals": round(n_total, 6),
            "shannon": round(shannon, 6),
            "shannon_units": base_label,
            "simpson_index": round(simpson_d, 6),
            "gini_simpson": round(gini_simpson, 6),
            "inverse_simpson": round(inverse_simpson, 6)
            if inverse_simpson is not None
            else None,
            "pielou_evenness": round(pielou, 6) if pielou is not None else None,
            "hill_q0": round(hill_q0, 6),
            "hill_q1": round(hill_q1, 6),
            "hill_q2": round(hill_q2, 6) if hill_q2 is not None else None,
        }

        # Count-based richness estimators need integer individual counts.
        if _is_integer_counts(present):
            ints = [int(round(c)) for c in present]
            n_int = sum(ints)
            f1 = sum(1 for c in ints if c == 1)
            f2 = sum(1 for c in ints if c == 2)
            data["singletons"] = f1
            data["doubletons"] = f2
            data["goods_coverage"] = round(1.0 - f1 / n_int, 6) if n_int > 0 else None

            # Chao1 (classic, with the F2 == 0 fallback) and the bias-corrected form.
            if f2 > 0:
                chao1 = s_obs + (f1 * f1) / (2.0 * f2)
            else:
                chao1 = s_obs + f1 * (f1 - 1) / 2.0
            data["chao1"] = round(chao1, 6)
            data["chao1_bias_corrected"] = round(
                s_obs + f1 * (f1 - 1) / (2.0 * (f2 + 1)), 6
            )

            data["ace"] = self._ace(ints)
            data["fisher_alpha"] = self._fisher_alpha(s_obs, n_int)
        else:
            # Relative/fractional abundances: estimators that count singletons
            # are undefined, and we say so rather than guess.
            for k in (
                "singletons",
                "doubletons",
                "goods_coverage",
                "chao1",
                "chao1_bias_corrected",
                "ace",
                "fisher_alpha",
            ):
                data[k] = None
            data["note"] = (
                "counts are not integers; Chao1/ACE/Fisher-alpha/Good's coverage "
                "need integer individual counts and were not computed."
            )

        return {"status": "success", "data": data}

    @staticmethod
    def _ace(ints: List[int], rare_cutoff: int = 10) -> Optional[float]:
        """Abundance-based Coverage Estimator of richness."""
        rare = [c for c in ints if c <= rare_cutoff]
        s_abund = sum(1 for c in ints if c > rare_cutoff)
        s_rare = len(rare)
        n_rare = sum(rare)
        f1 = sum(1 for c in rare if c == 1)
        if n_rare == 0 or f1 == n_rare:
            return None  # C_ace would be 0: estimator undefined
        c_ace = 1.0 - f1 / n_rare
        sum_ii1 = sum(i * (i - 1) * sum(1 for c in rare if c == i) for i in range(1, rare_cutoff + 1))
        gamma2 = (s_rare / c_ace) * sum_ii1 / (n_rare * (n_rare - 1)) - 1.0
        gamma2 = max(gamma2, 0.0)
        s_ace = s_abund + s_rare / c_ace + (f1 / c_ace) * gamma2
        return round(s_ace, 6)

    @staticmethod
    def _fisher_alpha(s_obs: int, n_total: int) -> Optional[float]:
        """Solve S = alpha * ln(1 + N/alpha) for Fisher's alpha by bisection."""
        if s_obs <= 1 or n_total <= s_obs:
            return None

        def f(a: float) -> float:
            return a * math.log1p(n_total / a) - s_obs

        lo, hi = 1e-9, 1.0
        # f is increasing in alpha; bracket the root.
        while f(hi) < 0 and hi < 1e12:
            hi *= 2.0
        if f(hi) < 0:
            return None
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if f(mid) > 0:
                hi = mid
            else:
                lo = mid
        return round(0.5 * (lo + hi), 6)

    # ------------------------------------------------------------------
    # Beta diversity (between samples)
    # ------------------------------------------------------------------

    _METRICS = (
        "bray_curtis",
        "jaccard",
        "sorensen",
        "morisita_horn",
        "canberra",
        "euclidean",
        "whittaker",
    )

    def _beta(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        matrix = arguments.get("matrix")
        if matrix is not None:
            return self._beta_matrix(arguments, matrix)

        x, err = self._as_counts(arguments, "sample1")
        if err:
            return err
        y, err = self._as_counts(arguments, "sample2")
        if err:
            return err
        if len(x) != len(y):
            return {
                "status": "error",
                "error": f"sample1 and sample2 must be the same length "
                f"({len(x)} vs {len(y)}); align them to a common species list first.",
            }
        dis = {m: round(self._pair(m, x, y), 6) for m in self._METRICS}
        return {
            "status": "success",
            "data": {
                "dissimilarities": dis,
                "note": "Each value is a distance in [0, 1] except canberra, euclidean and whittaker, which are unbounded.",
            },
        }

    def _beta_matrix(self, arguments: Dict[str, Any], matrix: Any) -> Dict[str, Any]:
        metric = arguments.get("metric", "bray_curtis")
        if metric not in self._METRICS:
            return {
                "status": "error",
                "error": f"Unknown metric {metric!r}. Choose one of: {', '.join(self._METRICS)}.",
            }
        if not isinstance(matrix, (list, tuple)) or len(matrix) < 2:
            return {
                "status": "error",
                "error": "matrix must be a list of at least two sample abundance vectors.",
            }
        samples: List[List[float]] = []
        width = None
        for i, row in enumerate(matrix):
            vec, err = self._as_counts({"_": row}, "_")
            if err:
                return {"status": "error", "error": f"matrix[{i}]: {err['error']}"}
            if width is None:
                width = len(vec)
            elif len(vec) != width:
                return {
                    "status": "error",
                    "error": f"matrix rows must be equal length; row {i} has {len(vec)}, expected {width}.",
                }
            samples.append(vec)
        n = len(samples)
        labels = arguments.get("labels") or [f"sample{i + 1}" for i in range(n)]
        if len(labels) != n:
            return {
                "status": "error",
                "error": f"labels length ({len(labels)}) must match the number of samples ({n}).",
            }
        dm = [[0.0] * n for _ in range(n)]
        for i in range(n):
            for j in range(i + 1, n):
                d = round(self._pair(metric, samples[i], samples[j]), 6)
                dm[i][j] = dm[j][i] = d
        return {
            "status": "success",
            "data": {"metric": metric, "labels": list(labels), "distance_matrix": dm},
        }

    @classmethod
    def _pair(cls, metric: str, x: List[float], y: List[float]) -> float:
        if metric == "bray_curtis":
            denom = sum(x) + sum(y)
            return sum(abs(a - b) for a, b in zip(x, y)) / denom if denom > 0 else 0.0
        if metric == "euclidean":
            return math.sqrt(sum((a - b) ** 2 for a, b in zip(x, y)))
        if metric == "canberra":
            return sum(
                abs(a - b) / (a + b) for a, b in zip(x, y) if (a + b) > 0
            )
        if metric in ("jaccard", "sorensen", "whittaker"):
            a_set = {i for i, v in enumerate(x) if v > 0}
            b_set = {i for i, v in enumerate(y) if v > 0}
            inter = len(a_set & b_set)
            if metric == "jaccard":
                union = len(a_set | b_set)
                return 1.0 - inter / union if union > 0 else 0.0
            if metric == "sorensen":
                tot = len(a_set) + len(b_set)
                return 1.0 - 2.0 * inter / tot if tot > 0 else 0.0
            # whittaker: S_total / mean_richness - 1
            s_total = len(a_set | b_set)
            mean_rich = (len(a_set) + len(b_set)) / 2.0
            return (s_total / mean_rich - 1.0) if mean_rich > 0 else 0.0
        if metric == "morisita_horn":
            xs, ys = sum(x), sum(y)
            if xs <= 0 or ys <= 0:
                return 0.0
            num = 2.0 * sum(a * b for a, b in zip(x, y))
            dx = sum(a * a for a in x) / (xs * xs)
            dy = sum(b * b for b in y) / (ys * ys)
            denom = (dx + dy) * xs * ys
            return 1.0 - num / denom if denom > 0 else 0.0
        raise ValueError(f"unhandled metric {metric}")

    # ------------------------------------------------------------------
    # Rarefaction (Hurlbert's expected species richness)
    # ------------------------------------------------------------------

    def _rarefaction(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        counts, err = self._as_counts(arguments, "counts")
        if err:
            return err
        if not _is_integer_counts(counts):
            return {
                "status": "error",
                "error": "rarefaction needs integer individual counts.",
            }
        ints = [int(round(c)) for c in counts if c > 0]
        n_total = sum(ints)

        depths_arg = arguments.get("depths")
        if depths_arg is not None:
            if not isinstance(depths_arg, (list, tuple)) or len(depths_arg) == 0:
                return {
                    "status": "error",
                    "error": "depths must be a non-empty list of subsample sizes.",
                }
            depths = depths_arg
        else:
            depth = arguments.get("depth")
            if depth is None:
                return {
                    "status": "error",
                    "error": "Provide depth (a single subsample size) or depths (a list).",
                }
            depths = [depth]

        curve = []
        for d in depths:
            try:
                nd = int(d)
            except (TypeError, ValueError):
                return {"status": "error", "error": f"depth {d!r} is not an integer."}
            if nd < 0:
                return {"status": "error", "error": "depth must be >= 0."}
            if nd > n_total:
                curve.append(
                    {"depth": nd, "expected_species": None, "note": "depth exceeds total individuals"}
                )
                continue
            curve.append(
                {"depth": nd, "expected_species": round(self._hurlbert(ints, n_total, nd), 6)}
            )

        data: Dict[str, Any] = {
            "observed_species": len(ints),
            "individuals": n_total,
            "rarefaction": curve,
        }
        if depths_arg is None:
            data["expected_species"] = curve[0].get("expected_species")
        return {"status": "success", "data": data}

    @staticmethod
    def _hurlbert(ints: List[int], n_total: int, n_sub: int) -> float:
        """E[S_n] = sum_i (1 - C(N - N_i, n) / C(N, n)); exact, no subsampling."""
        if n_sub == 0:
            return 0.0
        log_cn = _lcomb(n_total, n_sub)
        expected = 0.0
        for ni in ints:
            if n_total - ni < n_sub:
                expected += 1.0  # this species is certain to appear
            else:
                expected += 1.0 - math.exp(_lcomb(n_total - ni, n_sub) - log_cn)
        return expected
