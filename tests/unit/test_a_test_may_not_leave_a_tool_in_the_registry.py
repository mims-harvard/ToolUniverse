"""Every tool a caller can load declares a parameter block.

The sub-package config registry is module-level state. A test that registers a
config and does not remove it adds a tool to every later ``load_tools()`` in
the same process -- and a config written for a registration test has no
``parameter`` block, which is the one thing every caller-facing tool has.

That is not hypothetical: it made
``test_tool_record.py::test_custom_listing_pages_and_names_the_fields_that_no_tool_has``
fail with ``KeyError: 'parameter'`` in a full-suite shard, in a run where
nothing was wrong with either test. These two guards catch the next instance
from either side: a shipped config without the block, and a registry that is
not empty when nobody has registered anything.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src/tooluniverse/data"

# Not tool configs: a catalogue of API key names, and a lock file.
NOT_TOOLS = {"api_keys_catalog.json", "mcp_contracts.lock.json"}


def test_every_shipped_tool_config_declares_a_parameter_block():
    missing = []
    for path in sorted(DATA.glob("*.json")):
        if path.name in NOT_TOOLS:
            continue
        try:
            configs = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:  # a malformed file is another test's business
            continue
        if not isinstance(configs, list):
            continue
        for config in configs:
            if not isinstance(config, dict) or "name" not in config:
                continue
            if "parameter" not in config:
                missing.append(f"{path.name}: {config['name']}")
    assert not missing, (
        "these tools declare no parameter block, so anything that reads "
        "config['parameter'] breaks on them:\n  " + "\n  ".join(missing)
    )


def test_the_sub_package_registry_is_empty_unless_something_registered():
    """Nothing is installed here that registers configs, so it starts empty.

    If this fails, a test in the same process registered a config and left it
    behind; find it rather than relaxing this, because the leak reaches every
    later load_tools() in that process.
    """
    from tooluniverse.tool_registry import get_list_config_registry

    leaked = [config.get("name") for config in get_list_config_registry()]
    assert not leaked, f"configs left in the sub-package registry: {leaked}"
