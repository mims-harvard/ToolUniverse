"""Sanger stalls, and one stall used to fail a whole gene lookup.

About one request in seven, of any kind, hangs for ~30 s and then answers HTTP
500, while the same request sent again answers in about a second. Gene
resolution used to binary-search the symbol-sorted catalogue -- about seven
requests of up to 1000 full records each -- so most searches met a stall and
failed outright. Probing `/genes` on 2026-12-23/24 showed the failure moves
rather than sitting on one page: page 20 gave 500 then 200 three times, page 41
gave 500 then 200, page 23 gave 200, 200, 500, 500, 200, 200 on six tries about
six seconds apart.

Two things fixed it, and this file holds both to their requirements:

1. One request instead of seven. The API's generic `filter` with an `ilike`
   prefix on `symbol` answers an exact symbol and a prefix query in a single
   request. The old note that filtering was useless came from trying
   `filter[gene]` -- `GeneSchema has no attribute gene`; the attribute is
   `symbol`. `fields[gene]` also trims the record, because a whole `/genes`
   entry lists every screen the gene appears in, which made one page of 1000
   genes tens of megabytes.

2. A stalled attempt is given up early instead of waited out, and retried.

The guard worth keeping in mind is the one on an unknown status: a test
double's `status_code` is a Mock, comparing one to an int raises TypeError, and
most of the existing DepMap suite patches `requests.get` with doubles. Each
double here therefore sets `status_code` explicitly.

No network.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.depmap_tool import _ATTEMPTS, DepMapTool

pytestmark = pytest.mark.unit


def _resp(status=200, payload=None):
    """A double that fails like a real Response does.

    `raise_for_status` on a plain MagicMock does nothing, so a 500 double
    sailed past the `response.raise_for_status()` the tool calls and the tool
    reported an empty, successful result -- which reads as "this gene does not
    exist". That was the double lying, not the tool: a real Response raises
    HTTPError there and the tool turns it into an error. A double that cannot
    fail the way the real thing fails will certify behaviour the code does not
    have.
    """
    response = MagicMock()
    response.status_code = status
    response.json.return_value = payload if payload is not None else {"data": []}
    if status >= 400:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(
            f"{status} Server Error", response=response
        )
    return response


def _gene(symbol="TP53", gene_id="SIDG38363"):
    return {
        "id": gene_id,
        "attributes": {
            "symbol": symbol,
            "hgnc_id": "HGNC:11998",
            "ensembl_gene_id": "ENSG00000141510",
        },
    }


def _tool(operation="search_genes"):
    return DepMapTool({"fields": {"operation": operation}})


class TestAStalledAttemptIsNotWaitedOut:
    def test_a_transient_500_is_retried_and_the_good_answer_returned(self):
        good = _resp(200, {"meta": {"count": 1}, "data": [_gene()]})
        with patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=[_resp(500), good],
        ) as get:
            result = _tool().run({"query": "TP53"})

        assert result["status"] == "success"
        assert [g["symbol"] for g in result["data"]["genes"]] == ["TP53"]
        assert get.call_count == 2

    def test_an_early_attempt_waits_less_than_the_tool_timeout(self):
        """A stall answers in ~30 s; waiting that out is the whole problem."""
        tool = _tool()
        timeouts = []

        def fake_get(url, params=None, timeout=None, **kwargs):
            timeouts.append(timeout)
            if len(timeouts) < _ATTEMPTS:
                return _resp(500)
            return _resp(200, {"meta": {"count": 0}, "data": []})

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
            tool.run({"query": "TP53"})

        assert len(timeouts) == _ATTEMPTS
        assert all(t < tool.timeout for t in timeouts[:-1]), (
            f"early attempts used {timeouts[:-1]}, not shorter than "
            f"{tool.timeout}s; a stalled attempt must be given up early"
        )
        assert timeouts[-1] == tool.timeout, (
            "the last attempt should get the full timeout, so a merely slow "
            "answer is still waited for"
        )

    def test_a_connection_error_is_retried_then_surfaced(self):
        with patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=requests.exceptions.ConnectionError("boom"),
        ) as get:
            result = _tool().run({"query": "TP53"})

        assert get.call_count == _ATTEMPTS
        assert result["status"] == "error"

    @pytest.mark.parametrize("status", [400, 404, 422])
    def test_a_client_error_is_not_retried(self, status):
        """A 4xx is the answer, not a glitch; retrying wastes the service."""
        with patch(
            "tooluniverse.depmap_tool.requests.get", side_effect=[_resp(status)]
        ) as get:
            _tool().run({"query": "TP53"})

        assert get.call_count == 1

    def test_a_success_costs_exactly_one_request(self):
        with patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=[_resp(200, {"meta": {"count": 1}, "data": [_gene()]})],
        ) as get:
            _tool().run({"query": "TP53"})

        assert get.call_count == 1


class TestOneRequestInsteadOfSeven:
    def test_an_exact_symbol_costs_one_request_and_filters_server_side(self):
        calls = []

        def fake_get(url, params=None, **kwargs):
            calls.append(params)
            return _resp(200, {"meta": {"count": 1}, "data": [_gene()]})

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
            result = _tool().run({"query": "TP53"})

        assert len(calls) == 1, f"{len(calls)} requests; the filter needs one"
        assert "TP53%" in calls[0]["filter"], (
            "the symbol has to be filtered by the API, not by reading pages"
        )
        assert result["data"]["genes"][0]["exact_match"] is True

    def test_the_record_is_trimmed_so_a_page_is_not_tens_of_megabytes(self):
        """A whole /genes record lists every screen the gene appears in."""
        calls = []

        def fake_get(url, params=None, **kwargs):
            calls.append(params)
            return _resp(200, {"meta": {"count": 1}, "data": [_gene()]})

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
            _tool().run({"query": "TP53"})

        fields = calls[0].get("fields[gene]", "")
        assert "symbol" in fields and "hgnc_id" in fields, (
            "the gene fields must be named, or the API sends the whole record"
        )

    def test_a_lowercase_query_still_matches(self):
        """ilike is case-insensitive, so no uppercasing is needed."""
        with patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=[_resp(200, {"meta": {"count": 1}, "data": [_gene()]})],
        ):
            result = _tool().run({"query": "tp53"})

        assert [g["symbol"] for g in result["data"]["genes"]] == ["TP53"]
        assert result["data"]["genes"][0]["exact_match"] is True

    @pytest.mark.parametrize("query", ["TP%53", "TP_53", "TP\\53"])
    def test_a_wildcard_in_the_query_is_escaped(self, query):
        """Unescaped, % and _ are LIKE wildcards and would widen the search."""
        calls = []

        def fake_get(url, params=None, **kwargs):
            calls.append(params)
            return _resp(200, {"meta": {"count": 0}, "data": []})

        with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
            _tool().run({"query": query})

        sent = calls[0]["filter"]
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        assert escaped in sent or escaped.replace("\\", "\\\\") in sent, (
            f"{query!r} was not escaped in {sent!r}"
        )

    def test_a_server_error_is_not_reported_as_an_absent_gene(self):
        """A 500 must never be read as "this gene does not exist"."""
        with patch(
            "tooluniverse.depmap_tool.requests.get",
            side_effect=[_resp(500) for _ in range(_ATTEMPTS)],
        ):
            result = _tool().run({"query": "TP53"})

        assert result["status"] == "error", (
            "exhausting the retries has to surface as an error, not as an "
            "empty successful result"
        )


def test_every_request_in_the_module_goes_through_the_retrying_helper():
    """A call site left on bare requests.get keeps the stall on that path."""
    source = Path(
        __import__("tooluniverse.depmap_tool", fromlist=["x"]).__file__
    ).read_text("utf-8")
    direct = source.count("requests.get(")
    assert direct == 1, (
        f"{direct} uses of requests.get; only the one inside _get may remain, "
        "every other call site must go through it"
    )
