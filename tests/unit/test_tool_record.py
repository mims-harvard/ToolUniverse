"""A packed tool config must read exactly like the dict it stands for."""

import copy
import json
import pickle
from typing import Any, Dict

import pytest
import yaml

from tooluniverse.execute_function import ToolUniverse
from tooluniverse.tool_record import _Packed, pack_records, snapshot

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
        "parameter": {"type": "object", "properties": {}},
    }


def record():
    made = pack_records([plain()])[0]
    assert is_packed(made)
    return made


def is_packed(config):
    return type(dict.get(config, "return_schema")) is _Packed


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
    "json sorted": lambda c: json.dumps(c, sort_keys=True, indent=2),
    "yaml safe": yaml.safe_dump,
    "yaml": yaml.dump,
    "repr": repr,
    "pop": lambda c: (c.pop("return_schema"), dict(c)),
    "popitem": lambda c: (c.popitem(), c.popitem(), dict(c)),
    "setdefault": lambda c: c.setdefault("return_schema", {}),
    "snapshot": snapshot,
}


@pytest.mark.parametrize("read", READS.values(), ids=READS.keys())
def test_every_way_of_reading_gives_what_a_dict_gives(read):
    expected, seen = read(plain()), read(record())
    assert seen == expected
    assert repr(seen) == repr(expected)


def test_equality_holds_in_both_directions():
    assert record() == plain() and plain() == record() and record() == record()
    other = plain()
    other["return_schema"]["type"] = "array"
    assert record() != other and other != record()


def test_pydantic_writes_the_schema_and_not_its_storage():
    from pydantic import BaseModel

    class Reply(BaseModel):
        result: object

    reply = Reply(result=[record()])
    assert is_packed(reply.result[0])
    assert json.loads(reply.model_dump_json()) == {"result": [plain()]}
    assert reply.model_dump() == {"result": [plain()]}


def test_a_model_that_holds_a_record_gives_the_schema_to_its_readers():
    from pydantic import BaseModel

    class Holder(BaseModel):
        tool: Dict[str, Any]

    class Parts(BaseModel):
        return_schema: Dict[str, Any]

    expected = plain()["return_schema"]
    assert Holder(tool=record()).tool["return_schema"] == expected
    assert Parts.model_validate(record()).return_schema == expected


def test_a_change_to_the_schema_stays_in_the_record():
    config = record()
    config["return_schema"]["title"] = "changed"
    assert config["return_schema"]["title"] == "changed"
    assert json.loads(json.dumps(config))["return_schema"]["title"] == "changed"


def test_copies_are_independent_and_leave_the_record_packed():
    config = record()
    for made in (snapshot(config), copy.deepcopy(config)):
        made["return_schema"]["title"] = "mine"
    assert is_packed(config)
    assert config["return_schema"] == SCHEMA


@pytest.mark.parametrize("value", [None, {}, "text", ["a"]])
def test_a_schema_that_is_not_a_filled_dict_is_left_alone(value):
    config = pack_records([{"name": "T", "return_schema": value}])[0]
    assert dict.get(config, "return_schema") is value


def test_searching_and_describing_leave_the_catalogue_packed():
    tu = ToolUniverse(load_workspace=False)
    tu.load_tools(categories=["uniprot", "tool_finder", "special_tools"])
    with_schema = [t for t in tu.all_tools if is_packed(t)]
    assert len(with_schema) > 10
    names = [t["name"] for t in tu.all_tools]
    specs = tu.get_tool_specification_by_names(names)
    assert all(type(s.get("return_schema")) is not _Packed for s in specs)
    assert all(is_packed(t) for t in with_schema)
