"""What a call with request credentials does with the tool's config.

The config is part of the key that keeps tool instances apart. Working out that
part must stay cheap, and must still notice every change of the config.
"""

import asyncio
import copy
import json

import pytest

from tooluniverse import ToolUniverse, credential_context
from tooluniverse.base_tool import BaseTool
from tooluniverse.credential_instance_cache import config_version
from tooluniverse.exceptions import ToolValidationError

pytestmark = pytest.mark.unit

NAME = "ConfigVersionTest"
CONFIG = {
    "name": NAME,
    "type": "_ConfigVersionTool",
    "description": "Report how it was built",
    "parameter": {"type": "object", "properties": {"n": {"type": "integer"}}},
    "fields": {"endpoint": "one", "nested": [{"limit": 1}]},
}


class _ConfigVersionTool(BaseTool):
    built = 0

    def __init__(self, tool_config):
        super().__init__(tool_config)
        type(self).built += 1
        self.number = type(self).built
        # Bound here, as a real tool binds its client or address.
        self.endpoint = tool_config["fields"]["endpoint"]
        self.limit = tool_config["fields"]["nested"][0]["limit"]
        self.key = self.credential("TEST_API_KEY")

    def run(self, arguments=None, **kwargs):
        return [self.number, self.endpoint, self.limit, self.key]


@pytest.fixture
def tu():
    _ConfigVersionTool.built = 0
    universe = ToolUniverse(tool_files={}, keep_default_tools=False)
    universe.register_custom_tool(_ConfigVersionTool, tool_config=copy.deepcopy(CONFIG))
    yield universe
    universe.close()


def call(tu, key="a", **kwargs):
    return tu.run_one_function(
        {"name": NAME, "arguments": {"n": 1}},
        credentials={"TEST_API_KEY": key},
        **kwargs,
    )


def test_a_call_never_writes_the_config_as_json(tu, monkeypatch):
    assert call(tu)[0] == 1
    written = []
    real_dumps = json.dumps

    def counted_dumps(value, *args, **kwargs):
        if value is tu.all_tool_dict[NAME]:
            written.append(value)
        return real_dumps(value, *args, **kwargs)

    monkeypatch.setattr(json, "dumps", counted_dumps)
    assert call(tu)[0] == 1
    assert written == []


def test_a_replaced_check_is_the_one_that_decides(tu):
    # A server that embeds ToolUniverse puts its own rules in front of this method.
    asked = []

    def refuse(function_name, arguments):
        asked.append(function_name)
        return ToolValidationError("not on this server")

    tu._validate_parameters = refuse
    request = {"name": NAME, "arguments": {"n": 1}}
    results = [
        call(tu),
        asyncio.run(
            tu.run_one_function_async(request, credentials={"TEST_API_KEY": "a"})
        ),
    ]
    assert asked == [NAME, NAME]
    assert all("not on this server" in str(result) for result in results)
    assert _ConfigVersionTool.built == 0


def test_a_changed_config_gets_a_fresh_instance(tu):
    assert call(tu) == [1, "one", 1, "a"]

    # Replaced under the same name.
    replaced = copy.deepcopy(CONFIG)
    replaced["fields"]["endpoint"] = "two"
    tu.all_tool_dict[NAME] = replaced
    assert call(tu) == [2, "two", 1, "a"]

    # Changed in place, at the top and deep inside.
    replaced["fields"] = {"endpoint": "three", "nested": [{"limit": 1}]}
    assert call(tu) == [3, "three", 1, "a"]
    replaced["fields"]["nested"][0]["limit"] = 9
    assert call(tu) == [4, "three", 9, "a"]
    assert call(tu) == [4, "three", 9, "a"]


def test_an_equal_config_keeps_the_instance(tu):
    assert call(tu)[0] == 1
    config = tu.all_tool_dict[NAME]
    tu.all_tool_dict[NAME] = json.loads(json.dumps(config))
    assert call(tu)[0] == 1


def test_credentials_stay_apart(tu):
    assert call(tu, "a") == [1, "one", 1, "a"]
    assert call(tu, "b") == [2, "one", 1, "b"]
    assert call(tu, "a") == [1, "one", 1, "a"]
    # Validating under one set of credentials does not leave its instance to another.
    tu.all_tool_dict[NAME]["fields"]["endpoint"] = "two"
    assert call(tu, "b") == [3, "two", 1, "b"]
    assert call(tu, "a") == [4, "two", 1, "a"]
    # And neither reaches a call without credentials.
    plain = tu.run_one_function({"name": NAME, "arguments": {"n": 1}})
    assert plain[0] == 5


def test_a_failed_check_is_still_reported(tu):
    result = tu.run_one_function(
        {"name": NAME, "arguments": {"n": "x"}}, credentials={"TEST_API_KEY": "a"}
    )
    assert result["status"] == "error"
    with credential_context({"TEST_API_KEY": "a"}):
        assert tu._validate_parameters(NAME, {"n": 1}) is None
        assert tu._validate_parameters(NAME, {"n": "x"}) is not None


def test_config_version_follows_the_content():
    config = copy.deepcopy(CONFIG)
    first = config_version(config)
    assert config_version(copy.deepcopy(config)) == first
    config["fields"]["nested"].append({"limit": 2})
    second = config_version(config)
    assert second != first
    config["fields"]["nested"].pop()
    assert config_version(config) == first
    # Values that compare equal in Python are told apart.
    assert len({config_version({"x": v}) for v in (1, 1.0, True, "1", None)}) == 5


def test_config_version_accepts_values_that_are_not_json():
    class Odd:
        def __init__(self, text):
            self.text = text

        def __repr__(self):
            return self.text

    assert config_version({"x": Odd("a")}) == config_version({"x": Odd("a")})
    assert config_version({"x": Odd("a")}) != config_version({"x": Odd("b")})


def test_config_version_reads_a_plain_copy_when_the_config_offers_one():
    class Stored(dict):
        def snapshot(self):
            return {key: value() for key, value in dict.items(self)}

        def items(self):
            raise AssertionError("read through items(), which may convert the storage")

    stored = Stored(a=lambda: [1, 2])
    assert config_version(stored) == config_version({"a": [1, 2]})
