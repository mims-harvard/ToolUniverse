"""DepMap_get_cell_lines dropped its filters and could not leave page one.

The tool declared ``tissue`` and ``cancer_type``, accepted them, sent neither,
and then told the caller the service was to blame:

    "The upstream API does not support server-side tissue/cancer_type
     filtering on this endpoint; results above are unfiltered."

The same claim sat in the tool's description and in two code comments marked
"confirmed live across multiple syntax variants". It is wrong. The earlier
round measured only the bracketed-key form ``filter[tissue]=Lung``, which the
service does refuse; the API is flask-rest-jsonapi and takes ``filter`` as a
JSON *list*, whose ``has`` operator walks relationships. Measured live on
2026-12-29 against https://api.cellmodelpassports.sanger.ac.uk/models:

    unfiltered                                  meta.count 2292
    tissue "Lung"                               meta.count  343  (IST-MES-2, NCI-H1339, BEN)
    tissue "Breast"                             meta.count   82  (JIMT-1, HCC1143, ZR-75-1)
    cancer_type "Non-Small Cell Lung Carcinoma" meta.count  125  (BEN, NCI-H820, H3255)

Second direction: no ``page`` parameter existed and none was sent, so of the
2,292 models only the first 100 were ever reachable. ``page[number]`` works --
``page[size]=2&page[number]=3`` returns MUTZ-5 and TM-31, and the response's
own ``links.last`` names page 1146.

And ``DepMap_search_cell_lines`` returned ``count: 20`` for any broad query
with nothing saying the list was cut: ``/search/models`` caps at 20 whatever
``page[size]`` asks, sends no paging links, and reports that 20 as its
``meta.count`` -- while ``q=NCI-H1975`` finds SIDM00759, which is not among the
20 that ``q=NCI`` returns.

Every test below fails on current origin/main: the request carries no
``filter`` and no ``page[number]``, and the search answer has no metadata.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.depmap_tool import DepMapTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return DepMapTool(
        {
            "name": f"DepMap_{operation}",
            "type": "DepMapTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _response(payload, status_code=200):
    response = MagicMock(status_code=status_code)
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _models(count, names):
    return {
        "meta": {"count": count},
        "data": [
            {"id": f"SIDM{i:05d}", "attributes": {"names": [name]}}
            for i, name in enumerate(names, start=1)
        ],
    }


def test_a_tissue_filter_is_sent_as_the_relationship_filter_the_api_takes():
    payload = _models(343, ["IST-MES-2", "NCI-H1339", "BEN"])
    with patch(
        "tooluniverse.depmap_tool.requests.get", return_value=_response(payload)
    ) as get:
        result = _tool("get_cell_lines").run({"page_size": 3, "tissue": "Lung"})

    sent = json.loads(get.call_args.kwargs["params"]["filter"])
    assert sent == [
        {
            "name": "sample",
            "op": "has",
            "val": {
                "name": "tissue",
                "op": "has",
                "val": {"name": "name", "op": "eq", "val": "Lung"},
            },
        }
    ]
    assert result["data"]["total"] == 343
    assert result["metadata"]["filters_applied"] == {"tissue": "Lung"}


def test_a_cancer_type_filter_is_sent_too():
    payload = _models(125, ["BEN", "NCI-H820"])
    with patch(
        "tooluniverse.depmap_tool.requests.get", return_value=_response(payload)
    ) as get:
        _tool("get_cell_lines").run(
            {"page_size": 2, "cancer_type": "Non-Small Cell Lung Carcinoma"}
        )

    sent = json.loads(get.call_args.kwargs["params"]["filter"])
    assert sent[0]["val"]["name"] == "cancer_type"
    assert sent[0]["val"]["val"]["val"] == "Non-Small Cell Lung Carcinoma"


def test_no_filter_means_no_filter_parameter_at_all():
    with patch(
        "tooluniverse.depmap_tool.requests.get",
        return_value=_response(_models(2292, ["PK-59"])),
    ) as get:
        result = _tool("get_cell_lines").run({"page_size": 1})

    assert "filter" not in get.call_args.kwargs["params"]
    assert result["metadata"]["filters_applied"] == {}


def test_the_requested_page_is_forwarded_and_reported():
    with patch(
        "tooluniverse.depmap_tool.requests.get",
        return_value=_response(_models(2292, ["MUTZ-5", "TM-31"])),
    ) as get:
        result = _tool("get_cell_lines").run({"page_size": 2, "page": 3})

    assert get.call_args.kwargs["params"]["page[number]"] == 3
    assert result["metadata"]["page"] == 3
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["next_page"] == 4


def test_the_last_page_does_not_claim_there_is_another():
    with patch(
        "tooluniverse.depmap_tool.requests.get",
        return_value=_response(_models(5, ["A", "B"])),
    ):
        result = _tool("get_cell_lines").run({"page_size": 2, "page": 3})

    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["next_page"] is None


def test_a_page_below_one_is_refused_without_a_request():
    with patch("tooluniverse.depmap_tool.requests.get") as get:
        result = _tool("get_cell_lines").run({"page": 0})
    assert result["status"] == "error"
    get.assert_not_called()


def test_a_capped_search_says_its_list_was_cut():
    twenty = _models(20, [f"NCI-H{i}" for i in range(20)])
    with patch("tooluniverse.depmap_tool.requests.get", return_value=_response(twenty)):
        result = _tool("search_cell_lines").run({"query": "NCI"})

    assert result["data"]["count"] == 20
    assert result["metadata"]["truncated"] is True
    assert result["metadata"]["count_is_a_total"] is False
    assert result["metadata"]["upstream_result_cap"] == 20


def test_a_search_under_the_cap_is_a_complete_answer():
    with patch(
        "tooluniverse.depmap_tool.requests.get",
        return_value=_response(_models(1, ["NCI-H1975"])),
    ):
        result = _tool("search_cell_lines").run({"query": "NCI-H1975"})

    assert result["metadata"]["truncated"] is False
    assert result["metadata"]["count_is_a_total"] is True
