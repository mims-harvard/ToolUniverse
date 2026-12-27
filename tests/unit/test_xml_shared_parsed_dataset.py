"""XMLDatasetTool instances that use the same file share one parsed tree.

DrugBank is ~1.5 GB of XML (several times that as an lxml tree) and 15 tool
definitions point at it. Each instance used to parse its own copy in __init__, so
memory scaled with the number of DrugBank tools used in a session (an eager load of
all of them exceeded 100 GB). The parsed tree is read-only, so it is now shared per
(file, record_xpath, namespaces); per-tool state must stay independent.

Uses a tiny synthetic XML file via `local_dataset_path` -- no network, no big data.

main arrived at the same sharing independently and went further (two caches, a
tree per path plus a record list per (path, xpath, namespaces), and a public
`clear_dataset_cache()`), so its implementation is the one that survived the
merge and these tests were moved onto it. One property went with the older
version: main keys the tree on the path alone, so a file REPLACED inside a live
process is served from the cache rather than re-parsed. That is deliberate --
these are static reference datasets -- and the test that asserted re-parsing
was dropped rather than quietly reinstated as a behaviour change here.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

pytestmark = pytest.mark.unit

NS = "http://www.drugbank.ca"


@pytest.fixture(autouse=True)
def _fresh_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path / "index-cache"))
    from tooluniverse.xml_tool import clear_dataset_cache

    clear_dataset_cache()
    yield
    clear_dataset_cache()


def _write(tmp_path, names=("Aspirin", "Ibuprofen"), filename="db.xml"):
    drugs = "".join(
        f"<drug><drugbank-id primary='true'>DB{i:05d}</drugbank-id>"
        f"<name>{n}</name><description>{n} description</description></drug>"
        for i, n in enumerate(names)
    )
    path = tmp_path / filename
    path.write_text(f'<drugbank xmlns="{NS}">{drugs}</drugbank>', encoding="utf-8")
    return str(path)


def _tool(path, record_xpath="db:drug", mappings=None, name="t"):
    from tooluniverse.xml_tool import XMLDatasetTool

    return XMLDatasetTool(
        {
            "name": name,
            "parameter": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            "settings": {
                "local_dataset_path": path,
                "record_xpath": record_xpath,
                "namespaces": {"db": NS},
                "search_fields": ["drug_name"],
                "field_mappings": mappings or {"drug_name": "db:name"},
            },
        }
    )


def test_same_file_and_settings_share_one_built_index(tmp_path):
    path = _write(tmp_path)
    a, b = _tool(path, name="a"), _tool(path, name="b")
    assert a.records == b.records == []  # no tree is held at all
    assert a.index.path == b.index.path
    assert a.index.count() == 2


def test_a_record_path_that_cannot_stream_still_parses(tmp_path):
    """Only a record element directly under the root can be streamed."""
    path = _write(tmp_path)
    a = _tool(path, record_xpath="db:drug")
    b = _tool(path, record_xpath="db:drug/db:name")
    assert a.index is not None and a.index.count() == 2
    assert b.index is None and len(b.records) == 2


def test_per_tool_field_mappings_and_caches_stay_independent(tmp_path):
    path = _write(tmp_path)
    a = _tool(path, mappings={"drug_name": "db:name"}, name="a")
    b = _tool(
        path,
        mappings={"drug_name": "db:name", "blurb": "db:description"},
        name="b",
    )
    # Both search drug_name, so one index serves both ...
    assert a.index.path == b.index.path
    ra = a.run({"query": "aspirin"})["data"]["results"][0]
    rb = b.run({"query": "aspirin"})["data"]["results"][0]
    assert ra["drug_name"] == "Aspirin"
    assert "blurb" not in ra  # ... but each tool extracts its own fields
    assert rb["blurb"] == "Aspirin description"
    assert a._record_cache == b._record_cache == []


def test_missing_file_still_yields_an_empty_tool_without_raising(tmp_path):
    tool = _tool(str(tmp_path / "does_not_exist.xml"))
    assert tool.records == []
