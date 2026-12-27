"""
Epidemiology Calculator Tool

R0/herd immunity, NNT/NNH, diagnostic test metrics, Bayesian post-test
probability, vaccine coverage threshold (screening method), years of life
lost (YLL) from deaths by age group and a caller-supplied standard, years
lived with disability (YLD), disability-adjusted life years (DALY = YLL +
YLD), potential years of life lost (PYLL) before a reference age, measures of
association from a 2x2 study table (risk ratio, odds ratio and risk difference
with confidence intervals), attributable fractions (AFe and the population
attributable fraction), and age standardization (directly standardized rates
and the indirectly standardized mortality/incidence ratio, SMR).

No external API calls. Pure Python with stdlib math only.
"""

import math
from typing import Any, Dict
from .base_tool import BaseTool
from .tool_registry import register_tool


def _sig(value: float, digits: int = 6) -> float:
    """Round a p-value to significant figures, not decimal places: round(p, 6)
    reported every p below 5e-7 as 0.0, and a 2x2 table with a large chi-square
    has one."""
    if value is None or not isinstance(value, (int, float)):
        return value
    if not math.isfinite(value) or value == 0:
        return value
    return float(f"{value:.{digits}g}")


@register_tool("EpidemiologyTool")
class EpidemiologyTool(BaseTool):
    """Epidemiology calculator: R0, NNT, diagnostic tests, Bayes, vaccine coverage, YLL, YLD, DALY, PYLL, measures of association, attributable fractions, age standardization."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        handlers = {
            "r0_herd": self._r0_herd,
            "vaccine_coverage": self._vaccine_coverage,
            "nnt": self._nnt,
            "diagnostic": self._diagnostic,
            "bayesian": self._bayesian,
            "yll": self._yll,
            "yld": self._yld,
            "daly": self._daly,
            "pyll": self._pyll,
            "association": self._association,
            "attributable": self._attributable,
            "standardize": self._standardize,
            "stratified": self._stratified,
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
        except Exception as e:
            return {"status": "error", "error": f"Calculation failed: {str(e)}"}

    def _r0_herd(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        R0 = arguments.get("R0")
        VE = arguments.get("VE", 1.0)
        coverage = arguments.get("coverage")

        if R0 is None:
            return {"status": "error", "error": "Missing required parameter: R0"}
        if R0 <= 1:
            return {"status": "error", "error": f"R0 must be > 1 (got {R0})."}
        if not 0 < VE <= 1:
            return {"status": "error", "error": f"VE must be in (0, 1] (got {VE})."}

        hc_perfect = 1.0 - 1.0 / R0
        hc_ve = hc_perfect / VE

        data = {
            "R0": R0,
            "VE": VE,
            "herd_threshold_perfect": round(hc_perfect, 6),
            "herd_threshold_ve_adjusted": round(hc_ve, 6),
        }

        if coverage is not None:
            if not 0 <= coverage <= 1:
                return {
                    "status": "error",
                    "error": f"coverage must be in [0, 1] (got {coverage}).",
                }
            Re = R0 * (1.0 - VE * coverage)
            data["coverage"] = coverage
            data["Re_at_coverage"] = round(Re, 6)
            data["epidemic_suppressed"] = Re < 1.0

        return {"status": "success", "data": data}

    def _vaccine_coverage(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        R0 = arguments.get("R0")
        PCV = arguments.get("PCV")
        PPV = arguments.get("PPV")

        for name, val in [("R0", R0), ("PCV", PCV), ("PPV", PPV)]:
            if val is None:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {name}",
                }

        if R0 <= 1:
            return {"status": "error", "error": f"R0 must be > 1 (got {R0})."}
        if not 0 < PCV < 1:
            return {
                "status": "error",
                "error": f"PCV must be in (0, 1) exclusive (got {PCV}).",
            }
        if not 0 < PPV < 1:
            return {
                "status": "error",
                "error": f"PPV must be in (0, 1) exclusive (got {PPV}).",
            }

        numerator = PCV * (1.0 - PPV)
        denominator = (1.0 - PCV) * PPV
        VE = 1.0 - numerator / denominator

        if VE <= 0:
            return {
                "status": "error",
                "error": f"Derived VE = {VE:.4f} <= 0 with PCV={PCV}, PPV={PPV}.",
            }

        Hc = 1.0 - 1.0 / R0
        Vc = Hc / VE
        Re_current = R0 * (1.0 - VE * PPV)

        return {
            "status": "success",
            "data": {
                "R0": R0,
                "PCV": PCV,
                "PPV": PPV,
                "VE": round(VE, 6),
                "herd_threshold_perfect": round(Hc, 6),
                "Vc": round(Vc, 6),
                "Re_current": round(Re_current, 6),
                "Vc_achievable": Vc <= 1.0,
            },
        }

    def _nnt(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        control_rate = arguments.get("control_rate")
        treatment_rate = arguments.get("treatment_rate")

        for name, val in [
            ("control_rate", control_rate),
            ("treatment_rate", treatment_rate),
        ]:
            if val is None:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {name}",
                }
            if not 0 <= val <= 1:
                return {
                    "status": "error",
                    "error": f"{name} must be in [0, 1] (got {val}).",
                }

        ARR = control_rate - treatment_rate
        RR = treatment_rate / control_rate if control_rate > 0 else float("nan")
        RRR = 1.0 - RR if not math.isnan(RR) else float("nan")

        odds_c = (
            control_rate / (1.0 - control_rate) if control_rate < 1 else float("inf")
        )
        odds_t = (
            treatment_rate / (1.0 - treatment_rate)
            if treatment_rate < 1
            else float("inf")
        )
        OR = odds_t / odds_c if odds_c > 0 else float("nan")

        if abs(ARR) < 1e-12:
            NNT = None
            label = "NNT"
        elif ARR > 0:
            NNT = round(1.0 / ARR, 4)
            label = "NNT"
        else:
            NNT = round(1.0 / abs(ARR), 4)
            label = "NNH"

        data = {
            "control_rate": control_rate,
            "treatment_rate": treatment_rate,
            "ARR": round(ARR, 6),
            "RR": round(RR, 6) if not math.isnan(RR) else None,
            "RRR": round(RRR, 6) if not math.isnan(RRR) else None,
            "OR": round(OR, 6) if (not math.isnan(OR) and not math.isinf(OR)) else None,
            "NNT_value": NNT,
            "NNT_label": label,
        }

        return {"status": "success", "data": data}

    def _diagnostic(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        tp = arguments.get("tp")
        fp = arguments.get("fp")
        tn = arguments.get("tn")
        fn = arguments.get("fn")

        for name, val in [("tp", tp), ("fp", fp), ("tn", tn), ("fn", fn)]:
            if val is None:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {name}",
                }
            if val < 0:
                return {"status": "error", "error": f"{name} must be >= 0 (got {val})."}

        n_pos = tp + fn
        n_neg = fp + tn
        n_total = n_pos + n_neg

        if n_pos == 0:
            return {
                "status": "error",
                "error": "No disease-positive cases (tp + fn = 0).",
            }
        if n_neg == 0:
            return {
                "status": "error",
                "error": "No disease-negative cases (fp + tn = 0).",
            }

        sensitivity = tp / n_pos
        specificity = tn / n_neg
        prevalence = n_pos / n_total
        PPV = tp / (tp + fp) if (tp + fp) > 0 else None
        NPV = tn / (tn + fn) if (tn + fn) > 0 else None
        accuracy = (tp + tn) / n_total
        LR_pos = sensitivity / (1.0 - specificity) if specificity < 1.0 else None
        LR_neg = (1.0 - sensitivity) / specificity if specificity > 0.0 else None

        return {
            "status": "success",
            "data": {
                "tp": tp,
                "fp": fp,
                "tn": tn,
                "fn": fn,
                "n_total": n_total,
                "prevalence": round(prevalence, 6),
                "sensitivity": round(sensitivity, 6),
                "specificity": round(specificity, 6),
                "PPV": round(PPV, 6) if PPV is not None else None,
                "NPV": round(NPV, 6) if NPV is not None else None,
                "accuracy": round(accuracy, 6),
                "LR_pos": round(LR_pos, 4) if LR_pos is not None else None,
                "LR_neg": round(LR_neg, 4) if LR_neg is not None else None,
            },
        }

    def _bayesian(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        prevalence = arguments.get("prevalence")
        sensitivity = arguments.get("sensitivity")
        specificity = arguments.get("specificity")
        test_result = arguments.get("test_result", "positive")

        for name, val in [
            ("prevalence", prevalence),
            ("sensitivity", sensitivity),
            ("specificity", specificity),
        ]:
            if val is None:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {name}",
                }
            if not 0 <= val <= 1:
                return {
                    "status": "error",
                    "error": f"{name} must be in [0, 1] (got {val}).",
                }

        if test_result not in ("positive", "negative"):
            return {
                "status": "error",
                "error": "test_result must be 'positive' or 'negative'.",
            }

        pre_test_odds = (
            prevalence / (1.0 - prevalence) if prevalence < 1 else float("inf")
        )

        if test_result == "positive":
            LR = (
                sensitivity / (1.0 - specificity) if specificity < 1.0 else float("inf")
            )
        else:
            LR = (
                (1.0 - sensitivity) / specificity if specificity > 0.0 else float("nan")
            )

        post_test_odds = pre_test_odds * LR
        if math.isinf(post_test_odds):
            post_test_prob = 1.0
        elif math.isnan(post_test_odds):
            post_test_prob = None
        else:
            post_test_prob = post_test_odds / (1.0 + post_test_odds)

        data = {
            "prevalence": prevalence,
            "sensitivity": sensitivity,
            "specificity": specificity,
            "test_result": test_result,
            "pre_test_odds": round(pre_test_odds, 6)
            if not math.isinf(pre_test_odds)
            else None,
            "LR": round(LR, 6) if (not math.isinf(LR) and not math.isnan(LR)) else None,
            "post_test_probability": round(post_test_prob, 6)
            if post_test_prob is not None
            else None,
        }

        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Years of life lost (YLL)
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_age_group(label: Any):
        """Read "0", "1-4", "85+" or "95 plus" into (start, end); end is None for an open group."""
        text = str(label).strip().lower().replace(" ", "")
        if text.endswith("+") or text.endswith("plus"):
            return int(text.rstrip("+").removesuffix("plus")), None
        if "-" in text:
            first, last = text.split("-", 1)
            return int(first), int(last)
        return int(text), int(text)

    @staticmethod
    def _group_label(start: int, end):
        if end is None:
            return f"{start}+"
        return str(start) if start == end else f"{start}-{end}"

    @staticmethod
    def _interpolate(points, age: float) -> float:
        """Life expectancy at an exact age, linear between the table's ages, flat beyond its ends."""
        if age <= points[0][0]:
            return points[0][1]
        if age >= points[-1][0]:
            return points[-1][1]
        for (a0, e0), (a1, e1) in zip(points, points[1:]):
            if a0 <= age <= a1:
                return e0 + (e1 - e0) * (age - a0) / (a1 - a0)
        return points[-1][1]

    def _yll(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        deaths = arguments.get("deaths")
        standard = arguments.get("standard")
        unspecified = arguments.get("unspecified_age_deaths", 0) or 0
        handling = arguments.get("unspecified_age", "redistribute")

        if not deaths:
            return {"status": "error", "error": "Missing required parameter: deaths"}
        if not standard:
            return {"status": "error", "error": "Missing required parameter: standard"}
        if handling not in ("redistribute", "exclude"):
            return {
                "status": "error",
                "error": "unspecified_age must be 'redistribute' or 'exclude'.",
            }
        if unspecified < 0:
            return {
                "status": "error",
                "error": f"unspecified_age_deaths must be >= 0 (got {unspecified}).",
            }

        groups = []
        for row in deaths:
            try:
                start, end = self._parse_age_group(row["age_group"])
                count = float(row["deaths"])
            except (KeyError, TypeError, ValueError):
                return {
                    "status": "error",
                    "error": 'Each deaths row needs "age_group" (such as "0", "1-4", '
                    f'"85+") and a numeric "deaths"; could not read {row!r}.',
                }
            if count < 0:
                return {
                    "status": "error",
                    "error": f"Deaths must be >= 0 (age group {row['age_group']}).",
                }
            groups.append((start, end, count))
        groups.sort(key=lambda g: g[0])
        for (s0, e0, _), (s1, e1, _) in zip(groups, groups[1:]):
            if e0 is None or e0 >= s1:
                return {
                    "status": "error",
                    "error": f"Age groups {self._group_label(s0, e0)} and "
                    f"{self._group_label(s1, e1)} overlap.",
                }

        # The standard is either loss per death by age group (for example the WHO
        # GHE standard loss function) or life expectancy by exact age (for example
        # a GBD reference life table).
        by_group = all("loss_per_death" in row for row in standard)
        by_age = all("life_expectancy" in row for row in standard)
        if not (by_group or by_age):
            return {
                "status": "error",
                "error": 'standard rows need either "age_group" and "loss_per_death", '
                'or "age" and "life_expectancy".',
            }
        notes = []
        try:
            if by_group:
                losses = {}
                for row in standard:
                    s, e = self._parse_age_group(row["age_group"])
                    value = float(row["loss_per_death"])
                    if value < 0:
                        return {
                            "status": "error",
                            "error": "loss_per_death must be >= 0 (age group "
                            f"{row['age_group']}, got {value:g}); YLL cannot be negative.",
                        }
                    losses[(s, e)] = value
                points = None
            else:
                points = []
                for row in standard:
                    expectancy = float(row["life_expectancy"])
                    if expectancy < 0:
                        return {
                            "status": "error",
                            "error": "life_expectancy must be >= 0 (age "
                            f"{row['age']}, got {expectancy:g}); YLL cannot be negative.",
                        }
                    points.append((float(row["age"]), expectancy))
                points.sort()
                if len(points) < 2:
                    return {
                        "status": "error",
                        "error": "A life table needs at least two ages.",
                    }
        except (KeyError, TypeError, ValueError):
            return {"status": "error", "error": "Could not read the standard rows."}

        known = sum(g[2] for g in groups)
        factor = 1.0
        if unspecified:
            if handling == "redistribute" and known > 0:
                factor = (known + unspecified) / known
                notes.append(
                    f"{unspecified:g} deaths of unspecified age were spread over the "
                    "age groups in proportion to the deaths of known age."
                )
            else:
                notes.append(
                    f"{unspecified:g} deaths of unspecified age were left out."
                )

        rows = []
        total_yll = 0.0
        total_deaths = 0.0
        for start, end, count in groups:
            label = self._group_label(start, end)
            used = count * factor
            if points is None:
                if (start, end) not in losses:
                    return {
                        "status": "error",
                        "error": f"The standard has no loss per death for age group {label}.",
                    }
                loss = losses[(start, end)]
                method = "loss per death given for this age group"
            elif end is None:
                loss = self._interpolate(points, start + 2.5)
                method = f"life expectancy at {start + 2.5:g} (open group: start plus 2.5 years)"
            elif start == end == 0:
                loss = self._interpolate(points, 0.0)
                method = "life expectancy at age 0"
            else:
                midpoint = (start + end + 1) / 2
                loss = self._interpolate(points, midpoint)
                method = f"life expectancy at the group midpoint {midpoint:g}"
            yll = used * loss
            total_yll += yll
            total_deaths += used
            rows.append(
                {
                    "age_group": label,
                    "deaths": round(used, 4),
                    "loss_per_death": round(loss, 4),
                    "yll": round(yll, 4),
                    "method": method,
                }
            )

        data = {
            "by_age": rows,
            "yll_total": round(total_yll, 2),
            "deaths_used": round(total_deaths, 4),
            "yll_per_death": round(total_yll / total_deaths, 4)
            if total_deaths
            else None,
            "unspecified_age": {"deaths": unspecified, "handling": handling},
            "notes": notes
            + [
                "YLL are undiscounted and not age-weighted; the standard is the caller's."
            ],
        }
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Years lived with disability (YLD)
    # ------------------------------------------------------------------

    def _yld(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        conditions = arguments.get("conditions")
        if not conditions:
            return {
                "status": "error",
                "error": "Missing required parameter: conditions",
            }
        if not isinstance(conditions, list):
            return {"status": "error", "error": "conditions must be a list of rows."}

        rows = []
        total = 0.0
        for row in conditions:
            if not isinstance(row, dict):
                return {
                    "status": "error",
                    "error": f"Each conditions row must be an object; got {row!r}.",
                }
            name = row.get("name")
            dw = row.get("disability_weight")
            if dw is None:
                return {
                    "status": "error",
                    "error": 'Each conditions row needs a "disability_weight".',
                }
            try:
                dw = float(dw)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"disability_weight must be a number (got {dw!r}).",
                }
            if not 0.0 <= dw <= 1.0:
                return {
                    "status": "error",
                    "error": f"disability_weight must be between 0 and 1 (got {dw:g}).",
                }

            prevalent = row.get("prevalent_cases")
            incident = row.get("incident_cases")
            duration = row.get("duration_years")
            if prevalent is not None:
                try:
                    cases = float(prevalent)
                except (TypeError, ValueError):
                    return {
                        "status": "error",
                        "error": f"prevalent_cases must be a number (got {prevalent!r}).",
                    }
                if cases < 0:
                    return {
                        "status": "error",
                        "error": "prevalent_cases must be >= 0.",
                    }
                yld = cases * dw
                method = "prevalence-based: prevalent_cases x disability_weight"
                basis = {"prevalent_cases": cases}
            elif incident is not None:
                if duration is None:
                    return {
                        "status": "error",
                        "error": 'incidence-based YLD needs "duration_years" alongside "incident_cases".',
                    }
                try:
                    cases = float(incident)
                    dur = float(duration)
                except (TypeError, ValueError):
                    return {
                        "status": "error",
                        "error": "incident_cases and duration_years must be numbers.",
                    }
                if cases < 0 or dur < 0:
                    return {
                        "status": "error",
                        "error": "incident_cases and duration_years must be >= 0.",
                    }
                yld = cases * dw * dur
                method = "incidence-based: incident_cases x disability_weight x duration_years"
                basis = {"incident_cases": cases, "duration_years": dur}
            else:
                return {
                    "status": "error",
                    "error": 'Each conditions row needs "prevalent_cases" (prevalence-based) '
                    'or "incident_cases" (incidence-based).',
                }

            total += yld
            rows.append(
                {
                    "name": name,
                    "disability_weight": dw,
                    "yld": round(yld, 4),
                    "method": method,
                    **basis,
                }
            )

        data = {
            "yld_total": round(total, 4),
            "by_condition": rows,
            "notes": [
                "YLD are undiscounted and not age-weighted; the disability weights are the caller's.",
                "Conditions are summed with no multiplicative comorbidity adjustment; "
                "combine weights upstream if co-occurring sequelae must not be double-counted.",
            ],
        }
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Disability-adjusted life years (DALY = YLL + YLD)
    # ------------------------------------------------------------------

    def _daly(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        causes = arguments.get("causes")
        yll_arg = arguments.get("yll")
        yld_arg = arguments.get("yld")
        population = arguments.get("population")

        def _num(x, label):
            try:
                v = float(x)
            except (TypeError, ValueError):
                raise ValueError(f"{label} must be a number (got {x!r}).")
            if v < 0:
                raise ValueError(f"{label} must be >= 0 (got {v:g}).")
            return v

        rows = []
        try:
            if causes:
                if not isinstance(causes, list):
                    return {
                        "status": "error",
                        "error": "causes must be a list of rows.",
                    }
                for row in causes:
                    if not isinstance(row, dict):
                        return {
                            "status": "error",
                            "error": f"Each causes row must be an object; got {row!r}.",
                        }
                    yll = _num(row.get("yll", 0), "yll")
                    yld = _num(row.get("yld", 0), "yld")
                    rows.append(
                        {
                            "name": row.get("name"),
                            "yll": yll,
                            "yld": yld,
                            "daly": round(yll + yld, 4),
                        }
                    )
                total_yll = sum(r["yll"] for r in rows)
                total_yld = sum(r["yld"] for r in rows)
            else:
                if yll_arg is None and yld_arg is None:
                    return {
                        "status": "error",
                        "error": 'Provide "yll" and "yld" totals, or a "causes" list.',
                    }
                total_yll = _num(yll_arg if yll_arg is not None else 0, "yll")
                total_yld = _num(yld_arg if yld_arg is not None else 0, "yld")
            if population is not None:
                population = _num(population, "population")
        except ValueError as e:
            return {"status": "error", "error": str(e)}

        total = total_yll + total_yld
        data = {
            "daly_total": round(total, 4),
            "yll": round(total_yll, 4),
            "yld": round(total_yld, 4),
            "yll_share": round(total_yll / total, 4) if total else None,
            "yld_share": round(total_yld / total, 4) if total else None,
            "notes": ["DALY = YLL + YLD, undiscounted and not age-weighted."],
        }
        if rows:
            data["by_cause"] = rows
        if population:
            data["daly_per_100k"] = round(total / population * 100000, 2)
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Potential years of life lost before a reference age (PYLL)
    # ------------------------------------------------------------------

    def _pyll(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        deaths = arguments.get("deaths")
        reference_age = arguments.get("reference_age", 75)
        population = arguments.get("population")
        if not deaths:
            return {"status": "error", "error": "Missing required parameter: deaths"}
        try:
            reference_age = float(reference_age)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": f"reference_age must be a number (got {reference_age!r}).",
            }
        if reference_age <= 0:
            return {"status": "error", "error": "reference_age must be > 0."}
        if population is not None:
            try:
                population = float(population)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"population must be a number (got {population!r}).",
                }
            if population < 0:
                return {"status": "error", "error": "population must be >= 0."}

        groups = []
        for row in deaths:
            try:
                start, end = self._parse_age_group(row["age_group"])
                count = float(row["deaths"])
            except (KeyError, TypeError, ValueError):
                return {
                    "status": "error",
                    "error": 'Each deaths row needs "age_group" (such as "0", "1-4", '
                    f'"85+") and a numeric "deaths"; could not read {row!r}.',
                }
            if count < 0:
                return {
                    "status": "error",
                    "error": f"Deaths must be >= 0 (age group {row['age_group']}).",
                }
            groups.append((start, end, count))
        groups.sort(key=lambda g: g[0])

        rows = []
        total_pyll = 0.0
        deaths_before = 0.0
        for start, end, count in groups:
            label = self._group_label(start, end)
            share_before = 1.0
            if end is None:
                if start < reference_age:
                    return {
                        "status": "error",
                        "error": f"Open age group {label} starts below reference age "
                        f"{reference_age:g}, so its deaths cannot be split at that "
                        f"age. Give closed age groups up to {reference_age:g}, or a "
                        f"reference_age of {start} or less.",
                    }
                age_used = start + 2.5
                basis = "open group: start plus 2.5 years"
            elif start == end == 0:
                age_used = 0.0
                basis = "age 0"
            elif start < reference_age < end + 1:
                # The midpoint would put the whole group on one side of the
                # reference age. Spread its deaths evenly instead: the share
                # below the reference age counts, at the middle of that part.
                share_before = (reference_age - start) / (end + 1 - start)
                age_used = (start + reference_age) / 2
                basis = "spans the reference age: deaths spread evenly across the group"
            else:
                age_used = (start + end + 1) / 2
                basis = "group midpoint"
            years_lost = share_before * max(0.0, reference_age - age_used)
            pyll = count * years_lost
            if years_lost > 0:
                deaths_before += count * share_before
            total_pyll += pyll
            rows.append(
                {
                    "age_group": label,
                    "deaths": count,
                    "age_used": round(age_used, 2),
                    "years_lost_per_death": round(years_lost, 4),
                    "pyll": round(pyll, 4),
                    # age_used is the mean age of the deaths that count, so
                    # reference_age - age_used is what each of *those* loses.
                    # years_lost_per_death is averaged over the whole group, so
                    # the two only agree when the whole group counts. Report the
                    # denominator rather than leave the reader to infer it.
                    "deaths_before_reference_age": round(count * share_before, 4)
                    if years_lost > 0
                    else 0.0,
                    "method": basis,
                }
            )

        data = {
            "pyll_total": round(total_pyll, 2),
            "reference_age": reference_age,
            "deaths_before_reference_age": deaths_before,
            "pyll_per_death": round(total_pyll / deaths_before, 4)
            if deaths_before
            else None,
            "by_age": rows,
            "notes": [
                f"PYLL counts years lost before reference age {reference_age:g}; "
                "deaths at or above it contribute 0.",
                "Ages within a group are taken at the midpoint (open groups: start plus "
                "2.5 years), matching the YLL operation. A closed group that spans the "
                "reference age is split assuming its deaths are spread evenly across "
                "it, so its years_lost_per_death is averaged over all of its deaths "
                "while its age_used is the mean age of only the deaths that count; "
                "deaths_before_reference_age in the row gives that count.",
            ],
        }
        if population:
            data["pyll_rate_per_100k"] = round(total_pyll / population * 100000, 2)
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Normal quantile (shared by the CI calculations below)
    # ------------------------------------------------------------------

    @staticmethod
    def _normal_quantile(p: float) -> float:
        """Standard-normal inverse CDF via Acklam's rational approximation.

        Accurate to about 1e-9 over (0, 1); depends only on the caller's
        probability, no distributional assumption of our own.
        """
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
            return (
                ((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]
            ) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
        if p <= phigh:
            q = p - 0.5
            r = q * q
            return (
                (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
                * q
                / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
            )
        q = math.sqrt(-2 * math.log(1 - p))
        return -(
            ((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]
        ) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)

    @staticmethod
    def _z_for_confidence(confidence: float) -> float:
        """Two-sided normal multiplier for a confidence level (0.95 -> 1.959964)."""
        return EpidemiologyTool._normal_quantile((1.0 + confidence) / 2.0)

    # ------------------------------------------------------------------
    # Measures of association from a 2x2 study table
    # ------------------------------------------------------------------

    def _association(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        cells = {
            "exposed_cases": arguments.get("exposed_cases"),
            "exposed_noncases": arguments.get("exposed_noncases"),
            "unexposed_cases": arguments.get("unexposed_cases"),
            "unexposed_noncases": arguments.get("unexposed_noncases"),
        }
        parsed = {}
        for name, val in cells.items():
            if val is None:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {name}",
                }
            try:
                fv = float(val)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"{name} must be a number (got {val!r}).",
                }
            if fv < 0:
                return {
                    "status": "error",
                    "error": f"{name} must be >= 0 (got {fv:g}).",
                }
            parsed[name] = fv
        a = parsed["exposed_cases"]
        b = parsed["exposed_noncases"]
        c = parsed["unexposed_cases"]
        d = parsed["unexposed_noncases"]

        confidence = arguments.get("confidence", 0.95)
        if not 0.0 < confidence < 1.0:
            return {
                "status": "error",
                "error": f"confidence must be in (0, 1) (got {confidence}).",
            }
        correction = arguments.get("continuity_correction", True)

        if (a + b) == 0 or (c + d) == 0:
            return {
                "status": "error",
                "error": "Both exposure rows must have subjects (exposed total and unexposed total must be > 0).",
            }

        z = self._z_for_confidence(confidence)

        risk_exposed = a / (a + b)
        risk_unexposed = c / (c + d)

        # Pearson chi-square (uncorrected) and its two-sided p-value on 1 df.
        n = a + b + c + d
        r1, r2, k1, k2 = a + b, c + d, a + c, b + d
        chi2 = p_value = None
        if r1 and r2 and k1 and k2:
            chi2 = n * (a * d - b * c) ** 2 / (r1 * r2 * k1 * k2)
            p_value = math.erfc(math.sqrt(chi2 / 2.0))

        # Risk difference (Wald) on the observed risks.
        rd = risk_exposed - risk_unexposed
        se_rd = math.sqrt(
            risk_exposed * (1 - risk_exposed) / (a + b)
            + risk_unexposed * (1 - risk_unexposed) / (c + d)
        )

        # Ratio measures: add 0.5 to every cell when one is zero (Haldane-Anscombe).
        zero_cell = min(a, b, c, d) == 0
        applied = bool(correction and zero_cell)
        aa, bb, cc, dd = (
            (a + 0.5, b + 0.5, c + 0.5, d + 0.5) if applied else (a, b, c, d)
        )

        def _ratio_block(point, se_log):
            return {
                "estimate": round(point, 6),
                "ci_low": round(math.exp(math.log(point) - z * se_log), 6),
                "ci_high": round(math.exp(math.log(point) + z * se_log), 6),
            }

        rr_block = or_block = None
        if aa > 0 and cc > 0:
            rr = (aa / (aa + bb)) / (cc / (cc + dd))
            se_lnrr = math.sqrt(1 / aa - 1 / (aa + bb) + 1 / cc - 1 / (cc + dd))
            rr_block = _ratio_block(rr, se_lnrr)
        if aa > 0 and bb > 0 and cc > 0 and dd > 0:
            odds_ratio = (aa * dd) / (bb * cc)
            se_lnor = math.sqrt(1 / aa + 1 / bb + 1 / cc + 1 / dd)
            or_block = _ratio_block(odds_ratio, se_lnor)

        notes = [
            "2x2 table: rows are exposure (exposed/unexposed), columns are outcome (case/non-case).",
            "Risk-ratio CI uses the log (Katz) method, odds-ratio CI the Woolf (log) method, risk-difference CI the Wald method; p-value is the Pearson chi-square on 1 df.",
        ]
        if applied:
            notes.append(
                "A zero cell was present; 0.5 was added to every cell (Haldane-Anscombe) for the ratio measures and their intervals."
            )
        elif zero_cell:
            notes.append(
                "A zero cell was present and continuity_correction was off; an undefined ratio measure is reported as null."
            )

        data = {
            "table": {
                "exposed_cases": a,
                "exposed_noncases": b,
                "unexposed_cases": c,
                "unexposed_noncases": d,
            },
            "risk_exposed": round(risk_exposed, 6),
            "risk_unexposed": round(risk_unexposed, 6),
            "risk_ratio": rr_block,
            "odds_ratio": or_block,
            "risk_difference": {
                "estimate": round(rd, 6),
                "ci_low": round(rd - z * se_rd, 6),
                "ci_high": round(rd + z * se_rd, 6),
            },
            "chi_square": round(chi2, 6) if chi2 is not None else None,
            "p_value": _sig(p_value) if p_value is not None else None,
            "confidence": confidence,
            "continuity_correction_applied": applied,
            "notes": notes,
        }
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Attributable fractions (AFe, population attributable fraction)
    # ------------------------------------------------------------------

    def _attributable(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        rr = arguments.get("relative_risk")
        if rr is None:
            return {
                "status": "error",
                "error": "Missing required parameter: relative_risk",
            }
        try:
            rr = float(rr)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": f"relative_risk must be a number (got {rr!r}).",
            }
        if rr <= 0:
            return {
                "status": "error",
                "error": f"relative_risk must be > 0 (got {rr:g}).",
            }

        pe = arguments.get("exposure_prevalence")
        pc = arguments.get("proportion_cases_exposed")
        if pe is None and pc is None:
            return {
                "status": "error",
                "error": 'Provide "exposure_prevalence" (population prevalence of exposure, '
                'for Levin\'s PAF) and/or "proportion_cases_exposed" (fraction of cases '
                "exposed, for Miettinen's PAF).",
            }

        afe = (rr - 1.0) / rr
        data = {
            "relative_risk": rr,
            "attributable_fraction_exposed": round(afe, 6),
        }
        notes = ["Attributable fraction in the exposed = (RR - 1) / RR."]

        if pe is not None:
            try:
                pe = float(pe)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"exposure_prevalence must be a number (got {pe!r}).",
                }
            if not 0.0 <= pe <= 1.0:
                return {
                    "status": "error",
                    "error": f"exposure_prevalence must be in [0, 1] (got {pe:g}).",
                }
            paf = pe * (rr - 1.0) / (1.0 + pe * (rr - 1.0))
            data["population_attributable_fraction"] = round(paf, 6)
            data["paf_method"] = "Levin (population exposure prevalence)"
            notes.append(
                "Levin's PAF = Pe(RR-1) / (1 + Pe(RR-1)), with Pe the population prevalence of exposure."
            )

        if pc is not None:
            try:
                pc = float(pc)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"proportion_cases_exposed must be a number (got {pc!r}).",
                }
            if not 0.0 <= pc <= 1.0:
                return {
                    "status": "error",
                    "error": f"proportion_cases_exposed must be in [0, 1] (got {pc:g}).",
                }
            paf_m = pc * (rr - 1.0) / rr
            data["population_attributable_fraction_miettinen"] = round(paf_m, 6)
            if "population_attributable_fraction" not in data:
                data["population_attributable_fraction"] = round(paf_m, 6)
                data["paf_method"] = "Miettinen (proportion of cases exposed)"
            notes.append(
                "Miettinen's PAF = pc(RR-1)/RR, with pc the proportion of cases that were exposed."
            )

        if rr < 1.0:
            notes.append(
                "RR < 1 marks a protective exposure; the fractions are negative and read as a prevented fraction (prevented fraction in the exposed = 1 - RR)."
            )

        data["notes"] = notes
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Age standardization (direct rate; indirect SMR)
    # ------------------------------------------------------------------

    def _standardize(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        method = arguments.get("method", "direct")
        strata = arguments.get("strata")
        confidence = arguments.get("confidence", 0.95)
        per = arguments.get("per", 100000)

        if method not in ("direct", "indirect"):
            return {
                "status": "error",
                "error": "method must be 'direct' or 'indirect'.",
            }
        if not strata or not isinstance(strata, list):
            return {
                "status": "error",
                "error": "Missing required parameter: strata (a non-empty list of stratum rows).",
            }
        if not 0.0 < confidence < 1.0:
            return {
                "status": "error",
                "error": f"confidence must be in (0, 1) (got {confidence}).",
            }
        try:
            per = float(per)
        except (TypeError, ValueError):
            return {"status": "error", "error": f"per must be a number (got {per!r})."}
        if per <= 0:
            return {"status": "error", "error": "per must be > 0."}

        z = self._z_for_confidence(confidence)

        if method == "direct":
            num = den = var_num = total_events = total_pop = 0.0
            rows = []
            for row in strata:
                if not isinstance(row, dict):
                    return {
                        "status": "error",
                        "error": f"Each strata row must be an object; got {row!r}.",
                    }
                try:
                    events = float(row["events"])
                    population = float(row["population"])
                    std = float(row["standard"])
                except (KeyError, TypeError, ValueError):
                    return {
                        "status": "error",
                        "error": 'Direct standardization needs "events", "population" and '
                        f'"standard" in each stratum row; could not read {row!r}.',
                    }
                if events < 0 or population <= 0 or std < 0:
                    return {
                        "status": "error",
                        "error": f"events must be >= 0, population > 0, standard >= 0 (stratum {row.get('stratum', '?')}).",
                    }
                rate = events / population
                num += std * rate
                den += std
                var_num += std**2 * events / population**2
                total_events += events
                total_pop += population
                rows.append(
                    {
                        "stratum": row.get("stratum"),
                        "events": events,
                        "population": population,
                        "standard": std,
                        "rate_per": round(rate * per, 4),
                    }
                )
            if den == 0:
                return {"status": "error", "error": "The standard weights sum to 0."}
            asr = num / den
            se = math.sqrt(var_num) / den
            crude = total_events / total_pop if total_pop else None
            data = {
                "method": "direct",
                "per": per,
                "standardized_rate_per": round(asr * per, 4),
                "standardized_rate_ci_per": [
                    round(max(0.0, asr - z * se) * per, 4),
                    round((asr + z * se) * per, 4),
                ],
                "crude_rate_per": round(crude * per, 4) if crude is not None else None,
                "total_events": total_events,
                "total_population": total_pop,
                "by_stratum": rows,
                "notes": [
                    "Directly standardized rate = sum(standard_i * rate_i) / sum(standard_i), expressed per `per` persons.",
                    "CI uses the normal approximation with variance sum(standard_i^2 * events_i / population_i^2) / (sum standard_i)^2.",
                ],
            }
            return {"status": "success", "data": data}

        # indirect / SMR
        expected = observed_sum = 0.0
        rows = []
        for row in strata:
            if not isinstance(row, dict):
                return {
                    "status": "error",
                    "error": f"Each strata row must be an object; got {row!r}.",
                }
            try:
                events = float(row["events"])
                population = float(row["population"])
                ref = float(row["reference_rate"])
            except (KeyError, TypeError, ValueError):
                return {
                    "status": "error",
                    "error": 'Indirect standardization needs "events" (observed), "population" '
                    f'and "reference_rate" in each stratum row; could not read {row!r}.',
                }
            if events < 0 or population <= 0 or ref < 0:
                return {
                    "status": "error",
                    "error": f"events must be >= 0, population > 0, reference_rate >= 0 (stratum {row.get('stratum', '?')}).",
                }
            exp_i = ref / per * population
            expected += exp_i
            observed_sum += events
            rows.append(
                {
                    "stratum": row.get("stratum"),
                    "events": events,
                    "population": population,
                    "reference_rate_per": ref,
                    "expected": round(exp_i, 4),
                }
            )

        observed = arguments.get("observed")
        if observed is None:
            observed = observed_sum
        else:
            try:
                observed = float(observed)
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": f"observed must be a number (got {observed!r}).",
                }
            if observed < 0:
                return {"status": "error", "error": "observed must be >= 0."}

        if expected <= 0:
            return {
                "status": "error",
                "error": "Expected count is 0; check reference_rate, population and `per`.",
            }

        smr = observed / expected
        if observed > 0:
            o = observed
            lower = o * (1 - 1 / (9 * o) - z / (3 * math.sqrt(o))) ** 3 / expected
            upper = (
                (o + 1)
                * (1 - 1 / (9 * (o + 1)) + z / (3 * math.sqrt(o + 1))) ** 3
                / expected
            )
        else:
            lower = 0.0
            upper = -math.log((1.0 - confidence) / 2.0) / expected

        data = {
            "method": "indirect",
            "per": per,
            "observed": observed,
            "expected": round(expected, 4),
            "smr": round(smr, 6),
            "smr_ci": [round(max(0.0, lower), 6), round(upper, 6)],
            "by_stratum": rows,
            "notes": [
                "SMR = observed / expected, with expected = sum(reference_rate_i / per * population_i).",
                "CI uses Byar's approximation to the exact Poisson limits.",
                "reference_rate is read as a rate per `per` persons (default 100000).",
            ],
        }
        return {"status": "success", "data": data}

    # ------------------------------------------------------------------
    # Mantel-Haenszel stratified analysis (confounder-adjusted OR / RR)
    # ------------------------------------------------------------------

    def _stratified(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        strata = arguments.get("strata")
        confidence = arguments.get("confidence", 0.95)
        cc = arguments.get("continuity_correction", True)

        if not strata or not isinstance(strata, list):
            return {
                "status": "error",
                "error": "Missing required parameter: strata (a non-empty list of 2x2 tables).",
            }
        if not 0.0 < confidence < 1.0:
            return {
                "status": "error",
                "error": f"confidence must be in (0, 1) (got {confidence}).",
            }

        z = self._z_for_confidence(confidence)

        # Accumulators.
        sumR = sumS = 0.0  # Mantel-Haenszel OR: R=ad/n, S=bc/n
        sum_PR = sum_PSQR = sum_QS = (
            0.0  # Robins-Breslow-Greenland variance of ln(OR_MH)
        )
        sumRr = sumSr = 0.0  # Mantel-Haenszel RR: Rr=a(c+d)/n, Sr=c(a+b)/n
        gr_num = 0.0  # Greenland-Robins variance numerator for ln(RR_MH)
        sum_a = sum_Ea = sum_Va = 0.0  # Mantel-Haenszel chi-square (hypergeometric)
        A = B = C = D = 0.0  # crude (collapsed) table
        parsed = []
        rows = []

        for row in strata:
            if not isinstance(row, dict):
                return {
                    "status": "error",
                    "error": f"Each strata row must be an object; got {row!r}.",
                }
            cell = {}
            for key in (
                "exposed_cases",
                "exposed_noncases",
                "unexposed_cases",
                "unexposed_noncases",
            ):
                val = row.get(key)
                if val is None:
                    return {
                        "status": "error",
                        "error": f"Each stratum needs {key}; could not read {row!r}.",
                    }
                try:
                    fv = float(val)
                except (TypeError, ValueError):
                    return {
                        "status": "error",
                        "error": f"{key} must be a number (got {val!r}).",
                    }
                if fv < 0:
                    return {
                        "status": "error",
                        "error": f"{key} must be >= 0 (got {fv:g}).",
                    }
                cell[key] = fv
            a = cell["exposed_cases"]
            b = cell["exposed_noncases"]
            c = cell["unexposed_cases"]
            d = cell["unexposed_noncases"]
            n = a + b + c + d
            if n == 0:
                return {
                    "status": "error",
                    "error": f"Stratum {row.get('stratum', '?')} has no subjects.",
                }

            A, B, C, D = A + a, B + b, C + c, D + d
            parsed.append((row.get("stratum"), a, b, c, d, n))

            sumR += a * d / n
            sumS += b * c / n
            P, Q = (a + d) / n, (b + c) / n
            sum_PR += P * a * d / n
            sum_PSQR += P * b * c / n + Q * a * d / n
            sum_QS += Q * b * c / n
            sumRr += a * (c + d) / n
            sumSr += c * (a + b) / n
            gr_num += ((a + b) * (c + d) * (a + c) - a * c * n) / n**2
            sum_a += a
            sum_Ea += (a + b) * (a + c) / n
            if n > 1:
                sum_Va += (a + b) * (c + d) * (a + c) * (b + d) / (n**2 * (n - 1))

            or_i = (a * d) / (b * c) if (b > 0 and c > 0) else None
            rows.append(
                {
                    "stratum": row.get("stratum"),
                    "exposed_cases": a,
                    "exposed_noncases": b,
                    "unexposed_cases": c,
                    "unexposed_noncases": d,
                    "odds_ratio": round(or_i, 6) if or_i is not None else None,
                }
            )

        def _block(point, se_log):
            return {
                "estimate": round(point, 6),
                "ci_low": round(math.exp(math.log(point) - z * se_log), 6),
                "ci_high": round(math.exp(math.log(point) + z * se_log), 6),
            }

        # Adjusted odds ratio (Mantel-Haenszel) with RBG confidence interval.
        or_block = None
        if sumS > 0 and sumR > 0:
            or_mh = sumR / sumS
            var_lnor = (
                sum_PR / (2 * sumR**2)
                + sum_PSQR / (2 * sumR * sumS)
                + sum_QS / (2 * sumS**2)
            )
            or_block = _block(or_mh, math.sqrt(var_lnor))

        # Adjusted risk ratio (Mantel-Haenszel) with Greenland-Robins interval.
        rr_block = None
        if sumSr > 0 and sumRr > 0:
            rr_mh = sumRr / sumSr
            var_lnrr = gr_num / (sumRr * sumSr)
            rr_block = _block(rr_mh, math.sqrt(var_lnrr))

        # Mantel-Haenszel chi-square (one combined test of association).
        mh_chi2 = mh_p = None
        if sum_Va > 0:
            diff = abs(sum_a - sum_Ea)
            if cc:
                diff = max(0.0, diff - 0.5)
            mh_chi2 = diff**2 / sum_Va
            mh_p = math.erfc(math.sqrt(mh_chi2 / 2.0))

        # Breslow-Day test of homogeneity of the odds ratio across strata.
        bd_chi2 = bd_p = bd_df = None
        if or_block is not None and len(parsed) > 1:
            psi = or_block["estimate"]
            stat = 0.0
            used = 0
            ok = True
            for _, a, b, c, d, n in parsed:
                r1, r2, c1 = a + b, c + d, a + c
                if r1 <= 0 or r2 <= 0 or c1 <= 0 or (b + d) <= 0:
                    continue  # a degenerate margin carries no homogeneity information
                # Fitted exposed-case count with odds ratio psi and observed margins.
                if abs(psi - 1.0) < 1e-12:
                    a_fit = r1 * c1 / n
                else:
                    qa = psi - 1.0
                    qb = -(psi * (r1 + c1) + (r2 - c1))
                    qc = psi * r1 * c1
                    disc = qb * qb - 4 * qa * qc
                    if disc < 0:
                        ok = False
                        break
                    root = math.sqrt(disc)
                    lo, hi = max(0.0, c1 - r2), min(r1, c1)
                    a_fit = None
                    for cand in ((-qb - root) / (2 * qa), (-qb + root) / (2 * qa)):
                        if lo - 1e-7 <= cand <= hi + 1e-7:
                            a_fit = min(max(cand, lo), hi)
                            break
                    if a_fit is None:
                        ok = False
                        break
                b_fit, c_fit, d_fit = r1 - a_fit, c1 - a_fit, r2 - c1 + a_fit
                if min(a_fit, b_fit, c_fit, d_fit) <= 0:
                    continue
                var_fit = 1.0 / (1.0 / a_fit + 1.0 / b_fit + 1.0 / c_fit + 1.0 / d_fit)
                stat += (a - a_fit) ** 2 / var_fit
                used += 1
            if ok and used >= 2:
                bd_chi2 = stat
                bd_df = used - 1
                bd_p = self._chi2_sf(stat, bd_df)

        crude_or = (A * D) / (B * C) if (B > 0 and C > 0) else None
        crude_rr = (
            (A / (A + B)) / (C / (C + D))
            if (A + B) > 0 and (C + D) > 0 and C > 0
            else None
        )

        notes = [
            "Mantel-Haenszel pooled estimates adjust for the stratifying variable (the confounder); compare adjusted vs crude to see confounding.",
            "Odds-ratio CI uses the Robins-Breslow-Greenland variance; risk-ratio CI the Greenland-Robins variance; the chi-square is the Mantel-Haenszel combined test on 1 df.",
            "Breslow-Day tests whether one pooled odds ratio is adequate; a small p means the odds ratio differs across strata (effect modification), so a single adjusted value may mislead.",
        ]

        data = {
            "n_strata": len(parsed),
            "adjusted_odds_ratio": or_block,
            "adjusted_risk_ratio": rr_block,
            "mh_chi_square": round(mh_chi2, 6) if mh_chi2 is not None else None,
            "mh_p_value": _sig(mh_p) if mh_p is not None else None,
            "breslow_day_chi_square": round(bd_chi2, 6)
            if bd_chi2 is not None
            else None,
            "breslow_day_df": bd_df,
            "breslow_day_p_value": _sig(bd_p) if bd_p is not None else None,
            "crude_odds_ratio": round(crude_or, 6) if crude_or is not None else None,
            "crude_risk_ratio": round(crude_rr, 6) if crude_rr is not None else None,
            "confidence": confidence,
            "by_stratum": rows,
            "notes": notes,
        }
        return {"status": "success", "data": data}

    @staticmethod
    def _chi2_sf(x: float, df: int) -> float:
        """Upper-tail probability of a chi-square with integer df, stdlib only.

        Uses the regularized upper incomplete gamma via a series/continued-fraction
        split; depends only on the caller's statistic, not on any table of ours.
        """
        if x <= 0:
            return 1.0
        a = df / 2.0
        xx = x / 2.0
        # Regularized lower incomplete gamma P(a, xx); Q = 1 - P is the survival.
        if xx < a + 1.0:
            # Series expansion for P(a, xx).
            term = 1.0 / a
            total = term
            n = a
            for _ in range(1000):
                n += 1.0
                term *= xx / n
                total += term
                if abs(term) < abs(total) * 1e-15:
                    break
            p = total * math.exp(-xx + a * math.log(xx) - math.lgamma(a))
            return 1.0 - p
        # Numerical-Recipes continued fraction for Q(a, xx).
        tiny = 1e-300
        b = xx + 1.0 - a
        c_ = 1.0 / tiny
        d_ = 1.0 / b
        h = d_
        for i in range(1, 1000):
            an = -i * (i - a)
            b += 2.0
            d_ = an * d_ + b
            if abs(d_) < tiny:
                d_ = tiny
            c_ = b + an / c_
            if abs(c_) < tiny:
                c_ = tiny
            d_ = 1.0 / d_
            delta = d_ * c_
            h *= delta
            if abs(delta - 1.0) < 1e-15:
                break
        q = math.exp(-xx + a * math.log(xx) - math.lgamma(a)) * h
        return q
