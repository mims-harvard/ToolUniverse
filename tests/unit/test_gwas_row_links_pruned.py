"""A gwas list row keeps the links that lead somewhere and drops the rest.

Defect this covers
------------------
The GWAS Catalog puts a ``_links`` block on every row of every collection, and
``_extract_embedded_data`` -- the seam all nine gwas list tools share -- passed
it through whole. Measured live 2026-12-28,
``gwas_get_associations_for_snp`` with ``{"rs_id": "rs7903146", "size": 200}``
answered 200,831 characters of which ``_links`` was 56,400 (28.1%):

* ``self``  16,200 (8.1%) -- returns byte-for-byte the record the row already
  is; ``association_id`` is in the row and ``gwas_get_association_by_id`` exists
* ``snp``   19,800 (9.9%) -- the rs_id the caller supplied, byte-identical in
  all 200 rows; ``gwas_get_snp_by_id`` exists
* ``loci``  17,200 (8.6%)

Against the hosted service's 50,000-character cap, 49 of the 200 records reached
the caller; dropping ``self`` and ``snp`` leaves 60.

``loci`` STAYS, and that is the point of this file. It answers
``{"description": "Single variant", "strongest_risk_alleles": [...],
"author_reported_genes": []}`` -- the locus description, the ``genome_wide`` and
``limited_list`` flags and the author-reported genes are reachable through no
ToolUniverse tool; all thirteen gwas tools were enumerated and there is no
``gwas_get_loci_*``. The same holds for a study's ``ancestries`` and an SNP's
``genomic_contexts``. Dropping ``_links`` wholesale would lose data, not
repetition.

The three ``*ByID`` tools fetch ``{endpoint}/{id}`` through ``_get_one`` and
bypass this seam, so a single record keeps its ``self`` link; asserted below.

Everything mocks the HTTP layer; no network. See ``_no_network``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.gwas_tool import (
    GWASAssociationByID,
    GWASAssociationsForSNP,
    GWASSNPSearch,
    GWASStudySearch,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_network(disable_network):
    """Autouse, so a test added later cannot reach the Catalog by accident."""

    def boom(*args, **kwargs):
        raise AssertionError("network access attempted in a hermetic test")

    with (
        patch("requests.request", side_effect=boom),
        patch("socket.create_connection", side_effect=boom),
    ):
        yield


BASE = "https://www.ebi.ac.uk/gwas/rest/api/v2"
ASSOCIATION_LINKS = {
    "self": {"href": f"{BASE}/associations/229884046"},
    "loci": {"href": f"{BASE}/associations/229884046/loci"},
    "snp": {"href": f"{BASE}/single-nucleotide-polymorphisms/rs7903146"},
}


def _serve(payload):
    """``_make_request`` reads only ``raise_for_status()`` and ``json()``."""
    response = MagicMock()
    response.json.return_value = payload
    return patch("tooluniverse.gwas_tool.requests.get", return_value=response)


def _association(association_id=229884046):
    return {
        "association_id": association_id,
        "p_value": 1e-22,
        "snp_effect_allele": ["rs7903146-T"],
        "_links": {k: dict(v) for k, v in ASSOCIATION_LINKS.items()},
    }


def _run(cls, name, arguments, data_type, rows):
    tool = cls({"name": name, "type": cls.__name__})
    payload = {
        "_embedded": {data_type: rows},
        "page": {"size": 200, "totalElements": len(rows), "number": 0},
    }
    with _serve(payload):
        return tool.run(arguments)


def _associations_for_snp(rows):
    return _run(
        GWASAssociationsForSNP,
        "gwas_get_associations_for_snp",
        {"rs_id": "rs7903146", "size": 200},
        "associations",
        rows,
    )


def test_the_self_and_snp_links_are_gone_and_loci_stays():
    row = _associations_for_snp([_association()])["data"][0]

    assert row["_links"] == {"loci": {"href": f"{BASE}/associations/229884046/loci"}}, (
        "self repeats the row and snp repeats the rs_id that was searched for; "
        "loci is reachable through no gwas tool and must survive"
    )
    # The identifier the dropped links are replaceable by is still in the row.
    assert row["association_id"] == 229884046
    assert row["p_value"] == 1e-22


def test_the_kept_link_is_explained_in_the_metadata():
    result = _associations_for_snp([_association()])
    note = result["metadata"]["row_links"]

    assert "loci" in note, "a caller has to be told what the one link is for"
    assert "self" in note and "snp" in note, "the omission has to be stated"
    for tool in ("gwas_get_association_by_id", "gwas_get_snp_by_id"):
        assert tool in note


def test_a_study_row_keeps_its_ancestries_link():
    """The same seam, a different collection: only `self` is repetition here."""
    study = {
        "accession_id": "GCST90992882",
        "_links": {
            "self": {"href": f"{BASE}/studies/GCST90992882"},
            "ancestries": {
                "href": f"{BASE}/studies/GCST90992882/ancestries{{?sort,direction}}",
                "templated": True,
            },
        },
    }
    row = _run(GWASStudySearch, "gwas_search_studies", {"size": 2}, "studies", [study])[
        "data"
    ][0]

    assert list(row["_links"]) == ["ancestries"]
    assert row["accession_id"] == "GCST90992882"


def test_an_snp_row_keeps_its_genomic_contexts_link():
    snp = {
        "rs_id": "rs11703403",
        "_links": {
            "self": {"href": f"{BASE}/single-nucleotide-polymorphisms/rs11703403"},
            "genomic_contexts": {
                "href": f"{BASE}/single-nucleotide-polymorphisms/rs11703403"
                "/genomic-contexts{?sort,direction}",
                "templated": True,
            },
        },
    }
    row = _run(GWASSNPSearch, "gwas_search_snps", {"size": 2}, "snps", [snp])["data"][0]

    assert list(row["_links"]) == ["genomic_contexts"]


def test_a_row_whose_links_were_all_repetition_has_no_links_key():
    row = _associations_for_snp(
        [
            {
                "association_id": 1,
                "_links": {
                    "self": {"href": f"{BASE}/associations/1"},
                    "snp": {"href": f"{BASE}/single-nucleotide-polymorphisms/rs1"},
                },
            }
        ]
    )["data"][0]

    assert "_links" not in row
    assert row["association_id"] == 1


def test_no_note_when_no_row_has_a_link_left():
    result = _associations_for_snp([{"association_id": 1}])

    assert "row_links" not in result["metadata"]
    assert result["metadata"]["pagination"]["totalElements"] == 1


def test_one_record_fetched_by_id_keeps_its_self_link():
    """``_get_one`` bypasses this seam; a single record is unchanged."""
    tool = GWASAssociationByID(
        {"name": "gwas_get_association_by_id", "type": "GWASAssociationByID"}
    )
    with _serve(_association()):
        record = tool.run({"association_id": 229884046})

    assert record["_links"] == ASSOCIATION_LINKS
