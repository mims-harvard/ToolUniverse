"""Sanger answers HTTP 500 intermittently, and one 500 failed a whole lookup.

`DepMap_get_gene_dependencies` finds a gene by binary-searching the
symbol-sorted `/genes` catalog, so it issues ~log2(total_pages) requests. With
no retry, a single transient 500 anywhere in that walk failed the call. That is
not a hypothetical: probing the live API on 2026-12-23,
`/genes?sort=symbol&page[size]=1000&page[number]=20` answered 500 once and then
200 on each of the next three tries, and page 41 answered 500 and then 200.
Nothing about those pages is special -- the failure moves. Retrying rescued
every occurrence measured, which is the difference between the tool being
unusable and being slightly slower.

The guard that matters here is the one on an unknown status. A test double's
`status_code` is a Mock, and `Mock() in (500, ...)` is False while
`Mock() >= 500` raises TypeError, so the helper must not compare an unknown
status to an int. The whole existing DepMap suite patches
`tooluniverse.depmap_tool.requests.get` with doubles that set no
`status_code`, and a comparison here would have broken all of it.

No network.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.depmap_tool import _RETRY_ATTEMPTS, _get

pytestmark = pytest.mark.unit


def _resp(status=None, payload=None):
    response = MagicMock()
    if status is not None:
        response.status_code = status
    response.json.return_value = payload if payload is not None else {"data": []}
    return response


def test_a_transient_500_is_retried_and_the_good_answer_returned():
    good = _resp(200, {"data": [{"id": "1"}]})
    with (
        patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=[_resp(500), good],
        ) as get,
        patch("tooluniverse.depmap_tool.time.sleep"),
    ):
        result = _get("https://example.invalid/genes", params={}, timeout=5)

    assert result is good, "the 200 after a transient 500 must be what comes back"
    assert get.call_count == 2


def test_retrying_stops_and_returns_the_last_answer():
    """A service that is really down must not be retried without end."""
    with (
        patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=[_resp(500) for _ in range(_RETRY_ATTEMPTS)],
        ) as get,
        patch("tooluniverse.depmap_tool.time.sleep"),
    ):
        result = _get("https://example.invalid/genes", params={}, timeout=5)

    assert get.call_count == _RETRY_ATTEMPTS
    assert result.status_code == 500, (
        "the final 5xx has to be returned so raise_for_status still reports it"
    )


@pytest.mark.parametrize("status", [400, 404, 422])
def test_a_client_error_is_not_retried(status):
    """A 4xx is the answer, not a glitch; retrying it only wastes the service."""
    with (
        patch(
            "tooluniverse.depmap_tool.requests.get", side_effect=[_resp(status)]
        ) as get,
        patch("tooluniverse.depmap_tool.time.sleep"),
    ):
        _get("https://example.invalid/genes", params={}, timeout=5)

    assert get.call_count == 1


def test_a_success_costs_exactly_one_request():
    with patch(
        "tooluniverse.depmap_tool.requests.get", side_effect=[_resp(200)]
    ) as get:
        _get("https://example.invalid/genes", params={}, timeout=5)

    assert get.call_count == 1


def test_an_unknown_status_is_not_compared_to_an_integer():
    """The double the rest of the DepMap suite uses sets no status_code.

    If the helper compared that Mock to an int it would raise TypeError, and
    every other DepMap test would fail. Treating an unknown status as "do not
    retry" is what keeps those doubles working.
    """
    response = MagicMock()  # deliberately no status_code
    with patch("tooluniverse.depmap_tool.requests.get", side_effect=[response]) as get:
        result = _get("https://example.invalid/genes", params={}, timeout=5)

    assert result is response
    assert get.call_count == 1


def test_every_request_in_the_module_goes_through_the_helper():
    """A call site left on requests.get keeps the defect on that path.

    There were nine, and a gene lookup touches several of them, so one missed
    site would still fail a lookup on a transient 500.
    """
    from pathlib import Path

    source = Path(
        __import__("tooluniverse.depmap_tool", fromlist=["x"]).__file__
    ).read_text()
    direct = source.count("requests.get(")
    assert direct == 1, (
        f"{direct} uses of requests.get; only the one inside _get may remain, "
        "every other call site must go through the retry helper"
    )


class TestOneRequestInsteadOfSix:
    """An exact symbol is resolved by filter[symbol], not by paging.

    The binary search over the symbol-sorted catalog costs ~log2(total_pages)
    requests -- about six over the 45k-gene catalog. Each is a chance to hit
    the intermittent 500, so the paged route turned one flaky endpoint into
    six. `filter[symbol]` answers the same question in one request: measured
    live on 2026-12-23, filter[symbol]=TP53 returned exactly SIDG38363/TP53.

    The earlier note in the module said filtering was useless. That was true of
    `filter[gene]`, the parameter that round tried, and the API ignores it.
    `filter[symbol]` is a different parameter and it works.
    """

    @staticmethod
    def _tool():
        from tooluniverse.depmap_tool import DepMapTool

        return DepMapTool({"fields": {"operation": "search_genes"}})

    @staticmethod
    def _gene(symbol):
        return {
            "id": "SIDG38363",
            "attributes": {
                "symbol": symbol,
                "hgnc_id": "HGNC:11998",
                "ensembl_gene_id": "ENSG00000141510",
            },
        }

    def test_an_exact_symbol_costs_one_request(self):
        calls = []

        def fake_get(url, params=None, **kwargs):
            calls.append(params)
            return _resp(200, {"data": [self._gene("TP53")]})

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
            result = self._tool().run({"query": "TP53"})

        assert result["status"] == "success"
        assert len(calls) == 1, f"{len(calls)} requests; the filter needs one"
        assert calls[0] == {"filter[symbol]": "TP53"}
        assert result["data"]["genes"][0]["symbol"] == "TP53"
        assert result["data"]["genes"][0]["exact_match"] is True

    def test_a_lowercase_symbol_is_uppercased_for_the_filter(self):
        """filter[symbol] is case-sensitive -- tp53 returns nothing live."""
        calls = []

        def fake_get(url, params=None, **kwargs):
            calls.append(params)
            return _resp(200, {"data": [self._gene("TP53")]})

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
            result = self._tool().run({"query": "tp53"})

        assert calls[0] == {"filter[symbol]": "TP53"}
        assert result["data"]["genes"][0]["symbol"] == "TP53"

    def test_a_server_error_on_the_filter_falls_back_rather_than_reporting_absent(
        self,
    ):
        """A 500 must not be read as "this gene does not exist"."""
        pages = {1: [self._gene("TP53")]}

        def fake_get(url, params=None, **kwargs):
            if "filter[symbol]" in params:
                return _resp(500)
            body = {"data": pages.get(params["page[number]"], [])}
            if params["page[number]"] == 1:
                body["meta"] = {"count": 1}
            return _resp(200, body)

        with (
            patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get),
            patch("tooluniverse.depmap_tool.time.sleep"),
        ):
            result = self._tool().run({"query": "TP53"})

        assert result["status"] == "success"
        assert [g["symbol"] for g in result["data"]["genes"]] == ["TP53"]

    def test_a_near_match_from_the_filter_is_not_accepted(self):
        """The filter must not be trusted to have filtered."""
        with patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=lambda url, params=None, **kw: (
                _resp(200, {"data": [self._gene("TP53BP1")]})
                if "filter[symbol]" in params
                else _resp(200, {"meta": {"count": 1}, "data": []})
            ),
        ):
            result = self._tool().run({"query": "TP53"})

        assert result["status"] == "success"
        assert result["data"]["genes"] == [], (
            "TP53BP1 is not TP53; the symbol has to be re-checked on the way out"
        )

    def test_the_two_routes_return_the_same_record_shape(self):
        """A caller must not be able to tell which route answered."""
        with patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=lambda url, params=None, **kw: _resp(
                200, {"data": [self._gene("TP53")]}
            ),
        ):
            fast = self._tool().run({"query": "TP53"})

        def paged(url, params=None, **kw):
            if "filter[symbol]" in params:
                return _resp(200, {"data": []})
            body = {"data": [self._gene("TP53")]}
            if params["page[number]"] == 1:
                body["meta"] = {"count": 1}
            return _resp(200, body)

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=paged):
            slow = self._tool().run({"query": "TP53"})

        assert set(fast["data"]) == set(slow["data"])
        assert fast["data"]["genes"] == slow["data"]["genes"]

    def test_an_offset_request_does_not_take_the_single_hit_shortcut(self):
        """With an offset the answer is a slice of the whole match list."""
        calls = []

        def fake_get(url, params=None, **kw):
            calls.append(params)
            if "filter[symbol]" in params:
                return _resp(200, {"data": [self._gene("TP53")]})
            body = {"data": [self._gene("TP53")]}
            if params["page[number]"] == 1:
                body["meta"] = {"count": 1}
            return _resp(200, body)

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
            self._tool().run({"query": "TP53", "offset": 10})

        assert not any("filter[symbol]" in (p or {}) for p in calls), (
            "an offset request must go through the paged route"
        )
