"""WHO GHO must not drop a disaggregation axis from the rows it returns.

``WHOGHO_get_indicator_data`` pinned ``$select`` to ten columns and left out
Dim2/Dim2Type and Dim3/Dim3Type, on the stated ground that GHO's other columns
"repeat one value on every row of an answer or are null throughout". Measured
live 2026-12-29, that is false for the dimension axes, and the tool's own
description promises "sex/age breakdowns":

``NCD_BMI_PLUS2C`` (childhood obesity) for FRA 2016 answers nine rows on
Dim1=SEX **and** Dim2=AGEGROUP. With Dim2 selected they are three age bands per
sex -- 05-09, 10-19 and the aggregate 05-19. Without it the nine rows carry
three identical (SpatialDim, SpatialDimType, ParentLocation, TimeDim, Dim1,
Dim1Type) keys per sex and three different values, with nothing saying which
band each is and nothing marking the one that is the total of the other two.
Averaging or summing them double-counts.

The default now names all three axes with their types. ``Comments`` and
``DataSourceDim`` stay out of it, measured null on all 2,000 rows sampled across
four indicators, and ``select="*"`` still asks for all 25 columns.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_CONFIG = Path(__file__).parents[2] / "src/tooluniverse/data/who_gho_tools.json"

_AXES = ("Dim1", "Dim1Type", "Dim2", "Dim2Type", "Dim3", "Dim3Type")


def _config():
    return next(
        item
        for item in json.loads(_CONFIG.read_text())
        if item["name"] == "WHOGHO_get_indicator_data"
    )


def _default_select():
    return _config()["fields"]["params"]["$select"].split(",")


@pytest.mark.parametrize("column", _AXES)
def test_every_disaggregation_axis_is_requested(column):
    assert column in _default_select()


def test_the_order_by_only_names_columns_the_request_selects():
    """The pre-fix config ordered by Dim2 and Dim3 while not selecting them.

    OData answers that without an error, which is why nothing flagged it, but
    sorting on a column the caller never receives is the signal that the column
    is a real axis of the data rather than a constant.
    """
    config = _config()
    selected = set(_default_select())
    ordered = [
        clause.strip().split()[0]
        for clause in config["fields"]["params"]["$orderby"].split(",")
    ]
    assert set(ordered) <= selected, sorted(set(ordered) - selected)


def test_the_row_schema_declares_the_axes_it_now_returns():
    items = _config()["return_schema"]["oneOf"][0]["properties"]["value"]["items"][
        "properties"
    ]
    for column in _AXES:
        assert column in items, column
    # The claim that made this a defect is now stated where a caller reads it.
    assert "AGEGROUP_YEARS05-19" in items["Dim2"]["description"]


def test_the_description_no_longer_calls_the_dropped_columns_constants():
    config = _config()
    description = config["description"]
    assert "ten columns by default" not in description
    assert "fifteen columns by default" in description
    assert "ALL THREE disaggregation axes" in description
    # select="*" is still the escape hatch, and still named.
    assert 'select="*"' in description
    select = config["parameter"]["properties"]["select"]["description"]
    assert 'Pass "*" for all 25 GHO columns' in select
    assert "Do not narrow it below the Dim* columns" in select


def test_the_region_join_key_is_returned_not_only_its_name():
    """ParentLocationCode is what WHOGHO_list_dimension_values decodes.

    It also varies row to row across an answer that spans regions, so it was
    never one of the per-answer constants the old default claimed to be
    dropping.
    """
    assert "ParentLocationCode" in _default_select()
    items = _config()["return_schema"]["oneOf"][0]["properties"]["value"]["items"][
        "properties"
    ]
    assert "WHOGHO_list_dimension_values" in items["ParentLocationCode"]["description"]
