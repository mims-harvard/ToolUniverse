"""OpenAlex abstracts were rebuilt into a fixed 500-word buffer.

OpenAlex ships an abstract as an inverted index: {word: [positions]}. The
reconstruction allocated exactly 500 slots and skipped every position at or
beyond 500, so a long abstract ended mid-sentence with nothing saying so --
and ``data_quality.has_abstract`` still read true.

Measured against api.openalex.org on 2026-12-29, 200 works per query:

    search                                    with abstract   past position 500
    cancer immunotherapy review                    169                 1
    guideline consensus statement management        172                12
    systematic review and meta-analysis ...         142                 0

The longest ran to position 9,507. Through the tool, the 2017
HRS/EHRA/ECAS/APHRS/SOLAECE consensus statement on catheter ablation of atrial
fibrillation came back at 1,142 words once the buffer was sized from the
record, against the 500-word cut before.
"""

import pytest

from tooluniverse.openalex_tool import OpenAlexTool

pytestmark = pytest.mark.unit


def _tool():
    return OpenAlexTool({"name": "openalex_literature_search", "fields": {}})


def _inverted(words):
    index = {}
    for position, word in enumerate(words):
        index.setdefault(word, []).append(position)
    return index


def test_an_abstract_past_the_old_buffer_comes_back_whole():
    words = [f"w{i}" for i in range(900)]
    paper = _tool()._extract_paper_info({"abstract_inverted_index": _inverted(words)})
    assert paper["abstract"].split() == words
    assert paper["data_quality"]["has_abstract"] is True


def test_a_short_abstract_is_unchanged():
    words = "a randomised trial of two doses".split()
    paper = _tool()._extract_paper_info({"abstract_inverted_index": _inverted(words)})
    assert paper["abstract"] == "a randomised trial of two doses"


def test_a_work_without_an_abstract_still_says_so():
    paper = _tool()._extract_paper_info({"title": "No abstract here"})
    assert paper["abstract"] == "Abstract not available"
    assert paper["data_quality"]["has_abstract"] is False
