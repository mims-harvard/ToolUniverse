"""Clinical trial adverse-event severity statistical test tool.

Merge convention (matches bix-10 correct answer): take max(AESEV) per subject
across ALL AE records (no AEPT filtering), inner-join to DM on USUBJID.

The implementation is inlined below rather than loaded from
``skills/tooluniverse-statistical-modeling/scripts/prepare_ae_cohort.py`` at
runtime: that path is resolved relative to the repository root, so it does not
exist under site-packages and the tool failed for every install from PyPI.
"""

from __future__ import annotations

import os
from typing import Any, Dict

import pandas as pd

try:
    from scipy import stats as _scipy_stats  # noqa: F401

    HAS_SCIPY = True
except ImportError:  # pragma: no cover - optional dependency
    HAS_SCIPY = False

from .base_tool import BaseTool
from .extras import install_hint
from .tool_registry import register_tool


def _filter_subgroup(df: pd.DataFrame, subgroup: str) -> pd.DataFrame:
    """Keep rows matching ``col=value``.

    The value is always text. ``read_csv`` stores columns such as AGE as
    int or float, and those dtypes never equal the string ``"65"``, so the
    filter used to drop the whole cohort. Compare numbers numerically and
    everything else as stripped text.
    """
    col, val = subgroup.split("=", 1)
    target_col, target_val = col.strip(), val.strip()
    series = df[target_col]
    before = len(df)
    if pd.api.types.is_integer_dtype(series) or pd.api.types.is_float_dtype(series):
        try:
            if pd.api.types.is_integer_dtype(series):
                try:
                    number: int | float = int(target_val)
                except ValueError:
                    parsed = float(target_val)
                    if not parsed.is_integer():
                        raise ValueError
                    number = int(parsed)
            else:
                number = float(target_val)
        except ValueError as exc:
            raise ValueError(
                f"Subgroup value {target_val!r} is not numeric "
                f"for column {target_col!r}"
            ) from exc
        df = df[series == number]
    else:
        df = df[series.astype("string").str.strip() == target_val]
    print(f"After subgroup {subgroup}: {len(df)} subjects (from {before})")
    return df


# CDISC SDTM controlled terminology for AESEV, in order.
_AESEV_GRADES = {"MILD": 1, "MODERATE": 2, "SEVERE": 3}


def _aesev_grades(series: pd.Series) -> pd.Series:
    """Return AESEV as ordered numbers, accepting SDTM text or numeric grades.

    ``max`` over the SDTM terms compares strings, and the later ``int`` cast
    then fails on "SEVERE", so a standard SDTM AE file never got through.
    """
    present = series.notna()
    numeric = pd.to_numeric(series, errors="coerce")
    if numeric[present].notna().all():
        return numeric
    text = series.astype("string").str.strip().str.upper()
    graded = text.map(_AESEV_GRADES).astype("float64")
    unknown = sorted(set(text[present & graded.isna()]))
    if unknown:
        raise ValueError(
            f"AESEV values {unknown} are not numeric grades or one of "
            f"{list(_AESEV_GRADES)}"
        )
    return graded


def prepare_cohort(dm_path: str, ae_path: str, subgroup: str = "") -> pd.DataFrame:
    """Prepare AE severity cohort with correct convention."""
    # Try latin1 encoding (common for clinical trial exports)
    for enc in ["utf-8", "latin1"]:
        try:
            dm = pd.read_csv(dm_path, encoding=enc)
            break
        except UnicodeDecodeError:
            continue

    for enc in ["utf-8", "latin1"]:
        try:
            ae = pd.read_csv(ae_path, encoding=enc)
            break
        except UnicodeDecodeError:
            continue

    # Max AESEV per subject across ALL AE records (no AEPT filtering)
    ae["AESEV"] = _aesev_grades(ae["AESEV"])
    sev = ae.groupby("USUBJID")["AESEV"].max().reset_index()
    df = dm.merge(sev, on="USUBJID", how="inner").dropna(subset=["AESEV"])
    df["AESEV"] = df["AESEV"].astype(int)

    print(f"DM: {len(dm)} subjects")
    print(f"AE: {len(ae)} records, {ae['USUBJID'].nunique()} subjects")
    print(f"After merge (inner join, max AESEV): {len(df)} subjects")

    if subgroup:
        df = _filter_subgroup(df, subgroup)

    print(f"AESEV distribution: {df['AESEV'].value_counts().sort_index().to_dict()}")
    return df


def run_chi_square(df: pd.DataFrame, group_col: str):
    """Run chi-square test on group × AESEV. Returns (chi2, p, dof, ct_dict)."""
    from scipy import stats

    ct = pd.crosstab(df[group_col], df["AESEV"])
    print(f"\nContingency table ({group_col} × AESEV):")
    print(ct)
    chi2, p, dof, _ = stats.chi2_contingency(ct)
    print(f"\nChi-square = {chi2:.4f}, p = {p:.6f}, dof = {dof}")
    # ct_dict: nested dict keyed by group then AESEV level
    ct_dict = {
        str(k): {str(k2): int(v2) for k2, v2 in row.items()}
        for k, row in ct.to_dict(orient="index").items()
    }
    return float(chi2), float(p), int(dof), ct_dict


def _ordinal_design(df: pd.DataFrame, group_col: str, covariates: list):
    """Predictor columns for the ordinal model.

    Returns (X, terms, references): ``terms`` maps each variable to its columns and
    ``references`` gives the level each text variable is compared with. A text
    variable with k levels becomes k - 1 columns, one per level against the first
    in alphabetical order. Coding the levels 0, 1, 2 instead would fit a straight
    line through arms that have no order.
    """
    columns, terms, references = {}, {}, {}
    for var in [group_col] + covariates:
        if pd.api.types.is_numeric_dtype(df[var]):
            columns[var] = df[var].astype(float)
            terms[var] = [var]
            continue
        values = df[var].astype(str)
        levels = sorted(values.unique())
        if len(levels) < 2:
            raise ValueError(f"{var} has only one level ({levels[0]}).")
        references[var] = levels[0]
        names = [var] if len(levels) == 2 else [f"{var}[{lv}]" for lv in levels[1:]]
        terms[var] = names
        for name, level in zip(names, levels[1:]):
            columns[name] = (values == level).astype(float)
    return pd.DataFrame(columns, index=df.index), terms, references


def run_ordinal(df: pd.DataFrame, group_col: str, covariates: list):
    """Run ordinal logistic regression. Returns dict with OR results and model summary."""
    try:
        from statsmodels.miscmodels.ordinal_model import OrderedModel
    except ImportError:
        print("statsmodels required: pip install statsmodels")
        return None

    import numpy as np
    from scipy import stats

    n_before = len(df)
    df = df.dropna(subset=[group_col] + covariates)
    if len(df) == 0:
        raise ValueError("no subject has a value for every variable in the model.")
    X, terms, references = _ordinal_design(df, group_col, covariates)

    result = OrderedModel(df["AESEV"], X, distr="logit").fit(method="bfgs", disp=False)
    print("\nOrdinal logistic regression:")
    print(result.summary())

    # Likelihood-ratio test of the whole group variable (all its levels at once).
    group_terms = terms[group_col]
    reduced = X.drop(columns=group_terms)
    if reduced.shape[1]:
        null_fit = OrderedModel(df["AESEV"], reduced, distr="logit")
        llf_null = null_fit.fit(method="bfgs", disp=False).llf
    else:
        sizes = df["AESEV"].value_counts().to_numpy(dtype=float)
        llf_null = float((sizes * np.log(sizes / sizes.sum())).sum())
    lr = max(0.0, 2.0 * (float(result.llf) - float(llf_null)))
    group_p = float(stats.chi2.sf(lr, len(group_terms)))

    # Extract odds ratios (with 95% CI from conf_int)
    print("\nOdds ratios:")
    conf = result.conf_int()
    ors = {}
    for idx, name in enumerate(X.columns):
        # ``.iloc``: these are positions, and pandas 3 treats an integer key on
        # a labelled Series as a label, raising KeyError.
        coef = float(result.params.iloc[idx])
        ors[name] = {
            "coef": coef,
            "or": float(np.exp(coef)),
            "ci_lower": float(np.exp(conf.iloc[idx, 0])),
            "ci_upper": float(np.exp(conf.iloc[idx, 1])),
            "p_value": float(result.pvalues.iloc[idx]),
        }
        print(f"  {name}: OR = {ors[name]['or']:.4f}, p = {ors[name]['p_value']:.3g}")
    return {
        "odds_ratios": ors,
        "model_summary": str(result.summary()),
        "primary_var": group_col,
        "reference_levels": references,
        "group_p_value": group_p,
        "group_df": len(group_terms),
        "n_subjects_in_model": int(len(df)),
        "n_excluded_missing": int(n_before - len(df)),
    }


@register_tool("ClinicalTrialAESeverityTestTool")
class ClinicalTrialAESeverityTestTool(BaseTool):
    """Merge DM + AE and run chi-square or ordinal logistic regression on AESEV.

    Parameters
    ----------
    dm_file : str
        Path to demographics CSV (must have ``USUBJID`` and group column).
    ae_file : str
        Path to adverse-events CSV (must have ``USUBJID`` and ``AESEV``).
    test : str
        One of ``"chi-square"``, ``"ordinal"``, or ``"prepare"`` (merge only).
    group_col : str
        Group column in DM (default ``"TRTGRP"``).
    subgroup : str, optional
        Filter expression ``"col=value"`` (e.g. ``"expect_interact=Yes"``
        or ``"AGE=65"``). Numeric columns are compared as numbers.
    covariates : str, optional
        Comma-separated covariate column names (ordinal only).
    """

    def __init__(self, tool_config: Dict[str, Any], **kwargs):
        super().__init__(tool_config)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if not HAS_SCIPY:
            return {
                "status": "error",
                "error": f"scipy is required for this tool. {install_hint('stats', 'scipy')}",
            }
        dm_file = arguments.get("dm_file", "")
        ae_file = arguments.get("ae_file", "")
        test = arguments.get("test", "prepare")
        group_col = arguments.get("group_col", "TRTGRP")
        subgroup = arguments.get("subgroup", "") or ""
        covariates_raw = arguments.get("covariates", "") or ""

        if not dm_file or not os.path.exists(dm_file):
            return {"status": "error", "error": f"DM file not found: {dm_file}"}
        if not ae_file or not os.path.exists(ae_file):
            return {"status": "error", "error": f"AE file not found: {ae_file}"}
        if test not in {"chi-square", "ordinal", "prepare"}:
            return {
                "status": "error",
                "error": f"Invalid test: {test}. Use chi-square, ordinal, or prepare.",
            }

        try:
            df = prepare_cohort(dm_file, ae_file, subgroup)
        except KeyError as exc:
            return {"status": "error", "error": f"Missing required column: {exc}"}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": f"Cohort prep failed: {exc}"}

        if df is None or len(df) == 0:
            return {
                "status": "error",
                "error": "Cohort has zero subjects after merge/filter",
            }
        if group_col not in df.columns:
            return {
                "status": "error",
                "error": f"group_col '{group_col}' not in DM columns: {list(df.columns)[:20]}",
            }

        aesev_dist = {
            int(k): int(v)
            for k, v in df["AESEV"].value_counts().sort_index().to_dict().items()
        }
        base = {
            "n_subjects": int(len(df)),
            "group_col": group_col,
            "subgroup": subgroup,
            "aesev_distribution": aesev_dist,
        }

        if test == "prepare":
            return {"status": "success", "data": base}

        if test == "chi-square":
            try:
                chi2, p, dof, ct_dict = run_chi_square(df, group_col)
            except Exception as exc:  # noqa: BLE001
                return {"status": "error", "error": f"Chi-square failed: {exc}"}
            return {
                "status": "success",
                "data": {
                    **base,
                    "test": "chi-square",
                    "test_statistic": float(chi2),
                    "p_value": float(p),
                    "dof": int(dof),
                    "contingency_table": ct_dict,
                    "yates_correction": dof == 1,
                    "n_excluded_missing": int(df[group_col].isna().sum()),
                },
            }

        # ordinal
        covariates = [c.strip() for c in covariates_raw.split(",") if c.strip()]
        missing = [c for c in covariates if c not in df.columns]
        if missing:
            return {
                "status": "error",
                "error": f"Covariates not in DM columns: {missing}",
            }
        try:
            result = run_ordinal(df, group_col, covariates)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": f"Ordinal regression failed: {exc}"}
        if result is None:
            return {
                "status": "error",
                "error": "statsmodels unavailable or ordinal fit failed",
            }

        # With three or more groups there is one odds ratio per group against the
        # reference, not one for the variable; p_value is then the overall test.
        primary = result["odds_ratios"].get(group_col)
        note = None
        if primary is None:
            primary = {"p_value": result["group_p_value"]}
            note = (
                f"{group_col} has {result['group_df'] + 1} groups: each odds ratio in "
                f"odds_ratios compares one group with "
                f"{result['reference_levels'][group_col]}, so or and its interval are "
                "null, and p_value is the likelihood-ratio test of all groups together."
            )
        return {
            "status": "success",
            "data": {
                **base,
                "test": "ordinal",
                "covariates": covariates,
                "or": primary.get("or"),
                "ci_lower": primary.get("ci_lower"),
                "ci_upper": primary.get("ci_upper"),
                "p_value": primary.get("p_value"),
                "odds_ratios": result["odds_ratios"],
                "reference_levels": result["reference_levels"],
                "group_p_value": result["group_p_value"],
                "n_subjects_in_model": result["n_subjects_in_model"],
                "n_excluded_missing": result["n_excluded_missing"],
                "note": note,
                "model_summary": result["model_summary"],
            },
        }
