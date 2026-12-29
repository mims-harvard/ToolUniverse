"""hu.MAP 3.0 downloaded its table behind a false Chrome User-Agent.

The tool sent "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/
537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36". Measured against
the live download on 2026-12-28, the server does not filter on User-Agent at
all: that Chrome string, a plain "tooluniverse-probe" and a request with no
User-Agent header all answered 200/206 with the real CSV header
("HuMAP3_ID,ComplexConfidence,Uniprot_ACCs,genenames"). There was nothing to
pretend to be, so the tool now names itself with the house string from
http_utils.

Offline: only the headers the tool is configured to send are read.
"""

from pathlib import Path

import pytest

from tooluniverse import humap3_tool as H
from tooluniverse.http_utils import DEFAULT_USER_AGENT

pytestmark = pytest.mark.unit


def test_the_download_sends_the_house_user_agent():
    assert H._TABLE.headers["User-Agent"] == DEFAULT_USER_AGENT
    assert "ToolUniverse" in H._TABLE.headers["User-Agent"]


def test_no_browser_is_impersonated_anywhere_in_the_module():
    source = Path(H.__file__).read_text()
    for pretence in ("Mozilla", "AppleWebKit", "Chrome/", "Safari/", "_BROWSER_UA"):
        assert pretence not in source, f"{pretence} is still sent as our name"
