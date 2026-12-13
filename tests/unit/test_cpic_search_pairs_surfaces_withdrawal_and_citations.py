"""Guard: CPIC_search_gene_drug_pairs must surface withdrawal status + evidence.

CPIC's /pair table carries, per row, a stable ``pairid``, the supporting
``citations`` (PubMed IDs), and a ``removed`` / ``removeddate`` / ``removedreason``
withdrawal record. Measured live against https://api.cpicpgx.org/v1 (2026-12):

* 61 of 635 pairs have ``removed = true``, and the /pair endpoint returns them
  **alongside** active pairs with no server-side filter. A CYP2D6 search returns
  81 pairs, 2 of them withdrawn ("Cleanup by Kelly Caudle", 2020). The search
  tool's SELECT dropped the ``removed*`` columns, so a withdrawn gene-drug pair
  was indistinguishable from a current one -- a correctness hazard for a
  pharmacogenomics caller.
* ``citations`` (e.g. ["30801677"]) is the literature evidence behind a pair;
  296 of 635 pairs carry it. The sibling CPIC_get_gene_drug_pairs tool and the
  CPIC allele tool both surface citations for the same reason.

The defect lived in the config SELECT clause (the tool passes through whatever
columns the API returns), so this guards that clause. It is red on the prior
narrow SELECT.
"""

import json
from importlib import resources

import pytest

pytestmark = pytest.mark.unit

# column -> reason it must be in the SELECT
_REQUIRED_COLUMNS = {
    "removed": "withdrawal flag; withdrawn pairs are returned mixed with active ones",
    "removeddate": "when CPIC withdrew the pair",
    "removedreason": "why CPIC withdrew the pair",
    "citations": "PubMed IDs -- the evidence behind the pair",
    "pairid": "stable identifier for the pair",
}


def _load_cpic_tools():
    text = (
        resources.files("tooluniverse.data")
        .joinpath("cpic_tools.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(text)


def _search_pairs_config():
    for tool in _load_cpic_tools():
        if tool.get("name") == "CPIC_search_gene_drug_pairs":
            return tool
    raise AssertionError("CPIC_search_gene_drug_pairs config not found")


def test_search_pairs_select_requests_withdrawal_and_citations():
    cfg = _search_pairs_config()
    endpoint = cfg["fields"]["endpoint"]
    assert "select=" in endpoint, endpoint
    select = endpoint.split("select=", 1)[1]
    columns = {c.strip() for c in select.replace("drug(name)", "").split(",")}
    for column, reason in _REQUIRED_COLUMNS.items():
        assert column in columns, f"SELECT drops {column!r} ({reason}); select={select}"


def test_search_pairs_return_schema_declares_withdrawal_and_citations():
    cfg = _search_pairs_config()
    props = cfg["return_schema"]["oneOf"][0]["items"]["properties"]
    for column, reason in _REQUIRED_COLUMNS.items():
        assert column in props, f"return_schema omits {column!r} ({reason})"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
