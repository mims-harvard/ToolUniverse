"""Regression test for pandas string inference in the ordinal CSV script."""

import importlib.util
from pathlib import Path

import pandas as pd
import pytest


@pytest.mark.unit
def test_ordinal_text_and_numeric_covariates(tmp_path: Path) -> None:
    pytest.importorskip("statsmodels")
    pytest.importorskip("sklearn")
    script = (
        Path(__file__).resolve().parents[2]
        / "skills/tooluniverse-statistical-modeling/scripts/sdtm_ordinal_logistic.py"
    )
    spec = importlib.util.spec_from_file_location("sdtm_ordinal_logistic", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # Every combination of group, region and distance has all three scores.
    df = pd.DataFrame(
        [
            (group, region, distance, score)
            for group in ("A", "B")
            for region in ("east", "west")
            for distance in (1, 2, 4)
            for score in (1, 2, 3)
        ],
        columns=["group", "region", "distance", "score"],
    )
    df["USUBJID"] = df.index
    ae, dm, mh = (tmp_path / name for name in ("ae.csv", "dm.csv", "mh.csv"))
    df[["USUBJID", "group", "score"]].to_csv(ae, index=False)
    df[["USUBJID", "region", "distance"]].to_csv(dm, index=False)
    df[["USUBJID", "group"]].to_csv(mh, index=False)

    _, count, _, columns = module.fit_model(
        ae,
        dm,
        mh,
        outcome="score",
        treatment_col="group",
        treatment_positive="B",
        covariates=["region", "distance"],
        interaction=None,
        mh_filter=None,
    )

    assert count == len(df)
    assert columns == ["group_cat", "region_cat", "distance"]
