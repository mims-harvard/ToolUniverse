"""``gwas_get_associations_for_study`` reports the study once, not per row.

Measured on origin/main with ``{"accession_id": "GCST000392", "size": 50}``:
38 associations of 25 fields, and ten of those fields held the same value in
all 38 rows -- the study accession, its PubMed id, its first author, its
reported and EFO traits, and four association fields the study reports
identically throughout. Together they were 11,628 of the 35,936 characters of
rows, 32%, with ``metadata.pagination`` already reporting totalElements 38
against size 50: the result set was complete, so nothing about pagination
explains the repetition. ``efo_traits`` alone is 58 characters times 38.

The fields now move into the envelope -- ``metadata.study`` for the study's own
properties, ``metadata.same_in_every_association`` for association fields that
happen to agree -- so a caller reading one row can still find the study, and
``metadata.fields_reported_once`` names everything that moved. Which fields
move is decided from the rows at hand: the tests below include an answer whose
associations disagree, where nothing moves.

All tests here mock the HTTP layer -- no network. See ``_no_network``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.gwas_tool import GWASAssociationsForStudy

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_network(disable_network):
    """Fail loudly if anything in this module reaches the network."""

    def boom(*args, **kwargs):
        raise AssertionError("network access attempted in a hermetic test")

    with (
        patch("requests.request", side_effect=boom),
        patch("socket.create_connection", side_effect=boom),
    ):
        yield


def _association(association_id, location, gene, p_value, **overrides):
    """Shape mirrors /v2/associations?accession_id=GCST000392 exactly."""
    row = {
        "association_id": association_id,
        "risk_frequency": "NR",
        "pvalue_description": "",
        "pvalue_mantissa": 1,
        "pvalue_exponent": -100,
        "multi_snp_haplotype": False,
        "snp_interaction": False,
        "range": "-",
        "beta": "-",
        "p_value": p_value,
        "efo_traits": [
            {"efo_id": "MONDO_0005147", "efo_trait": "type 1 diabetes mellitus"}
        ],
        "reported_trait": ["Type 1 diabetes"],
        "accession_id": "GCST000392",
        "locations": [location],
        "mapped_genes": [gene],
        "bg_efo_traits": [],
        "pubmed_id": "19430480",
        "first_author": "Barrett JC",
        "snp_effect_allele": [f"{gene}-?"],
    }
    row.update(overrides)
    return row


STUDY_ROWS = [
    _association(13160, "6:32440750", "HLA-DRA", 1e-100),
    _association(13161, "1:113834946", "PTPN22", 2e-60),
    _association(13162, "10:6052734", "IL2RA", 4e-30),
]


def _run(rows, arguments=None):
    response = MagicMock()
    response.json.return_value = {
        "_embedded": {"associations": rows},
        "page": {
            "size": 50,
            "totalElements": len(rows),
            "totalPages": 1,
            "number": 0,
        },
    }
    tool = GWASAssociationsForStudy(
        {"name": "gwas_get_associations_for_study", "type": "GWASAssociationsForStudy"}
    )
    with patch("tooluniverse.gwas_tool.requests.get", return_value=response):
        return tool.run(arguments or {"accession_id": "GCST000392", "size": 50})


def test_the_study_is_not_repeated_on_every_association():
    result = _run(STUDY_ROWS)

    for row in result["data"]:
        for field in (
            "accession_id",
            "pubmed_id",
            "first_author",
            "reported_trait",
            "efo_traits",
            "bg_efo_traits",
        ):
            assert field not in row, f"{field} is still repeated on every row"


def test_the_study_is_still_reachable_in_the_envelope():
    result = _run(STUDY_ROWS)

    # A caller reading one association must still be able to say which study,
    # paper and trait it belongs to.
    assert result["metadata"]["study"] == {
        "accession_id": "GCST000392",
        "pubmed_id": "19430480",
        "first_author": "Barrett JC",
        "reported_trait": ["Type 1 diabetes"],
        "efo_traits": [
            {"efo_id": "MONDO_0005147", "efo_trait": "type 1 diabetes mellitus"}
        ],
        "bg_efo_traits": [],
    }


def test_association_fields_the_study_repeats_are_reported_apart_from_it():
    result = _run(STUDY_ROWS)

    # beta/multi_snp_haplotype/snp_interaction/pvalue_description describe the
    # association, not the study, so they must not land in `study` -- a caller
    # must not read "beta: -" as a property of GCST000392.
    assert result["metadata"]["same_in_every_association"] == {
        "beta": "-",
        "range": "-",
        "risk_frequency": "NR",
        "pvalue_description": "",
        "multi_snp_haplotype": False,
        "snp_interaction": False,
    }
    assert "beta" not in result["metadata"]["study"]


def test_what_differs_between_associations_stays_on_the_row():
    result = _run(STUDY_ROWS)

    assert [row["association_id"] for row in result["data"]] == [13160, 13161, 13162]
    assert [row["mapped_genes"] for row in result["data"]] == [
        ["HLA-DRA"],
        ["PTPN22"],
        ["IL2RA"],
    ]
    assert [row["p_value"] for row in result["data"]] == [1e-100, 2e-60, 4e-30]
    assert [row["locations"] for row in result["data"]] == [
        ["6:32440750"],
        ["1:113834946"],
        ["10:6052734"],
    ]


def test_the_answer_says_which_fields_it_reported_once():
    note = _run(STUDY_ROWS)["metadata"]["fields_reported_once"]

    for field in ("accession_id", "efo_traits", "beta", "first_author"):
        assert field in note
    assert "metadata.study" in note
    assert "metadata.same_in_every_association" in note


def test_a_field_that_differs_anywhere_is_not_lifted():
    # A study that reports a beta on one association and not on the other:
    # `beta` must stay on both rows, while the study's own fields, which still
    # agree, still move.
    rows = [
        _association(13160, "6:32440750", "HLA-DRA", 1e-100, beta="0.05 unit"),
        _association(13161, "1:113834946", "PTPN22", 2e-60),
    ]
    result = _run(rows)

    assert [row["beta"] for row in result["data"]] == ["0.05 unit", "-"]
    assert "beta" not in result["metadata"].get("same_in_every_association", {})
    assert result["metadata"]["study"]["accession_id"] == "GCST000392"


def test_a_single_association_keeps_every_field_on_the_row():
    # One row saves nothing, and "the same in every row" would be a claim about
    # a single row. Nothing moves.
    result = _run([_association(13160, "6:32440750", "HLA-DRA", 1e-100)])

    assert result["data"][0]["accession_id"] == "GCST000392"
    assert result["data"][0]["first_author"] == "Barrett JC"
    assert "study" not in result["metadata"]
    assert "fields_reported_once" not in result["metadata"]


def test_pagination_metadata_is_untouched():
    metadata = _run(STUDY_ROWS)["metadata"]

    assert metadata["pagination"] == {
        "size": 50,
        "totalElements": 3,
        "totalPages": 1,
        "number": 0,
    }
