"""IntAct lost every interaction past the first 100 while reporting success.

The family answers from EBI Search's `intact` domain, and that service applies
`start` only inside the first 100 results. Measured live on P04637 (TP53, 942
hits in the IntAct domain):

    start=0   size=100  -> 100 entries, hitCount 942
    start=50  size=100  ->  50 entries, hitCount 942
    start=100 size=100  ->   0 entries, hitCount 942   (HTTP 200)
    start=200 size=100  ->   HTTP 500

The tools' own metadata tells the caller to follow `next_start` while
`has_more` is true, so a caller walking TP53's interactions got two pages and
then an empty page that read as "nothing more" -- 842 interactions dropped with
`status: success`. `size` above 1000 is an HTTP 500 as well, although the
descriptions say to raise `size` to `hitCount`.

Pages past the offset limit are now cut locally out of one `start=0` request,
which the service does serve in full (size=1000 works), an impossible page is
refused with the reason, an over-large `size` is clamped with a note, and a page
shorter than the one asked for while hits remain says so instead of looking
complete.

Fully offline: `requests.Session.get` is patched.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.intact_tool import IntActRESTTool

pytestmark = pytest.mark.unit

_CONFIG = {
    "name": "intact_search_interactions",
    "type": "IntActRESTTool",
    "fields": {},
}


def _entry(index):
    return {
        "id": f"EBI-366083-EBI-{index}",
        "source": "intact-interactions",
        "fields": {"name": [f"TP53-X{index}"], "accession_a": ["P04637"]},
    }


class _EBISearch:
    """Serves 942 hits the way EBI Search really does.

    `start` is honoured only below 100; at or above it the service answers an
    empty page with the true hitCount, which is what made the loss silent.
    """

    HITS = 942

    def __init__(self, max_size=1000, offset_limit=100):
        self.max_size = max_size
        self.offset_limit = offset_limit
        self.calls = []

    def __call__(self, url, params=None, **kwargs):
        params = params or {}
        self.calls.append(dict(params))
        size = int(params.get("size", 25))
        start = int(params.get("start", 0))
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.status_code = 200
        response.url = url
        response.headers = {"content-type": "application/json"}
        if size > self.max_size:
            response.raise_for_status.side_effect = AssertionError(
                "size above the service limit was sent"
            )
            return response
        if start >= self.offset_limit:
            response.json.return_value = {"hitCount": self.HITS, "entries": []}
            return response
        available = min(size, self.offset_limit - start, self.HITS - start)
        if start == 0:
            # With no offset the service serves the whole page it is asked for.
            available = min(size, self.HITS)
        response.json.return_value = {
            "hitCount": self.HITS,
            "entries": [_entry(start + i) for i in range(available)],
        }
        return response


def _run(arguments, service=None):
    service = service or _EBISearch()
    tool = IntActRESTTool(_CONFIG)
    with patch.object(tool.session, "get", side_effect=service):
        return tool.run(arguments), service


class TestPagingPastTheOffsetLimit:
    def test_a_page_past_the_offset_limit_is_not_empty(self):
        """start=200 used to be an empty success; it now carries its records."""
        result, service = _run({"query": "P04637", "max": 25, "first": 200})
        assert result["status"] == "success"
        ids = [entry["id"] for entry in result["data"]]
        assert len(ids) == 25
        assert ids[0] == "EBI-366083-EBI-200"
        assert ids[-1] == "EBI-366083-EBI-224"
        # fetched from the start, because the service ignores the offset
        assert service.calls[-1]["start"] == 0
        assert service.calls[-1]["size"] == 225

    def test_the_caller_can_walk_the_whole_hit_list(self):
        """Following next_start reaches records the old code never served."""
        seen = []
        start = 0
        for _ in range(8):
            result, _ = _run({"query": "P04637", "max": 100, "first": start})
            seen.extend(entry["id"] for entry in result["data"])
            start = result["metadata"]["next_start"]
            if start is None:
                break
        assert len(seen) == len(set(seen)) == 800
        assert "EBI-366083-EBI-500" in seen

    def test_metadata_still_reports_the_true_total(self):
        result, _ = _run({"query": "P04637", "max": 100, "first": 100})
        meta = result["metadata"]
        assert meta["hitCount"] == 942
        assert meta["start"] == 100
        assert meta["has_more"] is True
        assert meta["next_start"] == 200
        assert "start" in meta["note"]

    def test_the_last_page_is_served_when_it_crosses_the_service_limit(self):
        """900 + 300 is past 1000, but hits 900 to 941 are within reach."""
        result, service = _run({"query": "P04637", "max": 300, "first": 900})
        assert result["status"] == "success"
        assert len(result["data"]) == 42
        assert result["metadata"]["has_more"] is False
        assert service.calls[-1]["size"] == 1000

    def test_a_page_the_service_cannot_reach_is_refused_with_the_reason(self):
        result, service = _run({"query": "P04637", "max": 100, "first": 1500})
        assert result["status"] == "error"
        assert "1000" in result["error"]
        assert "Narrow the query" in result["error"]
        assert service.calls == []


class TestSizeLimit:
    def test_size_above_the_service_limit_is_clamped_and_said_to_be(self):
        """The descriptions tell callers to raise size to hitCount; 1001 is a 500."""
        result, service = _run({"query": "9606", "max": 5000})
        assert result["status"] == "success"
        assert service.calls[-1]["size"] == 1000
        assert "cut to 1000" in result["metadata"]["note"]
        assert result["metadata"]["has_more"] is False or (
            result["metadata"]["next_start"] is not None
        )


class TestShortPage:
    def test_a_short_page_with_hits_left_is_disclosed(self):
        """EBI Search sometimes serves fewer entries than asked for."""

        class _Short(_EBISearch):
            def __call__(self, url, params=None, **kwargs):
                response = super().__call__(url, params, **kwargs)
                body = response.json.return_value
                body["entries"] = body["entries"][:3]
                return response

        result, _ = _run({"query": "P04637", "max": 50}, service=_Short())
        assert result["status"] == "success"
        assert len(result["data"]) == 3
        assert "of the 50 entries requested" in result["metadata"]["note"]
        assert result["metadata"]["has_more"] is True
