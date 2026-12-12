from unittest.mock import MagicMock, patch

from tooluniverse.mydisease_tool import MyDiseaseTool


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    return response


def test_ctd_annotations_after_first_twenty_are_recoverable():
    chemicals = [{"name": f"Chemical {i}"} for i in range(167)]
    pathways = [{"name": f"Pathway {i}"} for i in range(984)]
    tool = MyDiseaseTool(
        {"name": "MyDisease_get_disease", "fields": {"endpoint": "get_disease"}}
    )

    with patch(
        "tooluniverse.mydisease_tool.requests.get",
        return_value=_response(
            {
                "_id": "MONDO:0005148",
                "ctd": {
                    "chemical_related_to_disease": chemicals,
                    "pathway_related_to_disease": pathways,
                },
            }
        ),
    ):
        result = tool.run(
            {
                "disease_id": "MONDO:0005148",
                "annotation_limit": 3,
                "annotation_offset": 20,
            }
        )

    ctd = result["data"]["ctd"]
    assert [x["name"] for x in ctd["chemicals"]] == [
        "Chemical 20",
        "Chemical 21",
        "Chemical 22",
    ]
    assert ctd["total_chemicals"] == 167
    assert ctd["chemicals_count"] == 3
    assert ctd["chemicals_next_offset"] == 23
    assert [x["name"] for x in ctd["pathways"]] == [
        "Pathway 20",
        "Pathway 21",
        "Pathway 22",
    ]


def test_search_forwards_start_as_biothings_from():
    tool = MyDiseaseTool(
        {"name": "MyDisease_search_diseases", "fields": {"endpoint": "search_diseases"}}
    )
    with patch(
        "tooluniverse.mydisease_tool.requests.get",
        return_value=_response({"total": 45, "hits": [{"_id": "MONDO:2"}]}),
    ) as get:
        result = tool.run({"query": "breast cancer", "size": 1, "start": 1})

    assert get.call_args.kwargs["params"]["from"] == 1
    assert result["data"]["next_start"] == 2


def test_get_disease_surfaces_the_mondo_and_do_annotations_it_dropped():
    """The mondo block dropped the term's synonyms while the DO block kept
    theirs -- the same tool returning alternative disease names from one
    ontology and not the other -- and both blocks returned only part of the
    hierarchy. MyDisease sends, for MONDO:0005148: the MONDO term under
    `mondo`, synonyms under `synonym`, the direct `parents` and `descendants`
    beside the `ancestors`/`children` already shown, and the semantic links
    `disease_disrupts` (a GO process) and `disease_has_feature` (an HPO term).
    This asserts each reaches the caller.
    """
    tool = MyDiseaseTool(
        {"name": "MyDisease_get_disease", "fields": {"endpoint": "get_disease"}}
    )
    payload = {
        "_id": "MONDO:0005148",
        "mondo": {
            "mondo": "MONDO:0005148",
            "label": "type 2 diabetes mellitus",
            "definition": "A diabetes mellitus...",
            "xrefs": {"doid": "DOID:9352"},
            "ancestors": ["MONDO:0005015", "MONDO:0004335"],
            "parents": ["MONDO:0005015"],
            "children": ["MONDO:0005827"],
            "descendants": ["MONDO:0005827", "MONDO:0011955"],
            "synonym": {"exact": ["adult onset diabetes"]},
            "disease_disrupts": {"go": ["GO:0030073"]},
            "disease_has_feature": {"hp": ["HP:0000855"]},
        },
        "disease_ontology": {
            "name": "type 2 diabetes mellitus",
            "doid": "DOID:9352",
            "def": "A diabetes mellitus...",
            "xrefs": {"omim": "125853"},
            "ancestors": ["DOID:9351"],
            "parents": ["DOID:9351"],
            "children": ["DOID:11712"],
            "descendants": ["DOID:11712"],
            "synonyms": {"exact": ["T2DM"]},
        },
    }
    with patch(
        "tooluniverse.mydisease_tool.requests.get",
        return_value=_response(payload),
    ):
        result = tool.run({"disease_id": "MONDO:0005148"})

    mondo = result["data"]["mondo"]
    assert mondo["id"] == "MONDO:0005148"
    assert mondo["synonyms"] == {"exact": ["adult onset diabetes"]}
    assert mondo["parents"] == ["MONDO:0005015"]
    assert mondo["descendants"] == ["MONDO:0005827", "MONDO:0011955"]
    assert mondo["disease_disrupts"] == {"go": ["GO:0030073"]}
    assert mondo["disease_has_feature"] == {"hp": ["HP:0000855"]}

    do = result["data"]["disease_ontology"]
    assert do["parents"] == ["DOID:9351"]
    assert do["children"] == ["DOID:11712"]
    assert do["descendants"] == ["DOID:11712"]
