"""Asking the package for a name it does not have must not import every tool.

``tooluniverse.no_such_name`` used to run a full discovery: 150 MB and about
5 s of processor time, for a typing mistake, or for ``inspect.unwrap`` looking
for ``__wrapped__``. Tools the lazy map does not know must still be found.

Each case runs in a process of its own, because discovery cannot be undone.
"""

import json
import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.unit

_PRELUDE = """
import json, sys
import tooluniverse
from tooluniverse import tool_registry as registry

def tool_modules():
    return {m for m in sys.modules if m.startswith("tooluniverse.") and "_tool" in m}

def ask(name):
    try:
        getattr(tooluniverse, name)
    except AttributeError as exc:
        return str(exc)
    return "found"

before = tool_modules()
out = {}
"""

_END = """
out["full_discovery"] = registry._discovery_completed
out["imported"] = sorted(tool_modules() - before)
print("RESULT " + json.dumps(out))
"""


def _run(body, tmp_path, light="0"):
    result = subprocess.run(
        [sys.executable, "-c", _PRELUDE + textwrap.dedent(body) + _END, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=300,
        # The suite itself runs with light imports, which users do not.
        env={**os.environ, "TOOLUNIVERSE_LIGHT_IMPORT": light},
    )
    lines = [ln for ln in result.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, result.stderr
    return json.loads(lines[0][len("RESULT ") :])


@pytest.mark.parametrize("light", ["0", "1"])
def test_a_name_that_does_not_exist_imports_no_tool_module(tmp_path, light):
    out = _run(
        """
        import inspect
        out["typo"] = ask("ToolUnivers")
        out["dunder"] = ask("__no_such_attribute__")
        out["unwrapped"] = inspect.unwrap(tooluniverse) is tooluniverse
        out["not_a_name"] = [registry.get_tool_class_lazy(n) for n in (None, "")]
        """,
        tmp_path,
        light,
    )
    assert out["typo"] == "module 'tooluniverse' has no attribute 'ToolUnivers'"
    assert out["dunder"] == (
        "module 'tooluniverse' has no attribute '__no_such_attribute__'"
    )
    assert out["unwrapped"] is True
    assert out["not_a_name"] == [None, None]
    assert out["imported"] == []
    assert out["full_discovery"] is False


def test_tools_missing_from_the_lazy_map_are_still_found(tmp_path):
    """Modules added after the map was built, in every spelling it cannot read."""
    out = _run(
        """
        from pathlib import Path
        folder = Path(sys.argv[1])
        head = "from tooluniverse.tool_registry import register_tool\\n"
        (folder / "zz_plain_tool.py").write_text(
            head + "@register_tool('ZzPlain')\\nclass A:\\n    pass\\n"
        )
        (folder / "zz_keyword_tool.py").write_text(
            head + "@register_tool(\\n    tool_type_name='ZzKeyword',\\n)\\nclass B:\\n    pass\\n"
        )
        (folder / "zz_constant_tool.py").write_text(
            head + "KIND = 'ZzConstant'\\n@register_tool(KIND)\\nclass C:\\n    pass\\n"
        )
        (folder / "zz_class_tool.py").write_text(
            head + "@register_tool()\\nclass ZzClass:\\n    pass\\n"
        )
        (folder / "zz_unrelated_tool.py").write_text("# ZzPlain, ZzClass\\n")
        tooluniverse.__path__.append(str(folder))
        for name in ("ZzPlain", "ZzKeyword", "ZzConstant", "ZzClass"):
            out[name] = ask(name)
        """,
        tmp_path,
    )
    for name in ("ZzPlain", "ZzKeyword", "ZzConstant", "ZzClass"):
        assert out[name] == "found", name
    assert out["imported"] == [
        "tooluniverse.zz_class_tool",
        "tooluniverse.zz_constant_tool",
        "tooluniverse.zz_keyword_tool",
        "tooluniverse.zz_plain_tool",
    ]
    assert out["full_discovery"] is False


def test_a_light_import_finds_a_tool_without_importing_the_others(tmp_path):
    """A light import leaves the lazy map unbuilt until a tool is asked for."""
    out = _run(
        """
        out["mapped"] = len(registry._lazy_registry)
        out["answer"] = ask("AddgeneTool")
        """,
        tmp_path,
        light="1",
    )
    assert out["mapped"] == 0
    assert out["answer"] == "found"
    assert "tooluniverse.addgene_tool" in out["imported"]
    assert len(out["imported"]) < 10
    assert out["full_discovery"] is False


@pytest.mark.parametrize("map_state", ["stale", "empty"])
def test_full_discovery_remains_where_there_is_no_source(tmp_path, map_state):
    """As in a frozen bundle. One small folder stands in for the package."""
    out = _run(
        f"""
        import py_compile
        from pathlib import Path
        folder = Path(sys.argv[1])
        source = folder / "zz_frozen_tool.py"
        source.write_text(
            "from tooluniverse.tool_registry import register_tool\\n"
            "@register_tool('ZzFrozen')\\nclass A:\\n    pass\\n"
        )
        py_compile.compile(str(source), cfile=str(folder / "zz_frozen_tool.pyc"))
        source.unlink()
        tooluniverse.__path__[:] = [str(folder)]
        if {map_state!r} == "empty":
            registry._lazy_registry.clear()
            sys.modules["tooluniverse._lazy_registry_static"] = None
        out["ZzFrozen"] = ask("ZzFrozen")
        """,
        tmp_path,
    )
    assert out["ZzFrozen"] == "found"
    assert out["full_discovery"] is True


def test_a_tool_name_that_does_not_exist_imports_no_tool_module(tmp_path):
    out = _run(
        """
        tu = tooluniverse.ToolUniverse()
        # Only what a look-up imports counts, not what starting does.
        before |= tool_modules()
        loads = []
        tu.load_tools = lambda **kwargs: loads.append(kwargs)
        for name in ("No_such_tool", "_ipython_display_", "__wrapped__"):
            try:
                getattr(tu.tools, name)
            except AttributeError as exc:
                out[name] = str(exc)
        out["loads"] = loads
        """,
        tmp_path,
    )

    assert out["No_such_tool"].startswith("Tool 'No_such_tool' not found")
    assert out["__wrapped__"] == "Tool '__wrapped__' not found"
    # Only a name that could be a tool's is looked for in the catalogue.
    assert [load["include_tools"] for load in out["loads"]] == [["No_such_tool"]]
    assert not out["full_discovery"]
    assert out["imported"] == []
