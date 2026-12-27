"""Silent-failure guard: the EFO/OLS list endpoints must disclose the upstream
total and whether the returned set was truncated.

OLS reports an exact match total (``response.numFound`` for search,
``page.totalElements`` for the hierarchy/listing endpoints), but
``ols_search_efo_terms``, ``ols_get_efo_term_children`` and
``ols_list_ontologies`` exposed only ``count`` (the rows returned) and no
offset argument, so the first page read as the whole result set. A search for
"diabetes" returned 10 of 235 matches with nothing saying 225 were left.
``ols_get_efo_term_descendants`` already surfaced ``total``; its siblings did
not. These tests fail on the pre-fix query, which reported ``count`` alone.

All HTTP is mocked; no network access.
"""

from unittest.mock import MagicMock, patch

from tooluniverse.efo_tool import OLSRESTTool


def _mk(kind):
    return OLSRESTTool(
        {"name": "t", "type": "OLSRESTTool", "fields": {"kind": kind, "ontology_id": "efo"}}
    )


def _ok(url, payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.url = url
    resp.json.return_value = payload
    return resp


def _patch(payload):
    def fake(_req, _method, url, params=None, timeout=None):
        return _ok(url, payload)

    return patch("tooluniverse.efo_tool.request_with_retry", side_effect=fake)


def test_search_discloses_total_and_truncation():
    payload = {
        "response": {
            "numFound": 235,
            "start": 0,
            "docs": [{"iri": "x", "obo_id": "EFO:1", "label": f"d{i}"} for i in range(5)],
        }
    }
    with _patch(payload):
        data = _mk("search").run({"query": "diabetes", "rows": 5})["data"]
    assert data["count"] == 5
    assert data["total_results"] == 235
    assert data["total_results_exact"] is True
    assert data["has_more"] is True
    assert data["truncated"] is True
    assert data["result_set_complete"] is False


def test_search_complete_set_is_marked_complete():
    """A search whose matches all fit one page is reported as complete."""
    payload = {
        "response": {
            "numFound": 2,
            "start": 0,
            "docs": [{"iri": "x", "obo_id": "EFO:1", "label": "a"}, {"iri": "y", "obo_id": "EFO:2", "label": "b"}],
        }
    }
    with _patch(payload):
        data = _mk("search").run({"query": "rare", "rows": 10})["data"]
    assert data["total_results"] == 2
    assert data["has_more"] is False
    assert data["result_set_complete"] is True


def test_children_discloses_total_and_truncation():
    """Children disclose page.totalElements and that the page was cut."""
    payload = {
        "_embedded": {"terms": [{"iri": "x", "obo_id": "EFO:1", "label": f"c{i}"} for i in range(3)]},
        "page": {"totalElements": 363},
    }
    with _patch(payload):
        data = _mk("children").run({"obo_id": "EFO:0001444", "size": 3})["data"]
    assert data["count"] == 3
    assert data["total_results"] == 363
    assert data["has_more"] is True
    assert data["truncated"] is True


def test_ontologies_discloses_total_and_truncation():
    """The ontology listing discloses its total and truncation."""
    payload = {
        "_embedded": {"ontologies": [{"ontologyId": f"o{i}", "config": {}} for i in range(5)]},
        "page": {"totalElements": 296},
    }
    with _patch(payload):
        data = _mk("ontologies").run({"size": 5})["data"]
    assert data["count"] == 5
    assert data["total_results"] == 296
    assert data["has_more"] is True
    assert data["truncated"] is True


def test_descendants_keeps_total_and_adds_truncation_flags():
    """Descendants keep `total` and gain the standard truncation flags."""
    payload = {
        "_embedded": {"terms": [{"iri": "x", "obo_id": "EFO:1", "label": "a"}]},
        "page": {"totalElements": 2160},
    }
    with _patch(payload):
        data = _mk("descendants").run({"obo_id": "EFO:0000635", "size": 1})["data"]
    assert data["total"] == 2160  # existing contract preserved
    assert data["total_results"] == 2160
    assert data["has_more"] is True
    assert data["truncated"] is True
