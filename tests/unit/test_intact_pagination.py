from unittest.mock import MagicMock

from tooluniverse.intact_tool import IntActRESTTool


def _response(n=5, total=932):
    response = MagicMock()
    response.json.return_value = {
        "hitCount": total,
        "entries": [
            {"id": f"EBI-{i}", "source": "intact", "fields": {}} for i in range(n)
        ],
    }
    response.url = "https://example.test/intact"
    return response


def test_documented_first_offset_selects_the_rows_after_it():
    tool = IntActRESTTool({"name": "intact_search_interactions", "fields": {}})
    tool.session.get = MagicMock(return_value=_response(n=15))

    result = tool.run({"query": "P04637", "max": 5, "first": 10})

    # EBI Search does not honour its own `start` here: rows 10-14 are cut locally.
    params = tool.session.get.call_args.kwargs["params"]
    assert (params["start"], params["size"]) == (0, 15)
    assert len(result["data"]) == 5
    assert result["metadata"]["start"] == 10
    assert result["metadata"]["next_start"] == 15


def test_interactor_metadata_keeps_every_fetched_interaction_id():
    tool = IntActRESTTool({"name": "intact_get_interactor", "fields": {}})
    response = _response(n=25)
    response.json.return_value["entries"][3]["fields"] = {"accession_b": ["P04637"]}
    tool.session.get = MagicMock(return_value=response)

    result = tool._use_ebi_search(
        {"identifier": "P04637", "size": 25}, "intact_get_interactor"
    )

    assert result["metadata"]["count"] == 25
    assert len(result["metadata"]["interaction_ids"]) == 25
    assert result["metadata"]["next_start"] == 25
