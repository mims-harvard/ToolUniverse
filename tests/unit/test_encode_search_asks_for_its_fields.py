"""ENCODE searches ask for the fields they declare, not the whole web record.

Measured on origin/main with ``{"assay_title": "TF ChIP-seq", "limit": 25}``:
57,949 characters of records, of which ``replicates`` was 27,850 (48.1%) and
``files`` 13,921 (24.0%). Inside ``replicates`` sat 11,396 characters of
organism blocks across 88 occurrences with only two distinct values -- 44 times
``{"scientific_name": "Homo sapiens"}`` and 44 times the full 159-character
organism record at ``replicates[].library.biosample.applied_modifications[]
.modified_site_by_target_id.organism``. At the hosted service's 50,000-character
cap only 22 of the 25 records fitted.

ENCODE's ``/search/`` honours repeated ``field=`` parameters, so the fix is
server-side: each record type asks for exactly the fields its own
``return_schema`` declares and the rest is never sent. Nothing a caller was
promised goes missing -- ``test_the_default_list_is_every_field_the_tool_
declares`` checks that against the config -- and ``fields`` puts ENCODE's whole
record, or any subset, back within reach.

The fake ENCODE below projects its records the way the live service does, so
these tests fail on a build that sends no ``field=``: the record comes back
whole, duplicated organism block and all.
"""

import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest

from tooluniverse.encode_tool import ENCODESearchTool

pytestmark = pytest.mark.unit

_ORGANISM = {
    "@id": "/organisms/human/",
    "@type": ["Organism", "Item"],
    "name": "human",
    "schema_version": "6",
    "scientific_name": "Homo sapiens",
    "status": "released",
    "taxon_id": "9606",
    "uuid": "7745b647-ff15-4ff3-9ced-b897d4e2983c",
}

# One record as ENCODE's /search/ serves it with no field= parameter.
_EXPERIMENT = {
    "@id": "/experiments/ENCSR054ZMK/",
    "@type": ["Experiment", "Dataset", "Item"],
    "accession": "ENCSR054ZMK",
    "assay_term_name": "ChIP-seq",
    "assay_title": "TF ChIP-seq",
    "award": {"project": "ENCODE"},
    "biosample_ontology": {"term_name": "HepG2", "classification": "cell line"},
    "biosample_summary": "Homo sapiens HepG2",
    "dbxrefs": [],
    "description": "NR2F2 ChIP-seq on HepG2 cells",
    "files": [{"@id": "/files/ENCFF032VKB/"}],
    "lab": {"title": "Michael Snyder, Stanford"},
    "related_series": [],
    "replicates": [
        {
            "@id": "/replicates/0f6ec97e/",
            "antibody": {"accession": "ENCAB000AJH"},
            "biological_replicate_number": 1,
            "technical_replicate_number": 1,
            "library": {
                "biosample": {
                    "accession": "ENCBS825SFH",
                    "age_display": "15 years",
                    "life_stage": "child",
                    "organism": {"scientific_name": "Homo sapiens"},
                    "applied_modifications": [
                        {"modified_site_by_target_id": {"organism": dict(_ORGANISM)}}
                    ],
                }
            },
        }
    ],
    "status": "released",
    "target": {
        "@id": "/targets/NR2F2-human/",
        "label": "NR2F2",
        "genes": [{"symbol": "NR2F2"}],
    },
    "audit": {"WARNING": [{"category": "mild audit"}]},
}

_UI_BLOCKS = {
    "@context": "/terms/",
    "columns": {"accession": {"title": "Accession"}},
    "facets": [{"field": "assay_title", "terms": [{"key": "TF ChIP-seq"}]}],
    "filters": [],
    "sort": {},
}


def _project(value, paths):
    """Keep only `paths` of a record, the way ENCODE's `field=` does."""
    if not isinstance(value, dict):
        return value
    kept = {}
    for key, child in value.items():
        here = [p for p in paths if p == key or p.startswith(key + ".")]
        if not here:
            continue
        if any(p == key for p in here):
            kept[key] = child
            continue
        deeper = [p.split(".", 1)[1] for p in here]
        if isinstance(child, list):
            kept[key] = [_project(item, deeper) for item in child]
        else:
            kept[key] = _project(child, deeper)
    return kept


class _FakeEncode:
    """Records each request and answers it the way /search/ would."""

    def __init__(self, record):
        self.record = record
        self.requests = []

    def __call__(self, url, headers=None, timeout=30):
        query = parse_qs(urlparse(url).query)
        self.requests.append(query)
        fields = query.get("field")
        if fields:
            # ENCODE always returns @id and @type, whatever was asked for.
            record = _project(self.record, set(fields) | {"@id", "@type"})
        else:
            record = dict(self.record)
        return {"@graph": [record], "total": 1, "title": "Search", **_UI_BLOCKS}


def _config(name):
    path = Path(__file__).parents[2] / "src/tooluniverse/data/encode_tools.json"
    for item in json.loads(path.read_text()):
        if item["name"] == name:
            return item
    raise AssertionError(f"{name} not in encode_tools.json")


def _declared_paths(name):
    """Every leaf the tool's return_schema declares for one record."""
    properties = _config(name)["return_schema"]["oneOf"][0]["properties"]["@graph"][
        "items"
    ]["properties"]

    def walk(props, prefix=""):
        out = []
        for key, prop in props.items():
            path = prefix + key
            nested = prop.get("properties")
            if prop.get("type") == "array" and isinstance(prop.get("items"), dict):
                nested = prop["items"].get("properties")
            if nested:
                out += walk(nested, path + ".")
            else:
                out.append(path)
        return out

    return set(walk(properties))


def _search(name, arguments, record=None):
    encode = _FakeEncode(record if record is not None else _EXPERIMENT)
    tool = ENCODESearchTool(_config(name))
    with patch("tooluniverse.encode_tool._http_get", side_effect=encode):
        return tool.run(arguments), encode


def test_the_duplicated_organism_record_is_never_asked_for():
    result, encode = _search(
        "ENCODE_search_experiments", {"assay_title": "TF ChIP-seq", "limit": 25}
    )

    biosample = result["data"]["@graph"][0]["replicates"][0]["library"]["biosample"]
    assert "applied_modifications" not in biosample
    assert "7745b647-ff15-4ff3-9ced-b897d4e2983c" not in json.dumps(result)
    # The organism of the replicate is still there -- it is the one copy that
    # carried information.
    assert biosample["organism"] == {"scientific_name": "Homo sapiens"}
    # And the bytes were never sent, rather than pruned on arrival.
    asked = encode.requests[0].get("field", [])
    assert not any("applied_modifications" in field for field in asked)


def test_the_record_still_carries_everything_else_it_promised():
    result, _ = _search(
        "ENCODE_search_experiments", {"assay_title": "TF ChIP-seq", "limit": 25}
    )
    record = result["data"]["@graph"][0]

    assert record["accession"] == "ENCSR054ZMK"
    assert record["target"]["label"] == "NR2F2"
    assert record["biosample_ontology"]["term_name"] == "HepG2"
    assert record["description"] == "NR2F2 ChIP-seq on HepG2 cells"
    assert record["files"] == [{"@id": "/files/ENCFF032VKB/"}]
    assert record["lab"]["title"] == "Michael Snyder, Stanford"
    assert record["status"] == "released"
    replicate = record["replicates"][0]
    assert replicate["antibody"]["accession"] == "ENCAB000AJH"
    assert replicate["biological_replicate_number"] == 1
    assert replicate["library"]["biosample"]["accession"] == "ENCBS825SFH"


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("ENCODE_search_experiments", {"assay_title": "TF ChIP-seq"}),
        ("ENCODE_list_files", {"file_type": "fastq"}),
        ("ENCODE_search_biosamples", {"biosample_type": "cell line"}),
    ],
)
def test_the_default_list_is_every_field_the_tool_declares(name, arguments):
    # A narrower list than the declaration would be a new silent omission, and
    # a declaration wider than the list would be a false promise. The two must
    # agree, for each record type's own field names.
    _, encode = _search(name, arguments)
    asked = set(encode.requests[0]["field"])

    for declared in _declared_paths(name):
        assert any(
            declared == field
            or declared.startswith(field + ".")
            or field.startswith(declared + ".")
            for field in asked
        ), f"{name} declares {declared} but never asks for it"


def test_the_answer_says_which_fields_it_asked_for():
    result, encode = _search(
        "ENCODE_search_experiments", {"assay_title": "TF ChIP-seq"}
    )

    assert result["query"]["field"] == encode.requests[0]["field"]
    assert "query.field" in result["metadata"]["fields_note"]


def test_a_caller_can_ask_for_encodes_whole_record():
    result, encode = _search(
        "ENCODE_search_experiments", {"assay_title": "TF ChIP-seq", "fields": "*"}
    )

    assert "field" not in encode.requests[0]
    biosample = result["data"]["@graph"][0]["replicates"][0]["library"]["biosample"]
    assert (
        biosample["applied_modifications"][0]["modified_site_by_target_id"]["organism"][
            "uuid"
        ]
        == "7745b647-ff15-4ff3-9ced-b897d4e2983c"
    )
    assert "whole web-UI record" in result["metadata"]["fields_note"]


def test_a_caller_can_name_their_own_fields():
    result, encode = _search(
        "ENCODE_search_experiments",
        {"assay_title": "TF ChIP-seq", "fields": ["accession", "target.label"]},
    )

    assert encode.requests[0]["field"] == ["accession", "target.label"]
    assert result["data"]["@graph"][0] == {
        "@id": "/experiments/ENCSR054ZMK/",
        "@type": ["Experiment", "Dataset", "Item"],
        "accession": "ENCSR054ZMK",
        "target": {"label": "NR2F2"},
    }


def test_fields_is_not_sent_as_a_search_filter():
    # `fields` names columns, not records. Sent as a facet it would be an
    # unknown one, and ENCODE answers an unknown facet with no results at all.
    _, encode = _search(
        "ENCODE_search_experiments",
        {"assay_title": "TF ChIP-seq", "fields": ["accession"]},
    )

    assert "fields" not in encode.requests[0]


def test_the_search_ui_blocks_are_still_stripped_when_fields_are_asked_for():
    # ENCODE sends `columns` back precisely when field= is used, so the
    # existing stripping has to keep running.
    result, _ = _search("ENCODE_search_experiments", {"assay_title": "TF ChIP-seq"})

    for key in ("columns", "facets", "filters", "sort", "@context"):
        assert key not in result["data"]
    assert result["data"]["total"] == 1
    assert "audit" not in result["data"]["@graph"][0]
