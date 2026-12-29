"""A committed wrapper must take the arguments its tool's schema declares.

``scripts/build_tools.py`` writes one wrapper per tool under
``src/tooluniverse/tools/``, and the CI gate reruns the generators and fails if
the committed output moves. That gate only sees a tool that **loads**, and a
tool behind an API key does not load without the key: measured on 2026-12-29,
355 of 3,296 configured tools have no entry in ``.tool_metadata.json`` at all,
and 159 of those ship a committed wrapper the gate has never compared with
anything.

Four of them were wrong. The BRENDA wrappers predated a schema change, so
``BRENDA_get_km(operation="get_km", ec_number="1.1.1.1")`` sent
``organism: None``, which the schema refuses, and ``enzyme_id`` -- an accepted
alias -- was in no signature. Nothing failed: the generator could not see those
tools, so it could not correct them either.

This check reads the files instead of importing the tools, so no key is needed.
It compares every committed wrapper's signature with its tool's declared
properties, using the generator's own ``sanitize_param_name`` for the renaming
rather than a second copy of that rule -- ``for`` -> ``for_``, ``phys-par`` ->
``phys_par``, ``use_cache`` -> ``use_cache_`` and the rest -- so the two cannot
drift apart.

A bare trailing underscore is accepted either way, because which names need one
depends on the Python the generator ran under: ``type`` is a soft keyword from
3.12 and is not one in 3.11, so a wrapper generated on 3.12 says ``type_``
while this rule computed on 3.11 would say ``type``. That difference is a
rename, never a missing or an unknown argument, which is what this file is
here to catch.
"""

import ast
import json
from pathlib import Path

import tooluniverse
from tooluniverse.generate_tools import sanitize_param_name

_ROOT = Path(tooluniverse.__file__).resolve().parent
_WRAPPERS = _ROOT / "tools"

# Arguments of the calling convention rather than of the tool itself.
_CONVENTION = {
    "self",
    "kwargs",
    "args",
    "credentials",
    "stream_callback",
    "use_cache",
    "validate",
    "operation",
}


def _configured_tools():
    tools = {}
    for path in sorted((_ROOT / "data").rglob("*.json")):
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(loaded, list):
            continue
        for tool in loaded:
            if isinstance(tool, dict) and "name" in tool and "parameter" in tool:
                tools[tool["name"]] = tool
    return tools


def _signature(path: Path, name: str):
    """The parameter names of the wrapper's own function, or None."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
            node.name == name
        ):
            taken = list(node.args.args) + list(node.args.kwonlyargs)
            return {argument.arg for argument in taken}
    return None


def _declared(tool):
    return set((tool.get("parameter") or {}).get("properties") or {})


def _names_for(name: str):
    """Every spelling of one declared property a correct wrapper may use."""
    return {name, sanitize_param_name(name), sanitize_param_name(name) + "_"}


def _as_the_generator_names_them(declared):
    """Each declared property under every name the generator may give it."""
    return {spelling for name in declared for spelling in _names_for(name)}


def test_every_committed_wrapper_takes_what_its_schema_declares():
    tools = _configured_tools()
    assert len(tools) > 2000, "the tool configs were not found"

    offenders = []
    checked = 0
    for name, tool in sorted(tools.items()):
        path = _WRAPPERS / f"{name}.py"
        if not path.exists():
            continue
        signature = _signature(path, name)
        if signature is None:
            offenders.append(f"{name}: the wrapper has no function called {name}")
            continue
        checked += 1
        declared = _declared(tool)
        expected = _as_the_generator_names_them(declared)
        unknown = signature - expected - _CONVENTION
        absent = {
            name_
            for name_ in declared
            if not (_names_for(name_) & (signature | _CONVENTION))
        }
        if unknown or absent:
            offenders.append(
                f"{name}: takes {sorted(unknown)} which the schema does not "
                f"declare, and is missing {sorted(absent)} which it does"
            )

    assert checked > 2000, f"only {checked} wrappers were compared"
    assert not offenders, (
        "These committed wrappers disagree with their tool's schema. A caller "
        "of the SDK gets an argument the tool refuses, or cannot pass one it "
        "accepts. Rerun scripts/build_tools.py --force in an environment where "
        "the tool loads -- a tool behind an API key needs that key present, or "
        "a placeholder, for the generator to see it:\n  " + "\n  ".join(offenders)
    )
