"""GIAB_list_directory only ever fetches from the GIAB server, whatever path it is given."""

from unittest.mock import Mock, patch

import pytest

from tooluniverse.giab_tool import GIABTool

ROOT = "https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/release/"
LISTING = '<a href="HG002/">HG002/</a> 2021-01-01 10:00 -'


def fetched_for(path):
    answer = Mock(status_code=200, text=LISTING)
    with patch("tooluniverse.giab_tool.requests.get", return_value=answer) as get:
        result = GIABTool({"name": "GIAB_list_directory"}).run({"path": path})
    return result, [call.args[0] for call in get.call_args_list]


@pytest.mark.parametrize(
    "path",
    [
        "http://127.0.0.1:8000/",
        "https://other.example/x",
        "http:a",
        "x\\@other.example",
        "a?b",
        "a#b",
    ],
)
def test_an_address_is_refused_before_any_request(path):
    result, fetched = fetched_for(path)
    assert result["status"] == "error"
    assert "path" in result["error"]
    assert fetched == []


@pytest.mark.parametrize(
    "path, url",
    [
        ("", ROOT),
        (
            "AshkenazimTrio/HG002_NA24385_son/NISTv4.2.1/GRCh38/",
            ROOT + "AshkenazimTrio/HG002_NA24385_son/NISTv4.2.1/GRCh38/",
        ),
        ("//other.example/", ROOT + "other.example/"),
        (
            "genome-stratifications/v3.2/CHM13@all",
            ROOT + "genome-stratifications/v3.2/CHM13@all/",
        ),
    ],
)
def test_a_path_is_looked_up_below_the_release_folder(path, url):
    result, fetched = fetched_for(path)
    assert result["status"] == "success"
    assert fetched == [url]
