"""
Health-Economics / Cost-Effectiveness Analysis Tool

The standard calculations of a cost-effectiveness analysis (CEA), computed in
closed form from caller-supplied costs and health effects (e.g. QALYs):

- icer:        the cost-effectiveness efficiency frontier across competing
               strategies - incremental cost-effectiveness ratios, strong and
               extended dominance, and the optimal strategy at a willingness-
               to-pay threshold.
- net_benefit: net monetary benefit (NMB) and net health benefit (NHB) at a
               threshold, and the incremental decision versus a comparator.
- discount:    present value of a stream of future costs or effects.
- markov_trace: a cohort Markov model's total discounted cost and QALYs from a
               caller-supplied transition matrix, state costs and utilities.

Every number is a function of the caller's own inputs and textbook arithmetic.
The model (strategies, transition probabilities, threshold, discount rate,
time horizon) is supplied by the caller, never assumed by us. No external API
calls; stdlib only.
"""

from typing import Any, Dict, List, Optional, Tuple

from .base_tool import BaseTool
from .tool_registry import register_tool


@register_tool("HealthEconomicsTool")
class HealthEconomicsTool(BaseTool):
    """Cost-effectiveness analysis: ICER frontier, net benefit, discounting, Markov cohort trace."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}
        handlers = {
            "icer": self._icer,
            "net_benefit": self._net_benefit,
            "discount": self._discount,
            "markov_trace": self._markov_trace,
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
    # Parsing helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _num(arguments, name) -> Tuple[Optional[float], Optional[Dict[str, Any]]]:
        v = arguments.get(name)
        if v is None:
            return None, {"status": "error", "error": f"Missing required parameter: {name}"}
        try:
            return float(v), None
        except (TypeError, ValueError):
            return None, {"status": "error", "error": f"{name} must be a number (got {v!r})."}

    @staticmethod
    def _vec(arguments, name) -> Tuple[Optional[List[float]], Optional[Dict[str, Any]]]:
        raw = arguments.get(name)
        if raw is None:
            return None, {"status": "error", "error": f"Missing required parameter: {name}"}
        if not isinstance(raw, (list, tuple)) or len(raw) == 0:
            return None, {"status": "error", "error": f"{name} must be a non-empty list of numbers."}
        out = []
        for i, v in enumerate(raw):
            try:
                out.append(float(v))
            except (TypeError, ValueError):
                return None, {"status": "error", "error": f"{name}[{i}] is not a number (got {v!r})."}
        return out, None

    # ------------------------------------------------------------------
    # ICER frontier
    # ------------------------------------------------------------------

    def _icer(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        strategies = arguments.get("strategies")
        if not isinstance(strategies, (list, tuple)) or len(strategies) == 0:
            return {
                "status": "error",
                "error": "strategies must be a non-empty list of {name, cost, effect}.",
            }
        strat = []
        for i, s in enumerate(strategies):
            if not isinstance(s, dict):
                return {"status": "error", "error": f"strategies[{i}] must be an object."}
            try:
                cost = float(s["cost"])
                effect = float(s["effect"])
            except (KeyError, TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"strategies[{i}] needs numeric 'cost' and 'effect'.",
                }
            strat.append({"name": s.get("name", f"strategy{i + 1}"), "cost": cost, "effect": effect})

        # 1) Strong (simple) dominance: another strategy costs no more and is no
        #    less effective, and is strictly better on at least one axis.
        status = {s["name"]: "frontier" for s in strat}
        for a in strat:
            for b in strat:
                if a is b:
                    continue
                if (
                    b["cost"] <= a["cost"]
                    and b["effect"] >= a["effect"]
                    and (b["cost"] < a["cost"] or b["effect"] > a["effect"])
                ):
                    status[a["name"]] = "dominated"
                    break

        # Deduplicate identical (cost, effect) survivors, keep the first name.
        survivors = [s for s in strat if status[s["name"]] == "frontier"]
        seen = {}
        uniq = []
        for s in survivors:
            key = (round(s["cost"], 9), round(s["effect"], 9))
            if key in seen:
                status[s["name"]] = "dominated"
                continue
            seen[key] = s["name"]
            uniq.append(s)

        # 2) Extended dominance: on the cost-sorted set, remove any strategy
        #    whose ICER is larger than the ICER of the strategy above it.
        frontier = sorted(uniq, key=lambda s: (s["cost"], s["effect"]))
        changed = True
        while changed and len(frontier) >= 3:
            changed = False
            icers = [None]
            for k in range(1, len(frontier)):
                de = frontier[k]["effect"] - frontier[k - 1]["effect"]
                dc = frontier[k]["cost"] - frontier[k - 1]["cost"]
                icers.append(dc / de if de != 0 else float("inf"))
            for k in range(2, len(frontier)):
                if icers[k] < icers[k - 1]:
                    status[frontier[k - 1]["name"]] = "extended_dominated"
                    del frontier[k - 1]
                    changed = True
                    break

        # Final ICERs along the frontier (vs the next-cheaper frontier option).
        results = []
        for k, s in enumerate(frontier):
            if k == 0:
                icer = None
            else:
                de = s["effect"] - frontier[k - 1]["effect"]
                dc = s["cost"] - frontier[k - 1]["cost"]
                icer = round(dc / de, 4) if de != 0 else None
            results.append(
                {
                    "name": s["name"],
                    "cost": s["cost"],
                    "effect": s["effect"],
                    "icer_vs_previous_frontier": icer,
                }
            )

        data: Dict[str, Any] = {
            "frontier": results,
            "dominated": [n for n, st in status.items() if st == "dominated"],
            "extended_dominated": [n for n, st in status.items() if st == "extended_dominated"],
        }

        wtp = arguments.get("wtp")
        if wtp is not None:
            try:
                lam = float(wtp)
            except (TypeError, ValueError):
                return {"status": "error", "error": f"wtp must be a number (got {wtp!r})."}
            nmb = [
                {"name": s["name"], "nmb": round(lam * s["effect"] - s["cost"], 4)} for s in strat
            ]
            best = max(nmb, key=lambda x: x["nmb"])
            data["wtp"] = lam
            data["net_monetary_benefit"] = nmb
            data["optimal_strategy"] = best["name"]

        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Net benefit
    # ------------------------------------------------------------------

    def _net_benefit(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        cost, err = self._num(arguments, "cost")
        if err:
            return err
        effect, err = self._num(arguments, "effect")
        if err:
            return err
        lam, err = self._num(arguments, "wtp")
        if err:
            return err
        if lam <= 0:
            return {"status": "error", "error": "wtp (willingness-to-pay threshold) must be > 0."}

        data: Dict[str, Any] = {
            "nmb": round(lam * effect - cost, 4),
            "nhb": round(effect - cost / lam, 6),
            "wtp": lam,
        }

        # Optional comparator for an incremental decision.
        if arguments.get("comparator_cost") is not None or arguments.get("comparator_effect") is not None:
            c0, err = self._num(arguments, "comparator_cost")
            if err:
                return err
            e0, err = self._num(arguments, "comparator_effect")
            if err:
                return err
            dc = cost - c0
            de = effect - e0
            icer = round(dc / de, 4) if de != 0 else None
            inmb = round(lam * de - dc, 4)
            data.update(
                {
                    "incremental_cost": round(dc, 4),
                    "incremental_effect": round(de, 6),
                    "icer": icer,
                    "incremental_nmb": inmb,
                    "cost_effective_at_wtp": bool(inmb > 0),
                }
            )
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Discounting
    # ------------------------------------------------------------------

    def _discount(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        flows, err = self._vec(arguments, "cashflows")
        if err:
            return err
        rate, err = self._num(arguments, "rate")
        if err:
            return err
        if rate <= -1:
            return {"status": "error", "error": "rate must be > -1."}
        first_period = arguments.get("first_period", 0)
        try:
            t0 = int(first_period)
        except (TypeError, ValueError):
            return {"status": "error", "error": f"first_period must be an integer (got {first_period!r})."}
        if t0 not in (0, 1):
            return {"status": "error", "error": "first_period must be 0 (flow at present) or 1 (end of first period)."}

        discounted = []
        pv = 0.0
        for i, x in enumerate(flows):
            t = i + t0
            d = x / ((1.0 + rate) ** t)
            discounted.append(round(d, 6))
            pv += d
        return {
            "status": "success",
            "data": {
                "present_value": round(pv, 6),
                "discounted_flows": discounted,
                "rate": rate,
                "first_period": t0,
            },
        }

    # ------------------------------------------------------------------
    # Markov cohort trace
    # ------------------------------------------------------------------

    def _markov_trace(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        tm = arguments.get("transition_matrix")
        if not isinstance(tm, (list, tuple)) or len(tm) == 0:
            return {"status": "error", "error": "transition_matrix must be a non-empty square matrix."}
        n = len(tm)
        matrix = []
        for i, row in enumerate(tm):
            if not isinstance(row, (list, tuple)) or len(row) != n:
                return {
                    "status": "error",
                    "error": f"transition_matrix must be square; row {i} has length "
                    f"{len(row) if hasattr(row, '__len__') else '?'}, expected {n}.",
                }
            r = []
            for j, v in enumerate(row):
                try:
                    r.append(float(v))
                except (TypeError, ValueError):
                    return {"status": "error", "error": f"transition_matrix[{i}][{j}] is not a number."}
            if any(x < 0 for x in r):
                return {"status": "error", "error": f"transition_matrix row {i} has a negative probability."}
            if abs(sum(r) - 1.0) > 1e-6:
                return {
                    "status": "error",
                    "error": f"transition_matrix row {i} sums to {sum(r):g}, must sum to 1.",
                }
            matrix.append(r)

        initial, err = self._vec(arguments, "initial")
        if err:
            return err
        if len(initial) != n:
            return {"status": "error", "error": f"initial has length {len(initial)}, expected {n}."}
        tot = sum(initial)
        if tot <= 0:
            return {"status": "error", "error": "initial distribution must have a positive total."}
        dist = [x / tot for x in initial]  # normalize to a cohort of size 1

        state_costs, err = self._vec(arguments, "state_costs")
        if err:
            return err
        state_utils, err = self._vec(arguments, "state_utilities")
        if err:
            return err
        if len(state_costs) != n or len(state_utils) != n:
            return {
                "status": "error",
                "error": f"state_costs and state_utilities must both have length {n}.",
            }

        cycles = arguments.get("cycles")
        try:
            cycles = int(cycles)
        except (TypeError, ValueError):
            return {"status": "error", "error": "cycles must be a positive integer."}
        if cycles <= 0:
            return {"status": "error", "error": "cycles must be a positive integer."}

        r_cost = float(arguments.get("discount_rate_cost", arguments.get("discount_rate", 0.03)))
        r_eff = float(arguments.get("discount_rate_effect", arguments.get("discount_rate", 0.03)))
        cycle_years = float(arguments.get("cycle_length_years", 1.0))
        half_cycle = bool(arguments.get("half_cycle_correction", False))
        if r_cost <= -1 or r_eff <= -1 or cycle_years <= 0:
            return {"status": "error", "error": "discount rates must be > -1 and cycle_length_years > 0."}

        total_cost = 0.0
        total_qaly = 0.0
        trace = []
        for t in range(cycles):
            cost_t = sum(d * c for d, c in zip(dist, state_costs))
            # Utilities are per-cycle QALY weights scaled by the cycle length in years.
            qaly_t = sum(d * u for d, u in zip(dist, state_utils)) * cycle_years
            w = 0.5 if (half_cycle and (t == 0 or t == cycles - 1)) else 1.0
            time_years = t * cycle_years
            dc = cost_t * w / ((1.0 + r_cost) ** time_years)
            dq = qaly_t * w / ((1.0 + r_eff) ** time_years)
            total_cost += dc
            total_qaly += dq
            trace.append(
                {
                    "cycle": t,
                    "distribution": [round(x, 6) for x in dist],
                    "cost": round(cost_t, 6),
                    "qaly": round(qaly_t, 6),
                }
            )
            # Advance the cohort: dist_next[j] = sum_i dist[i] * P[i][j].
            dist = [sum(dist[i] * matrix[i][j] for i in range(n)) for j in range(n)]

        data: Dict[str, Any] = {
            "total_discounted_cost": round(total_cost, 4),
            "total_discounted_qaly": round(total_qaly, 6),
            "cycles": cycles,
            "discount_rate_cost": r_cost,
            "discount_rate_effect": r_eff,
            "half_cycle_correction": half_cycle,
        }
        if arguments.get("return_trace"):
            data["trace"] = trace
        return {"status": "success", "data": data}
