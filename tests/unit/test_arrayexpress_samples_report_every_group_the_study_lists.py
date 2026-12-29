"""arrayexpress_get_experiment_samples dropped most of what the study lists.

Measured against the live BioStudies API over 20 arrayexpress accessions on
2026-12-29:

* 9 of 20 answered ``status: success, data: [], count: 0`` while the study's
  own "Sample count" declares samples -- E-ERAD-280 96, E-GEOD-61533 96,
  E-GEOD-50874 85, E-GEOD-14605 6. Those studies publish no grouped rows at
  all, so "no per-sample table here, it is in the SDRF file" was answered as
  "no samples".
* 10 of 20 carry "Factors Table" rows, the experimental factors the tool's
  description promises. The extractor matched only "Characteristics Table",
  so every factor row was dropped.
* 6 of 20 qualify each row with the samples it stands for (ENA accessions or
  raw data file names). Those qualifiers were dropped, so a row reading
  "No. of Samples: 480" named none of its 480 samples.
* No answer carried the study's declared sample count, so E-MTAB-6819's 4
  rows read as 4 samples where the study declares 1344.

No network: the BioStudies response is faked.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.arrayexpress_tool import ArrayExpressRESTTool

pytestmark = pytest.mark.unit


# Trimmed from the live record of E-MTAB-6819 (1344 samples in 4
# characteristics rows and 2 factor rows), keeping the exact nesting.
GROUPED_STUDY = {
    "accno": "E-MTAB-6819",
    "type": "submission",
    "section": {
        "accno": "s-E-MTAB-6819",
        "type": "Study",
        "subsections": [
            {
                "accno": "s-samples-factors-E-MTAB-6819",
                "type": "Samples",
                "attributes": [{"name": "Sample count", "value": "1344"}],
                "subsections": [
                    {
                        "accno": "exp_factor-E-MTAB-6819",
                        "type": "Experimental Factors",
                        "subsections": [
                            [
                                {
                                    "accno": "factors_0",
                                    "type": "Factors Table",
                                    "attributes": [
                                        {"name": "phenotype", "value": "naive"},
                                        {
                                            "name": "No. of Samples",
                                            "value": "2",
                                            "valqual": [
                                                {
                                                    "name": "url",
                                                    "value": "https://www.ebi.ac.uk/ena/browser/view/ERS2471192,ERS2471193",
                                                }
                                            ],
                                        },
                                    ],
                                }
                            ]
                        ],
                    },
                    {
                        "accno": "source_chars-E-MTAB-6819",
                        "type": "Source Characteristics",
                        "subsections": [
                            [
                                {
                                    "accno": "source_0",
                                    "type": "Characteristics Table",
                                    "attributes": [
                                        {"name": "phenotype", "value": "naive"},
                                        {
                                            "name": "single cell quality",
                                            "value": "OK",
                                        },
                                        {
                                            "name": "No. of Samples",
                                            "value": "2",
                                            "valqual": [
                                                {
                                                    "name": "url",
                                                    "value": "https://www.ebi.ac.uk/ena/browser/view/ERS2471194,ERS2471195",
                                                }
                                            ],
                                        },
                                    ],
                                }
                            ]
                        ],
                    },
                ],
            },
            {
                "accno": "s-assays-data-E-MTAB-6819",
                "type": "Assays and Data",
                "subsections": [
                    {
                        "accno": "mt-E-MTAB-6819",
                        "type": "MAGE-TAB Files",
                        "files": [
                            [
                                {
                                    "path": "E-MTAB-6819.sdrf.txt",
                                    "size": 1,
                                    "type": "file",
                                }
                            ]
                        ],
                    }
                ],
            },
        ],
    },
}

# Trimmed from the live record of E-GEOD-50874: 85 samples declared, and no
# grouped rows anywhere in the section tree.
UNGROUPED_STUDY = {
    "accno": "E-GEOD-50874",
    "type": "submission",
    "section": {
        "accno": "s-E-GEOD-50874",
        "type": "Study",
        "subsections": [
            {
                "accno": "s-samples-factors-E-GEOD-50874",
                "type": "Samples",
                "attributes": [{"name": "Sample count", "value": "85"}],
                "subsections": [
                    {
                        "accno": "source_chars-E-GEOD-50874",
                        "type": "Source Characteristics",
                        "attributes": [
                            {"name": "Organism", "value": "Homo sapiens"},
                            {"name": "Organism part", "value": "kidney tubule"},
                        ],
                    }
                ],
            },
            {
                "accno": "mt-E-GEOD-50874",
                "type": "MAGE-TAB Files",
                "files": [
                    [
                        {
                            "path": "E-GEOD-50874.sdrf.txt",
                            "size": 1,
                            "type": "file",
                        }
                    ]
                ],
            },
        ],
    },
}


def _tool(payload):
    tool = ArrayExpressRESTTool({"name": "arrayexpress_get_experiment_samples"})

    def fake_get(url, **kwargs):
        return SimpleNamespace(
            status_code=200,
            url=url,
            headers={"content-type": "application/json"},
            json=lambda: payload,
            raise_for_status=lambda: None,
        )

    tool.session = SimpleNamespace(get=fake_get)
    return tool


def test_the_experimental_factor_rows_are_reported():
    answer = _tool(GROUPED_STUDY).run({"experiment_id": "E-MTAB-6819"})

    assert answer["status"] == "success"
    factors = answer["experimental_factor_groups"]
    assert [row["phenotype"] for row in factors] == ["naive"]


def test_each_row_names_the_samples_it_stands_for():
    answer = _tool(GROUPED_STUDY).run({"experiment_id": "E-MTAB-6819"})

    assert answer["data"][0]["Sample Identifiers"] == ["ERS2471194", "ERS2471195"]
    assert answer["experimental_factor_groups"][0]["Sample Identifiers"] == [
        "ERS2471192",
        "ERS2471193",
    ]


def test_the_declared_sample_count_is_reported_beside_the_row_count():
    answer = _tool(GROUPED_STUDY).run({"experiment_id": "E-MTAB-6819"})

    assert answer["count"] == 1
    assert answer["declared_sample_count"] == 1344
    assert "group" in answer["note"]


def test_a_study_with_no_grouped_rows_says_so_instead_of_answering_nothing():
    answer = _tool(UNGROUPED_STUDY).run({"experiment_id": "E-GEOD-50874"})

    assert answer["status"] == "success"
    assert answer["data"] == []
    assert answer["declared_sample_count"] == 85
    assert answer["study_characteristics"] == [
        {"name": "Sample count", "value": "85"},
        {"name": "Organism", "value": "Homo sapiens"},
        {"name": "Organism part", "value": "kidney tubule"},
    ]
    assert "E-GEOD-50874.sdrf.txt" in answer["note"]
