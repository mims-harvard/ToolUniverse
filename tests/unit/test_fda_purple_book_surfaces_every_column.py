"""Guard: the Purple Book summary surfaces every record column of the monthly
snapshot, not the 17-of-27 subset earlier revisions returned.

Each entry in ``REQUIRED`` is a column FDA publishes in the Purple Book snapshot
that the tool is named for but used to drop, with the reason it is the substance
of the answer rather than a lean list field. Measured against the October 2026
snapshot (2,256 products): ``Licensure``/``Product Presentation``/
``Submission Type`` are set on essentially every product, and two of the four
exclusivity-date columns the tool's description promises -- the reference-product
and first-interchangeable windows -- were among the ten dropped columns.

RED on the pre-fix ``_FIELD_MAP`` (these keys are absent from the summary);
GREEN once every record column is mapped. ``_summarize`` is a pure function of a
CSV row, so the guard needs no network.
"""

import pytest

from tooluniverse.fda_purple_book_tool import _FIELD_MAP, _summarize

pytestmark = pytest.mark.unit


# response key -> (CSV column, why it is the substance of the answer)
REQUIRED = {
    "licensure": (
        "Licensure",
        "FDA licensure state (Licensed/Voluntarily Revoked/Revoked), distinct "
        "from marketing_status and present on every product",
    ),
    "product_presentation": (
        "Product Presentation",
        "often the only field distinguishing two rows of one proprietary name",
    ),
    "submission_type": (
        "Submission Type",
        "whether the row is the original licensure or a later supplement",
    ),
    "reference_product_exclusivity_expiration_date": (
        "Ref. Product Exclusivity Exp. Date",
        "the reference-product exclusivity a biosimilar is blocked by -- an "
        "exclusivity date the tool's description promises",
    ),
    "first_interchangeable_exclusivity_expiration_date": (
        "First Interchangeable Exclusivity Exp. Date",
        "the first-interchangeable exclusivity window, the whole point of an "
        "interchangeable listing",
    ),
    "date_of_first_licensure": (
        "Date of First Licensure",
        "start date FDA reckons the 12-year reference-product exclusivity from",
    ),
    "interchangeable_approval_date": (
        "Inter. Approval Date",
        "when the product was approved as interchangeable",
    ),
    "patent_list_provided": (
        "Patent List Provided",
        "whether a BPCIA patent list was disclosed for the product",
    ),
    "supplement_number": (
        "Supplement Number",
        "supplement index for the submission",
    ),
    "interchangeable_supplement_number": (
        "Inter. Supplement Number",
        "supplement that granted interchangeability",
    ),
    "orphan_exclusivity_expiration_date": (
        "Orphan Exclusivity Exp. Date",
        "orphan-drug exclusivity expiry",
    ),
}


def test_summary_surfaces_every_required_column():
    # A synthetic snapshot row keyed by the Purple Book's own CSV column names.
    record = {col: f"val::{col}" for col in _FIELD_MAP.values()}
    record["N/R/U"] = "U"  # the change marker, which must not become a field
    summary = _summarize(record)

    missing = [key for key in REQUIRED if summary.get(key) is None]
    assert not missing, f"Purple Book summary still drops: {missing}"

    for key, (col, _why) in REQUIRED.items():
        assert summary[key] == f"val::{col}", (
            f"{key} must be read from the {col!r} column"
        )


def test_change_marker_is_not_a_record_field():
    """The N/R/U change marker is not mapped as a product field."""
    # "N/R/U" is the monthly file's New/Revised/Unchanged change marker, a
    # property of that month's changes section rather than of the product, so
    # it is the one column deliberately left out of the record.
    assert "N/R/U" not in _FIELD_MAP.values()
