#!/usr/bin/env python3
"""Prepare clinical trial AE severity cohort for statistical analysis.

Merges demographics (DM) with adverse events (AE) using the correct
convention: max(AESEV) per subject across ALL AE records, inner join,
no pre-filtering by AEPT condition.

Usage:
    python prepare_ae_cohort.py --dm DM.csv --ae AE.csv
    python prepare_ae_cohort.py --dm DM.csv --ae AE.csv --subgroup "expect_interact=Yes"
    python prepare_ae_cohort.py --dm DM.csv --ae AE.csv --test chi-square --group TRTGRP
    python prepare_ae_cohort.py --dm DM.csv --ae AE.csv --test ordinal --group TRTGRP --covariates "patients_seen_cat,expect_interact_cat"
"""

import argparse
import sys

import pandas as pd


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
                    number = int(target_val)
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
    ct_dict = {str(k): {str(k2): int(v2) for k2, v2 in row.items()} for k, row in ct.to_dict(orient="index").items()}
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


def main():
    parser = argparse.ArgumentParser(description="Prepare AE cohort")
    parser.add_argument("--dm", required=True, help="Demographics CSV")
    parser.add_argument("--ae", required=True, help="Adverse events CSV")
    parser.add_argument("--subgroup", default="", help="Subgroup filter (col=value)")
    parser.add_argument("--test", default="", choices=["", "chi-square", "ordinal"])
    parser.add_argument("--group", default="TRTGRP", help="Group variable")
    parser.add_argument("--covariates", default="", help="Comma-separated covariates")
    args = parser.parse_args()

    df = prepare_cohort(args.dm, args.ae, args.subgroup)

    if args.test == "chi-square":
        run_chi_square(df, args.group)
    elif args.test == "ordinal":
        covariates = [c.strip() for c in args.covariates.split(",") if c.strip()]
        run_ordinal(df, args.group, covariates)


if __name__ == "__main__":
    main()
