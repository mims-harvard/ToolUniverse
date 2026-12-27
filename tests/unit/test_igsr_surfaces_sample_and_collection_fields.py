"""Silent-failure guard: IGSR surfaces the sample and data-collection fields
the API answers.

Each assertion names a field the raw IGSR record carries and the wrapper used
to drop, with the reason it is the substance of the answer:

* search_samples dropped ``source`` (the biobank/provider distributing the
  sample -- provenance present on every sample), ``synonyms`` (alternate
  identifiers, the join key to other catalogues) and ``relatedSample``
  (pedigree/relatedness, which samples are not independent).
* list_data_collections -- the tool named for data collections -- dropped
  ``alignment``/``sequence``/``variants`` (the sequencing detail the population
  and sample searches already embed per collection), ``dataReusePolicy`` (the
  licence the sibling handlers return) and ``publications`` (how the collection
  is cited).

The fields are mocked from the shapes the live API returns so the guard runs
offline. Each assertion fails on the pre-fix wrapper.
"""

from unittest.mock import patch

from tooluniverse.igsr_tool import IGSRTool


def _tool(operation):
    return IGSRTool(
        {
            "name": f"IGSR_{operation}",
            "parameter": {"properties": {"operation": {"default": operation}}},
        }
    )


SAMPLE_SOURCE = {
    "hits": {
        "total": 1,
        "hits": [
            {
                "_id": "HG00096",
                "_source": {
                    "name": "HG00096",
                    "sex": "male",
                    "biosampleId": "SAME123268",
                    "populations": [
                        {"code": "GBR", "name": "British", "superpopulationCode": "EUR"}
                    ],
                    "dataCollections": [{"title": "1000 Genomes on GRCh38"}],
                    "source": [
                        {
                            "url": "https://www.coriell.org",
                            "name": "Coriell",
                            "description": "The Coriell Institute",
                        }
                    ],
                    "synonyms": ["SAMEA3302707", "S_English-1"],
                    "relatedSample": [
                        {"relatedSampleName": "HG00124", "relationship": "Second Order"}
                    ],
                },
            }
        ],
    }
}

COLLECTION_SOURCE = {
    "hits": {
        "total": 1,
        "hits": [
            {
                "_id": "1000genomes",
                "_source": {
                    "code": "1000genomes",
                    "title": "1000 Genomes on GRCh38",
                    "shortTitle": "GRCh38",
                    "samples": {"count": 2709},
                    "populations": {"count": 26},
                    "dataTypes": ["alignment", "sequence", "variants"],
                    "website": None,
                    "alignment": ["PCR-free high coverage", "Low coverage WGS"],
                    "sequence": ["Low coverage WGS", "Exome"],
                    "variants": ["Integrated variant call sets"],
                    "dataReusePolicy": "http://www.1000genomes.org/about#g1k_data_reuse",
                    "publications": [
                        {
                            "name": "Zheng-Bradley et al., 2017",
                            "url": "https://academic.oup.com/gigascience/article/6/7/gix038/3836916",
                        }
                    ],
                },
            }
        ],
    }
}


def test_sample_search_surfaces_source_synonyms_and_related_samples():
    tool = _tool("search_samples")
    with patch.object(tool, "_es_search", return_value=SAMPLE_SOURCE):
        sample = tool.run({"operation": "search_samples", "population": "GBR"})[
            "data"
        ]["samples"][0]

    # source: the biobank/provider -- provenance to obtain the material.
    assert sample["source"] == [
        {
            "url": "https://www.coriell.org",
            "name": "Coriell",
            "description": "The Coriell Institute",
        }
    ]
    # synonyms: alternate identifiers, the join key to other catalogues.
    assert sample["synonyms"] == ["SAMEA3302707", "S_English-1"]
    # related_samples: pedigree/relatedness -- which samples are not independent.
    assert sample["related_samples"] == [
        {"related_sample_name": "HG00124", "relationship": "Second Order"}
    ]


def test_list_data_collections_surfaces_sequencing_policy_and_publications():
    tool = _tool("list_data_collections")
    with patch.object(tool, "_es_search", return_value=COLLECTION_SOURCE):
        collection = tool.run({"operation": "list_data_collections"})["data"][
            "collections"
        ][0]

    # The sequencing detail the population/sample searches already embed.
    assert collection["alignment"] == ["PCR-free high coverage", "Low coverage WGS"]
    assert collection["sequence"] == ["Low coverage WGS", "Exome"]
    assert collection["variants"] == ["Integrated variant call sets"]
    # The reuse policy the sibling handlers return.
    assert (
        collection["data_reuse_policy"]
        == "http://www.1000genomes.org/about#g1k_data_reuse"
    )
    # How the collection is cited.
    assert collection["publications"] == [
        {
            "name": "Zheng-Bradley et al., 2017",
            "url": "https://academic.oup.com/gigascience/article/6/7/gix038/3836916",
        }
    ]
