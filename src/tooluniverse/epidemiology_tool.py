"""
Epidemiology Calculator Tool

R0/herd immunity, NNT/NNH, diagnostic test metrics, Bayesian post-test
probability, vaccine coverage threshold (screening method), years of life
lost (YLL) from deaths by age group and a caller-supplied standard, years
lived with disability (YLD), disability-adjusted life years (DALY = YLL +
YLD), and potential years of life lost (PYLL) before a reference age.

No external API calls. Pure Python with stdlib math only.
"""

import math
from typing import Any, Dict
from .base_tool import BaseTool
from .tool_registry import register_tool


@register_tool("EpidemiologyTool")
class EpidemiologyTool(BaseTool):
    """Epidemiology calculator: R0, NNT, diagnostic tests, Bayes, vaccine coverage, YLL, YLD, DALY, PYLL."""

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
            if end is None:
                age_used = start + 2.5
                basis = "open group: start plus 2.5 years"
            elif start == end == 0:
                age_used = 0.0
                basis = "age 0"
            else:
                age_used = (start + end + 1) / 2
                basis = "group midpoint"
            years_lost = max(0.0, reference_age - age_used)
            pyll = count * years_lost
            if years_lost > 0:
                deaths_before += count
            total_pyll += pyll
            rows.append(
                {
                    "age_group": label,
                    "deaths": count,
                    "age_used": round(age_used, 2),
                    "years_lost_per_death": round(years_lost, 4),
                    "pyll": round(pyll, 4),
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
                "2.5 years), matching the YLL operation.",
            ],
        }
        if population:
            data["pyll_rate_per_100k"] = round(total_pyll / population * 100000, 2)
        return {"status": "success", "data": data}
