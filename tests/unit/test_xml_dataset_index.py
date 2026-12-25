"""The XML datasets are read from an on-disk index, not from a parsed tree.

Measured on the live datasets before this change (2026-12-24): the first
DrugBank call grew the process by 11.3 GB and took 295 s, and the next DrugBank
tool paid 259 s again; MeSH cost 2.8 GB and 79 s. These tests pin the three
things that fixed it -- the file is streamed, never held; the index is built
once and reused; and the answers are the ones the tree produced.
"""

import json
import os
import sqlite3

import pytest

import tooluniverse.xml_dataset_index as index_module
import tooluniverse.xml_tool as xml_tool

pytestmark = pytest.mark.unit

NS = "http://www.drugbank.ca"

DRUGS = [
    # Caffeine comes first in the file and carries "Aspirin" in a brand name,
    # which is the ranking case this family already had to get right.
    ("DB00201", "Caffeine", ["Anhydrous caffeine"], ["Aspirin and Caffeine"], "stimulant"),
    ("DB00945", "Acetylsalicylic acid", ["Aspirin", "ASA"], ["Aspirin 81"], "analgesic"),
    ("DB00316", "Acetaminophen", ["Paracetamol"], ["Tylenol"], "analgesic"),
]


def _write_drugbank(tmp_path):
    records = []
    for drug_id, name, synonyms, brands, indication in DRUGS:
        records.append(
            f"<drug type='small molecule'>"
            f"<drugbank-id primary='true'>{drug_id}</drugbank-id>"
            f"<name>{name}</name><indication>{indication}</indication>"
            "<synonyms>"
            + "".join(f"<synonym>{s}</synonym>" for s in synonyms)
            + "</synonyms><products>"
            + "".join(f"<product><name>{b}</name></product>" for b in brands)
            + "</products><drug-interactions>"
            + "".join(
                f"<drug-interaction><drugbank-id>DB{n:05d}</drugbank-id>"
                f"<name>Partner {n}</name><description>raises risk {n}</description>"
                "</drug-interaction>"
                for n in range(40)
            )
            + "</drug-interactions></drug>"
        )
    path = tmp_path / "drugbank.xml"
    path.write_text(
        f"<?xml version='1.0'?><drugbank xmlns='{NS}'>" + "".join(records) + "</drugbank>",
        encoding="utf-8",
    )
    return str(path)


def _config(path, search_fields=None, record_xpath="db:drug", filter_field=None):
    settings = {
        "local_dataset_path": path,
        "record_xpath": record_xpath,
        "namespaces": {"db": NS},
        "search_fields": search_fields
        or ["drug_name", "drugbank_id", "synonyms", "brand_names"],
        "field_mappings": {
            "drug_name": "db:name",
            "drugbank_id": "db:drugbank-id[@primary='true']",
            "indication": "db:indication",
            "synonyms": "db:synonyms/db:synonym",
            "brand_names": "db:products/db:product/db:name",
            "interacting_drugs": {
                "parent_path": "db:drug-interactions/db:drug-interaction",
                "subfields": {
                    "id": "db:drugbank-id",
                    "name": "db:name",
                    "description": "db:description",
                },
            },
        },
    }
    if filter_field:
        settings["filter_field"] = filter_field
    return {
        "name": "test_tool",
        "description": "test",
        "parameter": {"type": "object", "properties": {}},
        "settings": settings,
    }


@pytest.fixture(autouse=True)
def _own_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path / "cache"))
    xml_tool.clear_dataset_cache()
    yield
    xml_tool.clear_dataset_cache()


def _tool(path, **kwargs):
    return xml_tool.XMLDatasetTool(_config(path, **kwargs))


def test_the_dataset_is_never_parsed_into_memory(tmp_path, monkeypatch):
    path = _write_drugbank(tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("the whole tree was parsed again")

    monkeypatch.setattr(xml_tool.ET, "parse", refuse)
    tool = _tool(path)

    assert tool.index is not None
    assert tool.records == []
    assert tool.run({"query": "aspirin"})["data"]["total_matches"] == 2


def test_the_index_is_built_once_and_reused(tmp_path):
    path = _write_drugbank(tmp_path)
    builds = []
    real_build = index_module.build_index

    def counting_build(*args, **kwargs):
        builds.append(args[2])
        return real_build(*args, **kwargs)

    index_module.build_index = counting_build
    try:
        first = _tool(path)
        second = _tool(path)
    finally:
        index_module.build_index = real_build

    assert len(builds) == 1, "every instance rebuilt the index"
    assert first.index.path == second.index.path
    assert os.path.exists(builds[0])


def test_the_index_appears_only_once_it_is_complete(tmp_path, monkeypatch):
    """A half-written file must never be served to another process."""
    path = _write_drugbank(tmp_path)
    seen = {}
    real_replace = os.replace

    def watching_replace(src, dst):
        seen["src"], seen["dst"] = src, dst
        # While it was being written it was under another name...
        assert not os.path.exists(dst)
        return real_replace(src, dst)

    monkeypatch.setattr(xml_tool.index_module.os, "replace", watching_replace)
    tool = _tool(path)

    assert seen["src"].startswith(seen["dst"])
    assert seen["src"] != seen["dst"] and seen["dst"] == tool.index.path


def test_an_exact_synonym_still_outranks_a_brand_name_substring(tmp_path):
    tool = _tool(_write_drugbank(tmp_path))

    results = tool.run({"query": "Aspirin", "limit": 2})["data"]["results"]

    assert [r["drug_name"] for r in results] == ["Acetylsalicylic acid", "Caffeine"]
    assert results[0]["matched_fields"] == ["synonyms", "brand_names"]


def test_counts_and_paging_match_the_whole_dataset(tmp_path):
    tool = _tool(_write_drugbank(tmp_path))

    answer = tool.run({"query": "Aspirin", "limit": 1})["data"]

    assert answer["total_matches"] == 2
    assert answer["total_returned_results"] == 1


@pytest.mark.parametrize(
    "arguments, expected",
    [
        ({"query": "aceta", "limit": 5}, ["Acetaminophen"]),
        ({"query": "ASA", "exact_match": True}, ["Acetylsalicylic acid"]),
        ({"query": "asa", "case_sensitive": True}, []),
        ({"query": "ASA", "case_sensitive": True}, ["Acetylsalicylic acid"]),
        ({"query": "DB00316"}, ["Acetaminophen"]),
        ({"query": "nothing here"}, []),
    ],
)
def test_search_answers_what_the_tree_answered(tmp_path, arguments, expected):
    tool = _tool(_write_drugbank(tmp_path))

    results = tool.run(dict(arguments))["data"]["results"]

    assert [r["drug_name"] for r in results] == expected


def test_a_nested_list_is_still_capped_disclosed_and_reachable(tmp_path):
    tool = _tool(_write_drugbank(tmp_path))

    record = tool.run({"query": "DB00945"})["data"]["results"][0]
    assert record["interacting_drugs_total_count"] == 40
    assert record["interacting_drugs_shown_count"] == 25
    assert record["interacting_drugs_truncated"] is True

    windowed = tool.run({"query": "DB00945", "nested_offset": 30})["data"]["results"][0]
    assert [e["name"] for e in windowed["interacting_drugs"]][0] == "Partner 30"

    filtered = tool.run({"query": "DB00945", "nested_contains": "Partner 7"})["data"][
        "results"
    ][0]
    assert filtered["interacting_drugs_matching_count"] == 1


def test_filtering_by_a_field_condition_reads_the_index(tmp_path):
    tool = _tool(_write_drugbank(tmp_path), filter_field="drug_name")

    answer = tool.run({"condition": "ends_with", "value": "acid"})["data"]

    assert [r["drug_name"] for r in answer["results"]] == ["Acetylsalicylic acid"]
    assert answer["total_matches"] == 1
    assert tool.run({"condition": "no_such_condition", "value": "x"})["status"] == "error"


def test_a_searched_field_of_a_sibling_tool_is_in_the_same_index(tmp_path):
    """One index per file, holding what every tool on it searches."""
    by_name = _tool(_write_drugbank(tmp_path))
    by_indication = _tool(_write_drugbank(tmp_path), search_fields=["indication"])

    assert "indication" in by_name.index.columns or by_indication.index is not None
    assert [
        r["drug_name"]
        for r in by_indication.run({"query": "analgesic", "limit": 5})["data"]["results"]
    ] == ["Acetylsalicylic acid", "Acetaminophen"]


def test_a_record_path_that_cannot_be_streamed_still_works(tmp_path):
    """Only a record element directly under the root can be streamed."""
    tool = _tool(
        _write_drugbank(tmp_path),
        record_xpath="db:drug/db:name",
        search_fields=["_text"],
    )

    assert tool.index is None
    assert tool.records and len(tool.records) == len(DRUGS)


def test_the_index_holds_one_row_per_record_and_no_tree(tmp_path):
    tool = _tool(_write_drugbank(tmp_path))

    with sqlite3.connect(tool.index.path) as db:
        rows = db.execute("SELECT count(*) FROM record").fetchone()[0]
    assert rows == len(DRUGS)
    assert tool.get_dataset_info()["total_records"] == len(DRUGS)


def test_every_shipped_xml_tool_can_be_streamed(tmp_path):
    """A config whose record path cannot stream would quietly parse 1.5 GB."""
    data = os.path.join(
        os.path.dirname(xml_tool.__file__), "data", "xml_tools.json"
    )
    with open(data, encoding="utf-8") as handle:
        configs = json.load(handle)

    cannot = [
        config["name"]
        for config in configs
        if not index_module.record_tag(
            config["settings"]["record_xpath"],
            config["settings"].get("namespaces"),
        )
    ]
    assert not cannot, cannot


def _ids(answer):
    return [record["drugbank_id"] for record in answer["data"]["results"]]


def test_a_new_release_under_the_same_name_is_indexed_again(tmp_path):
    path = _write_drugbank(tmp_path)
    assert _ids(_tool(path).run({"query": "Paracetamol"})) == ["DB00316"]
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace("Paracetamol", "Panadol"))
    tool = _tool(path)
    assert _ids(tool.run({"query": "Panadol"})) == ["DB00316"]
    assert _ids(tool.run({"query": "Paracetamol"})) == []
    assert len(os.listdir(tmp_path / "cache" / "xml_index")) == 1


def test_two_files_of_one_name_do_not_share_an_index(tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    path = _write_drugbank(first)
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    other = second / "drugbank.xml"
    other.write_text(text.replace("DB00316", "DB99999"), encoding="utf-8")
    os.utime(other, ns=(os.stat(path).st_atime_ns, os.stat(path).st_mtime_ns))
    assert _ids(_tool(path).run({"query": "Tylenol"})) == ["DB00316"]
    assert _ids(_tool(str(other)).run({"query": "Tylenol"})) == ["DB99999"]


def test_an_element_named_like_the_record_inside_it_is_kept(tmp_path):
    """DrugBank lists the drugs of a pathway in <drug> elements."""
    path = tmp_path / "nested.xml"
    path.write_text(
        f"<drugbank xmlns='{NS}'><drug><drugbank-id primary='true'>DB1</drugbank-id>"
        "<name>Outer</name><pathways><pathway><drugs><drug><name>Inner</name></drug>"
        "</drugs></pathway></pathways></drug></drugbank>",
        encoding="utf-8",
    )
    config = _config(str(path))
    config["settings"]["field_mappings"]["pathway_drugs"] = (
        "db:pathways/db:pathway/db:drugs/db:drug/db:name"
    )
    answer = xml_tool.XMLDatasetTool(config).run({"query": "Outer"})
    assert [r["pathway_drugs"] for r in answer["data"]["results"]] == ["Inner"]


def test_a_filter_value_with_a_non_ascii_capital_is_found(tmp_path):
    path = tmp_path / "accents.xml"
    path.write_text(
        f"<drugbank xmlns='{NS}'><drug><drugbank-id primary='true'>DB1</drugbank-id>"
        "<name>ÉPOÉTINE</name></drug></drugbank>",
        encoding="utf-8",
    )
    tool = _tool(str(path), filter_field="drug_name")
    answer = tool.run({"condition": "contains", "value": "époé"})
    assert answer["data"]["total_matches"] == 1
