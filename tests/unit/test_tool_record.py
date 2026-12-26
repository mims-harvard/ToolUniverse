"""A packed tool config must read exactly like the dict it stands for."""

import asyncio
import copy
import json
import marshal
import os
import pickle
import pprint
import signal
import threading
import time
from typing import Any, Dict

import pytest
import yaml

from tooluniverse import execute_function, tool_finder_embedding, tool_record
from tooluniverse.execute_function import ToolUniverse
from tooluniverse.smcp import SMCP
from tooluniverse.tool_finder_embedding import ToolFinderEmbedding
from tooluniverse.tool_finder_jev import ToolFinderJev
from tooluniverse.tool_record import (
    ToolRecord,
    _Mapped,
    _Packed,
    copy_fields,
    is_filled,
    pack_records,
    peek,
    snapshot,
)

pytestmark = pytest.mark.unit

SCHEMA = {
    "type": "object",
    "properties": {"n": {"type": ["number", "null"], "minimum": 0.5}, "é": {}},
    "required": ["n"],
}


def plain():
    return {
        "name": "T",
        "return_schema": copy.deepcopy(SCHEMA),
        "parameter": {"type": "object", "properties": {"q": {"type": "string"}}},
        "test_examples": [{"q": "é"}, {"q": None}],
        "anything a user adds": {"a": [1, 2.5, True, None]},
        "empty": {},
        "last": ["x"],
    }


NESTED = [k for k, v in plain().items() if v and type(v) in (dict, list)]


def record():
    made = pack_records([plain()])[0]
    assert packed_keys(made) == NESTED
    return made


def mapped_record():
    """The same one as it comes out of the prepared catalogue file."""
    made = ToolRecord(plain())
    for key in NESTED:
        # What follows a value in the file is not its concern.
        block = b"before" + marshal.dumps(made[key]) + marshal.dumps(["next"])
        dict.__setitem__(made, key, _Mapped(memoryview(block), len(b"before")))
    assert packed_keys(made) == NESTED
    return made


KINDS = pytest.mark.parametrize("record", [record, mapped_record])


def packed_keys(config):
    return [k for k, v in dict.items(config) if isinstance(v, _Packed)]


def is_packed(config, key="return_schema"):
    return isinstance(dict.get(config, key), _Packed)


def holds_packed(value):
    """A packed value prints and compares as what it holds, so look at the types."""
    if isinstance(value, _Packed):
        return True
    if isinstance(value, dict):
        return any(map(holds_packed, dict.values(value)))
    return isinstance(value, (list, tuple)) and any(map(holds_packed, value))


def merged(config):
    out = {"name": "default", "extra": 1}
    out.update(config)
    return out


READS = {
    "getitem": lambda c: c["return_schema"],
    "get": lambda c: c.get("return_schema"),
    "get default": lambda c: c.get("absent", 3),
    "len": len,
    "keys": lambda c: list(c.keys()),
    "iter": list,
    "contains": lambda c: "return_schema" in c,
    "items": lambda c: list(c.items()),
    "values": lambda c: list(c.values()),
    "dict()": dict,
    "splat": lambda c: {**c},
    "keywords": lambda c: (lambda **k: k)(**c),
    "update": merged,
    "or": lambda c: c | {"z": 1},
    "ror": lambda c: {"z": 1} | c,
    "copy": lambda c: c.copy(),
    "copy.copy": copy.copy,
    "deepcopy": lambda c: dict(copy.deepcopy(c)),
    "pickle": lambda c: pickle.loads(pickle.dumps(c)),
    "json": json.dumps,
    "json indented": lambda c: json.dumps(c, indent=2),
    "json sorted": lambda c: json.dumps(c, sort_keys=True, indent=2),
    "yaml safe": yaml.safe_dump,
    "yaml": yaml.dump,
    "repr": repr,
    "str": str,
    "pprint": pprint.pformat,
    "%": lambda c: "%(parameter)s" % c,
    "pop": lambda c: (c.pop("return_schema"), dict(c)),
    "popitem": lambda c: (c.popitem(), c.popitem(), dict(c)),
    "setdefault": lambda c: c.setdefault("return_schema", {}),
    "setdefault absent": lambda c: (c.setdefault("absent", [1]), dict(c)),
    "delete": lambda c: (c.__delitem__("parameter"), dict(c)),
    "snapshot": snapshot,
    "peek": lambda c: [peek(c, k, 0) for k in (*c, "absent")],
    "is_filled": lambda c: [is_filled(c, k) for k in (*c, "absent")],
    "copy_fields": lambda c: copy_fields(c, ["parameter", "name", "absent"]),
}


@KINDS
@pytest.mark.parametrize("read", READS.values(), ids=READS.keys())
def test_every_way_of_reading_gives_what_a_dict_gives(read, record):
    expected, seen = read(plain()), read(record())
    assert seen == expected
    assert repr(seen) == repr(expected)
    assert not holds_packed(seen)


@KINDS
def test_equality_holds_in_both_directions(record):
    assert record() == plain() and plain() == record() and record() == record()
    for key in NESTED:
        other = {**plain(), key: ["other"]}
        assert record() != other and other != record()
        assert record() != pack_records([other])[0]


@KINDS
def test_pydantic_writes_the_schema_and_not_its_storage(record):
    from pydantic import BaseModel

    class Reply(BaseModel):
        result: object

    reply = Reply(result=[record()])
    assert is_packed(reply.result[0])
    assert json.loads(reply.model_dump_json()) == {"result": [plain()]}
    assert reply.model_dump() == {"result": [plain()]}


@KINDS
def test_a_model_that_holds_a_record_gives_the_schema_to_its_readers(record):
    from pydantic import BaseModel

    class Holder(BaseModel):
        tool: Dict[str, Any]

    class Parts(BaseModel):
        return_schema: Dict[str, Any]

    held = Holder(tool=record())
    parts = Parts.model_validate(record())
    assert held.tool == plain() and parts.return_schema == plain()["return_schema"]
    assert not holds_packed([held.tool, parts.return_schema])


@KINDS
def test_a_change_to_a_nested_value_stays_in_the_record(record):
    config = record()
    config["return_schema"]["title"] = "changed"
    config.get("test_examples").append({"q": "new"})
    assert config["return_schema"]["title"] == "changed"
    written = json.loads(json.dumps(config))
    assert written["return_schema"]["title"] == "changed"
    assert written["test_examples"][-1] == {"q": "new"}


def test_reading_one_value_leaves_the_others_packed():
    config = record()
    assert config["parameter"] == plain()["parameter"]
    assert packed_keys(config) == [k for k in NESTED if k != "parameter"]


@KINDS
def test_a_snapshot_is_the_same_before_and_after_reading(record):
    """The cache of tool instances takes a digest of it to notice changes."""
    config = record()
    before = marshal.dumps(config.snapshot(), 2)
    assert packed_keys(config) == NESTED
    config.unpack()
    assert marshal.dumps(config.snapshot(), 2) == before
    config["parameter"]["properties"]["q"]["maxLength"] = 5
    assert marshal.dumps(config.snapshot(), 2) != before


def test_records_with_equal_values_do_not_share_them_once_read():
    one, other = pack_records([plain(), plain()])
    assert dict.get(one, "parameter") is dict.get(other, "parameter")
    one["parameter"]["title"] = "mine"
    assert other["parameter"] == plain()["parameter"]


@KINDS
def test_copies_are_independent_and_leave_the_record_packed(record):
    config = record()
    for made in (
        snapshot(config),
        copy.deepcopy(config),
        copy_fields(config, NESTED),
        {key: peek(config, key) for key in NESTED},
    ):
        made["return_schema"]["title"] = "mine"
    assert packed_keys(config) == NESTED
    assert config["return_schema"] == SCHEMA


@KINDS
def test_printing_and_comparing_leave_the_record_packed(record):
    config = record()
    assert repr(config) and str(config) and config == plain() and config != {}
    assert packed_keys(config) == NESTED


class Special(dict):
    """marshal takes only plain dicts."""


@pytest.mark.parametrize(
    "value",
    [None, {}, [], "text", 3, ("a",), Special(a=1), {"a": Special(b=1)}, [object()]],
)
def test_a_value_that_cannot_be_packed_is_left_alone(value):
    config = pack_records([{"name": "T", "return_schema": value}])[0]
    assert dict.get(config, "return_schema") is value


def test_a_reader_that_comes_second_gets_the_value_of_the_first():
    """Two threads found the value packed; the first has put its own in place."""
    config = record()
    packed = dict.get(config, "return_schema")
    config["return_schema"]["title"] = "changed"
    assert config._unpack_one("return_schema", packed)["title"] == "changed"


@pytest.fixture(scope="module")
def universe():
    return ToolUniverse(load_workspace=False)


@pytest.fixture
def catalogue(universe):
    """A few hundred tools, freshly loaded."""
    universe.load_tools(categories=["uniprot", "tool_finder", "compact_mode", "gwas"])
    assert sum(is_packed(tool, "parameter") for tool in universe.all_tools) > 20
    return universe


def run(tu, name, **arguments):
    answer = tu.run_one_function(
        {"name": name, "arguments": arguments}, use_cache=False
    )
    assert "error" not in answer
    return answer


PASSES = {
    "specification": lambda tu, names: tu.get_tool_specification_by_names(names),
    "openai": lambda tu, names: tu.get_tool_specification_by_names(names, "openai"),
    "prompts": lambda tu, names: tu.prepare_tool_prompts(tu.all_tools),
    "prompt": lambda tu, names: tu.tool_specification(names[0], return_prompt=True),
    "full descriptions": lambda tu, names: tu.refresh_tool_name_desc(
        enable_full_desc=True
    ),
    "deep copy": lambda tu, names: tu.return_all_loaded_tools(),
    "search": lambda tu, names: (
        tu.callable_functions.pop("Tool_Finder_Keyword", None)
        or tu.init_tool(
            tu.all_tool_dict["Tool_Finder_Keyword"], add_to_cache=False
        )._build_tool_index(tu.all_tools)
    ),
    "jev search": lambda tu, names: ToolFinderJev({"name": "jev"}, tu)._ensure_index(
        tu.all_tools
    ),
    "list custom": lambda tu, names: run(
        tu, "list_tools", mode="custom", fields=["parameter", "return_schema"]
    ),
    "list summary": lambda tu, names: run(tu, "list_tools", mode="summary"),
    "info": lambda tu, names: run(tu, "get_tool_info", tool_names=names[:20]),
}


@pytest.mark.parametrize("look", PASSES.values(), ids=PASSES.keys())
def test_looking_at_every_tool_leaves_the_catalogue_packed(catalogue, look):
    # Every tool but those that do the looking, and those without inputs.
    kept = [
        tool
        for tool in catalogue.all_tools
        if tool.get("category") in ("uniprot", "gwas")
        and (dict.get(tool, "parameter").load().get("properties"))
    ]
    before = [packed_keys(tool) for tool in kept]
    look(catalogue, [t["name"] for t in kept])
    assert [packed_keys(tool) for tool in kept] == before


def test_an_mcp_server_that_offers_every_tool_leaves_them_packed():
    server = SMCP(tool_categories=["uniprot"], search_enabled=False)
    tools = [t for t in server.tooluniverse.all_tools if t.get("category") == "uniprot"]
    assert len(server._exposed_tools) >= len(tools) > 5
    assert all(is_packed(tool, "parameter") for tool in tools)
    assert all(is_packed(tool, "mcp_annotations") for tool in tools)


def test_custom_listing_pages_and_names_the_fields_that_no_tool_has(catalogue):
    ask = {"mode": "custom", "fields": ["name", "parameter", "category", "nonsense"]}
    everything = run(catalogue, "list_tools", **ask)
    page = run(catalogue, "list_tools", **ask, limit=3, offset=2)
    assert everything["total_tools"] == page["total_tools"] == len(everything["tools"])
    assert page["tools"] == everything["tools"][2:5]
    assert (page["has_more"], page["next_offset"]) == (True, 5)
    assert everything["unknown_fields"] == page["unknown_fields"] == ["nonsense"]
    for tool in everything["tools"]:
        assert tool["parameter"] == catalogue.all_tool_dict[tool["name"]]["parameter"]


def test_the_embedding_finder_does_not_ask_for_text_it_drops(catalogue, monkeypatch):
    class Reached(Exception):
        pass

    def stop(text):
        raise Reached

    asked = []
    monkeypatch.setattr(
        catalogue,
        "refresh_tool_name_desc",
        lambda **how: (
            asked.append(how) or ToolUniverse.refresh_tool_name_desc(catalogue, **how)
        ),
    )
    # What follows needs a model or its saved output.
    monkeypatch.setattr(tool_finder_embedding, "get_md5", stop)
    finder = ToolFinderEmbedding.__new__(ToolFinderEmbedding)
    finder._embed_provider = finder.trust_remote_code = finder.document_prompt = None
    with pytest.raises(Reached):
        finder.load_tool_desc_embedding(catalogue, exclude_names=["list_tools"])
    assert not asked[0].get("enable_full_desc")
    assert set(finder.tool_name) == set(catalogue.all_tool_dict) - {"list_tools"}


def limited(tu, name, accepted, refused):
    """The limits of `size` wherever they show, after checking that they hold."""
    assert tu._validate_parameters(name, {"accession": "P05067", **accepted}) is None
    error = tu._validate_parameters(name, {"accession": "P05067", **refused})
    assert error is not None and "size" in str(error)
    shown = [
        run(tu, "get_tool_info", tool_names=name)["parameter"],
        run(tu, "get_tool_info", tool_names=[name, "list_tools"])["tools"][0][
            "parameter"
        ],
        run(tu, "list_tools", mode="custom", fields=["parameter"])["tools"][
            list(tu.all_tool_dict).index(name)
        ]["parameter"],
        tu.tool_specification(name, format="openai")["parameters"],
        tu.tool_specification(name, return_prompt=True)["parameter"],
    ]
    return [schema["properties"]["size"]["maximum"] for schema in shown]


NAME = "UniProt_get_entry_by_accession"


def test_a_limit_set_on_a_loaded_config_holds_and_shows_everywhere(catalogue):
    """A service that runs ToolUniverse tightens configs in place after loading."""
    config = catalogue.all_tool_dict[NAME]
    # Searched and described before, so that anything remembered would be old.
    run(catalogue, "get_tool_info", tool_names=NAME)
    assert is_packed(config, "parameter")
    config["parameter"]["properties"]["size"] = {"type": "integer", "maximum": 100}
    assert limited(catalogue, NAME, {"size": 100}, {"size": 101}) == [100] * 5
    # Once more, now that the config is unpacked and its limit was used.
    catalogue.all_tool_dict[NAME]["parameter"]["properties"]["size"]["maximum"] = 7
    assert limited(catalogue, NAME, {"size": 7}, {"size": 8}) == [7] * 5
    in_list = next(tool for tool in catalogue.all_tools if tool["name"] == NAME)
    assert in_list is config


def listed(server):
    tools = asyncio.run(server.list_tools())
    tool = next(tool for tool in tools if tool.name == NAME)
    return json.dumps(tool.to_mcp_tool().inputSchema["properties"]["size"])


def test_a_limit_set_before_the_mcp_server_starts_is_listed():
    tu = ToolUniverse(load_workspace=False)
    tu.load_tools(categories=["uniprot"])
    properties = tu.all_tool_dict[NAME]["parameter"]["properties"]
    properties["size"] = {
        "type": "integer",
        "maximum": 100,
        "description": "At most 100",
    }
    server = SMCP(tooluniverse_config=tu, search_enabled=False)
    assert "At most 100" in listed(server)


def test_a_replaced_file_reader_is_still_the_one_that_is_asked(monkeypatch):
    """The other way in which such a service changes configs."""
    original = execute_function.read_json_list

    def read(path):
        tools = original(path)
        for tool in tools:
            if tool["name"] == NAME:
                size = {"type": "integer", "maximum": 100}
                tool["parameter"]["properties"]["size"] = size
        return tools

    monkeypatch.setattr(execute_function, "read_json_list", read)
    tu = ToolUniverse(load_workspace=False)
    tu.load_tools(categories=["uniprot", "compact_mode"])
    assert is_packed(tu.all_tool_dict[NAME], "parameter")
    assert limited(tu, NAME, {"size": 100}, {"size": 101}) == [100] * 5


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs os.fork")
@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_a_child_forked_while_the_lock_is_held_can_unpack():
    [record] = pack_records([{"name": "a", "parameter": {"x": [1, 2]}}])
    held, done = threading.Event(), threading.Event()

    def hold():
        with tool_record._EXCHANGE:
            held.set()
            done.wait(30)

    holder = threading.Thread(target=hold)
    holder.start()
    held.wait(10)
    child = os.fork()
    if child == 0:
        os._exit(0 if record["parameter"] == {"x": [1, 2]} else 1)
    try:
        for _ in range(500):
            finished, status = os.waitpid(child, os.WNOHANG)
            if finished:
                break
            time.sleep(0.01)
        else:
            os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)
            pytest.fail("the child waits for a lock that nobody will free")
        assert status == 0
    finally:
        done.set()
        holder.join()
