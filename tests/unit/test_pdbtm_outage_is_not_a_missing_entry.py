"""Only the codes that PDBTM uses for an unknown entry say that there is none."""

from unittest.mock import patch

import pytest
import requests

from tooluniverse.pdbtm_tool import PDBTMTool

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "code, missing",
    [(404, True), (500, True), (403, False), (429, False), (503, False)],
)
def test_an_outage_is_not_a_missing_entry(code, missing):
    response = requests.Response()
    response.status_code = code
    response._content = b"<html></html>"
    tool = PDBTMTool({"name": "t", "fields": {"operation": "get_topology"}})
    with patch("requests.get", return_value=response), patch("time.sleep"):
        answer = tool.run({"pdb_id": "1tup"})
    assert answer["status"] == "error"
    assert ("No PDBTM entry" in answer["error"]) is missing
    assert str(code) in answer["error"]
