"""
Statistical Power / Sample-Size Calculator Tool

Power and required sample size for the common comparisons: two independent
means, two independent proportions, one mean vs a reference, one proportion vs
a reference, a correlation coefficient, and a log-rank survival comparison
(Schoenfeld). Each operation solves for whichever of power or sample size the
caller leaves out, from an effect size the CALLER supplies (a mean difference
and SD, two proportions, a hazard ratio, ...). No variance model of our own is
assumed, so every result is a function of the caller's numbers and the normal
distribution.

No external API calls. Pure Python with stdlib math only.
"""

import math
from typing import Any, Dict

from .base_tool import BaseTool
from .tool_registry import register_tool


def _norm_cdf(x: float) -> float:
    """Standard-normal CDF via the error function."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Standard-normal inverse CDF (Acklam), accurate to ~1e-9 on (0, 1)."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0, 1)")
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
        )
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
        )
    q = math.sqrt(-2 * math.log(1 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
    )


@register_tool("PowerAnalysisTool")
class PowerAnalysisTool(BaseTool):
    """Power and sample-size calculator: two/one means, two/one proportions, correlation, survival (log-rank)."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}
        handlers = {
            "two_means": self._two_means,
            "two_proportions": self._two_proportions,
            "one_mean": self._one_mean,
            "one_proportion": self._one_proportion,
            "correlation": self._correlation,
            "survival": self._survival,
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
    # Shared argument handling
    # ------------------------------------------------------------------

    def _common(self, arguments):
        """Validate alpha, sides and the solve-for target; return (alpha, sides, z_alpha, mode, n, power) or an error dict."""
        alpha = arguments.get("alpha", 0.05)
        sides = arguments.get("sides", 2)
        n = arguments.get("n")
        power = arguments.get("power")
        if sides not in (1, 2):
            return {"status": "error", "error": "sides must be 1 or 2."}
        try:
            alpha = float(alpha)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": f"alpha must be a number (got {alpha!r}).",
            }
        if not 0.0 < alpha < 1.0:
            return {
                "status": "error",
                "error": f"alpha must be in (0, 1) (got {alpha:g}).",
            }
        if (n is None) == (power is None):
            return {
                "status": "error",
                "error": "Provide exactly one of n (to compute power) or power (to compute the required sample size).",
            }
        if power is not None:
            try:
                power = float(power)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"power must be a number (got {power!r}).",
                }
            if not 0.0 < power < 1.0:
                return {
                    "status": "error",
                    "error": f"power must be in (0, 1) (got {power:g}).",
                }
            mode = "n"
        else:
            try:
                n = float(n)
            except (TypeError, ValueError):
                return {"status": "error", "error": f"n must be a number (got {n!r})."}
            if n <= 0:
                return {"status": "error", "error": f"n must be > 0 (got {n:g})."}
            mode = "power"
        z_alpha = _norm_ppf(1.0 - alpha / sides)
        return (alpha, sides, z_alpha, mode, n, power)

    @staticmethod
    def _num(arguments, name):
        val = arguments.get(name)
        if val is None:
            return None, {
                "status": "error",
                "error": f"Missing required parameter: {name}",
            }
        try:
            return float(val), None
        except (TypeError, ValueError):
            return None, {
                "status": "error",
                "error": f"{name} must be a number (got {val!r}).",
            }

    def _finish_per_group(self, mode, z_alpha, n, power, root_n_coeff, extra):
        """Solve power<->n for a test whose non-centrality is sqrt-linear in n per group.

        root_n_coeff is the factor m such that the test statistic's mean is
        m * sqrt(n) - z_alpha (standardized), i.e. required n = ((z_alpha+z_beta)/m)^2.
        """
        if mode == "power":
            z_beta = root_n_coeff * math.sqrt(n) - z_alpha
            data = {"power": round(_norm_cdf(z_beta), 6), "n_per_group": n}
        else:
            z_beta = _norm_ppf(power)
            n_req = ((z_alpha + z_beta) / root_n_coeff) ** 2
            data = {
                "n_per_group": math.ceil(n_req),
                "n_per_group_exact": round(n_req, 4),
            }
        data.update(extra)
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Two independent means (1:1 allocation)
    # ------------------------------------------------------------------

    def _two_means(self, arguments):
        d = arguments.get("effect_size")
        if d is None:
            delta, err = self._num(arguments, "mean_difference")
            if err:
                return err
            sd, err = self._num(arguments, "sd")
            if err:
                return err
            if sd <= 0:
                return {"status": "error", "error": "sd must be > 0."}
            d = delta / sd
        else:
            try:
                d = float(d)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"effect_size must be a number (got {d!r}).",
                }
        if d == 0:
            return {
                "status": "error",
                "error": "effect_size (or mean_difference) must be non-zero.",
            }

        common = self._common(arguments)
        if isinstance(common, dict):
            return common
        _, _, z_alpha, mode, n, power = common
        # Two-sample: statistic mean = |d| * sqrt(n/2) per group.
        coeff = abs(d) / math.sqrt(2.0)
        extra = {
            "test": "two independent means (1:1 allocation)",
            "effect_size_d": round(d, 6),
            "notes": [
                "Large-sample normal (z) approximation; the exact two-sample t-test needs about one more subject per group.",
            ],
        }
        if mode == "n":
            out = self._finish_per_group(mode, z_alpha, n, power, coeff, extra)
            data = out["data"]
            data["n_total"] = data["n_per_group"] * 2
        else:
            out = self._finish_per_group(mode, z_alpha, n, power, coeff, extra)
            out["data"]["n_total"] = n * 2
        return out

    # ------------------------------------------------------------------
    # One mean vs a reference value
    # ------------------------------------------------------------------

    def _one_mean(self, arguments):
        d = arguments.get("effect_size")
        if d is None:
            delta, err = self._num(arguments, "mean_difference")
            if err:
                return err
            sd, err = self._num(arguments, "sd")
            if err:
                return err
            if sd <= 0:
                return {"status": "error", "error": "sd must be > 0."}
            d = delta / sd
        else:
            try:
                d = float(d)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"effect_size must be a number (got {d!r}).",
                }
        if d == 0:
            return {
                "status": "error",
                "error": "effect_size (or mean_difference) must be non-zero.",
            }

        common = self._common(arguments)
        if isinstance(common, dict):
            return common
        _, _, z_alpha, mode, n, power = common
        coeff = abs(d)
        out = self._finish_per_group(
            mode,
            z_alpha,
            n,
            power,
            coeff,
            {
                "test": "one mean vs a reference",
                "effect_size_d": round(d, 6),
                "notes": [
                    "Large-sample normal (z) approximation; the exact one-sample t-test needs about one or two more subjects.",
                ],
            },
        )
        # Relabel per-group fields as the single-sample n.
        data = out["data"]
        if "n_per_group" in data:
            data["n"] = data.pop("n_per_group")
        if "n_per_group_exact" in data:
            data["n_exact"] = data.pop("n_per_group_exact")
        return out

    # ------------------------------------------------------------------
    # Two independent proportions (1:1 allocation)
    # ------------------------------------------------------------------

    def _two_proportions(self, arguments):
        p1, err = self._num(arguments, "p1")
        if err:
            return err
        p2, err = self._num(arguments, "p2")
        if err:
            return err
        for name, p in [("p1", p1), ("p2", p2)]:
            if not 0.0 <= p <= 1.0:
                return {
                    "status": "error",
                    "error": f"{name} must be in [0, 1] (got {p:g}).",
                }
        if p1 == p2:
            return {"status": "error", "error": "p1 and p2 must differ."}

        common = self._common(arguments)
        if isinstance(common, dict):
            return common
        _, _, z_alpha, mode, n, power = common
        pbar = (p1 + p2) / 2.0
        s_pooled = math.sqrt(2.0 * pbar * (1.0 - pbar))
        s_alt = math.sqrt(p1 * (1.0 - p1) + p2 * (1.0 - p2))
        diff = abs(p1 - p2)
        extra = {
            "test": "two independent proportions (1:1 allocation)",
            "p1": p1,
            "p2": p2,
        }
        if mode == "power":
            z_beta = (math.sqrt(n) * diff - z_alpha * s_pooled) / s_alt
            data = {
                "power": round(_norm_cdf(z_beta), 6),
                "n_per_group": n,
                "n_total": n * 2,
            }
        else:
            z_beta = _norm_ppf(power)
            n_req = (z_alpha * s_pooled + z_beta * s_alt) ** 2 / diff**2
            data = {
                "n_per_group": math.ceil(n_req),
                "n_per_group_exact": round(n_req, 4),
                "n_total": math.ceil(n_req) * 2,
            }
        data.update(extra)
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # One proportion vs a reference value
    # ------------------------------------------------------------------

    def _one_proportion(self, arguments):
        p0, err = self._num(arguments, "p0")
        if err:
            return err
        p1, err = self._num(arguments, "p1")
        if err:
            return err
        for name, p in [("p0", p0), ("p1", p1)]:
            if not 0.0 <= p <= 1.0:
                return {
                    "status": "error",
                    "error": f"{name} must be in [0, 1] (got {p:g}).",
                }
        if p0 == p1:
            return {"status": "error", "error": "p0 and p1 must differ."}

        common = self._common(arguments)
        if isinstance(common, dict):
            return common
        _, _, z_alpha, mode, n, power = common
        s0 = math.sqrt(p0 * (1.0 - p0))
        s1 = math.sqrt(p1 * (1.0 - p1))
        diff = abs(p1 - p0)
        extra = {"test": "one proportion vs a reference", "p0": p0, "p1": p1}
        if mode == "power":
            z_beta = (
                (math.sqrt(n) * diff - z_alpha * s0) / s1 if s1 > 0 else float("inf")
            )
            data = {"power": round(_norm_cdf(z_beta), 6), "n": n}
        else:
            z_beta = _norm_ppf(power)
            n_req = (z_alpha * s0 + z_beta * s1) ** 2 / diff**2
            data = {"n": math.ceil(n_req), "n_exact": round(n_req, 4)}
        data.update(extra)
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Correlation coefficient (test rho != 0, Fisher z)
    # ------------------------------------------------------------------

    def _correlation(self, arguments):
        r, err = self._num(arguments, "r")
        if err:
            return err
        if not -1.0 < r < 1.0:
            return {"status": "error", "error": f"r must be in (-1, 1) (got {r:g})."}
        if r == 0:
            return {"status": "error", "error": "r must be non-zero."}

        common = self._common(arguments)
        if isinstance(common, dict):
            return common
        _, _, z_alpha, mode, n, power = common
        zr = 0.5 * math.log((1.0 + r) / (1.0 - r))  # Fisher transform
        extra = {"test": "correlation (Fisher z, H0: rho = 0)", "r": r}
        if mode == "power":
            if n <= 3:
                return {
                    "status": "error",
                    "error": "n must be > 3 for a correlation test.",
                }
            z_beta = abs(zr) * math.sqrt(n - 3.0) - z_alpha
            data = {"power": round(_norm_cdf(z_beta), 6), "n": n}
        else:
            z_beta = _norm_ppf(power)
            n_req = ((z_alpha + z_beta) / abs(zr)) ** 2 + 3.0
            data = {"n": math.ceil(n_req), "n_exact": round(n_req, 4)}
        data.update(extra)
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Survival: log-rank test, Schoenfeld number of events
    # ------------------------------------------------------------------

    def _survival(self, arguments):
        hr, err = self._num(arguments, "hazard_ratio")
        if err:
            return err
        if hr <= 0 or hr == 1.0:
            return {"status": "error", "error": "hazard_ratio must be > 0 and != 1."}
        alloc = arguments.get("allocation_proportion", 0.5)
        try:
            alloc = float(alloc)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": f"allocation_proportion must be a number (got {alloc!r}).",
            }
        if not 0.0 < alloc < 1.0:
            return {
                "status": "error",
                "error": "allocation_proportion must be in (0, 1).",
            }

        # Here n carries the number of events (events drive a log-rank test).
        events = arguments.get("events")
        power = arguments.get("power")
        alpha = arguments.get("alpha", 0.05)
        sides = arguments.get("sides", 2)
        if sides not in (1, 2):
            return {"status": "error", "error": "sides must be 1 or 2."}
        try:
            alpha = float(alpha)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": f"alpha must be a number (got {alpha!r}).",
            }
        if not 0.0 < alpha < 1.0:
            return {
                "status": "error",
                "error": f"alpha must be in (0, 1) (got {alpha:g}).",
            }
        if (events is None) == (power is None):
            return {
                "status": "error",
                "error": "Provide exactly one of events (to compute power) or power (to compute the required number of events).",
            }
        z_alpha = _norm_ppf(1.0 - alpha / sides)
        ln_hr = math.log(hr)
        var_factor = alloc * (1.0 - alloc)  # 0.25 at 1:1
        extra = {
            "test": "log-rank (Schoenfeld)",
            "hazard_ratio": hr,
            "allocation_proportion": alloc,
        }
        if power is None:
            try:
                events = float(events)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"events must be a number (got {events!r}).",
                }
            if events <= 0:
                return {"status": "error", "error": "events must be > 0."}
            z_beta = math.sqrt(events * var_factor) * abs(ln_hr) - z_alpha
            data = {"power": round(_norm_cdf(z_beta), 6), "events": events}
        else:
            try:
                power = float(power)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"power must be a number (got {power!r}).",
                }
            if not 0.0 < power < 1.0:
                return {
                    "status": "error",
                    "error": f"power must be in (0, 1) (got {power:g}).",
                }
            z_beta = _norm_ppf(power)
            e_req = (z_alpha + z_beta) ** 2 / (var_factor * ln_hr**2)
            data = {"events": math.ceil(e_req), "events_exact": round(e_req, 4)}
            event_prob = arguments.get("event_probability")
            if event_prob is not None:
                try:
                    event_prob = float(event_prob)
                except (TypeError, ValueError):
                    return {
                        "status": "error",
                        "error": f"event_probability must be a number (got {event_prob!r}).",
                    }
                if not 0.0 < event_prob <= 1.0:
                    return {
                        "status": "error",
                        "error": "event_probability must be in (0, 1].",
                    }
                data["n_total"] = math.ceil(math.ceil(e_req) / event_prob)
                data["event_probability"] = event_prob
        data.update(extra)
        data["notes"] = [
            "A log-rank test is driven by the number of events, not the number enrolled.",
            "Give event_probability (expected fraction who have the event) to convert required events to a total sample size.",
        ]
        return {"status": "success", "data": data}
