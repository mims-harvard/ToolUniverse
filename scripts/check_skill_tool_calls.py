#!/usr/bin/env python3
"""Statically check that tool calls in skills, examples and docs match the tool schemas.

For every call written as ``tools.NAME(kw=...)``, ``tu run NAME '{json}'``,
``call("NAME", {...})`` or ``{"name": "NAME", "arguments": {...}}``, in markdown,
reStructuredText and Python files, and for ```NAME(kw=...)``` in running text
(where only undeclared arguments and refused values count), it reports:

* an argument the tool does not declare (ToolUniverse rejects these, or silently
  drops them when they are mixed with valid ones);
* a required argument that is missing;
* a literal value ToolUniverse refuses: of another type (a list where one string is
  expected) or not one of the listed choices;
* a tool name that does not exist (only when its prefix is shared by other real
  tools, so made-up example names and ordinary identifiers are not flagged);
* a heading, or a name in the "Tool" column of a table, that names a tool that
  does not exist, under the same rule (names in running text are not looked at);
* a method called on ``tu`` that ``ToolUniverse`` does not have;
* a parameter that a table or a "Parameters:" line lists for a tool and the tool
  does not declare. Only names in backticks count, and not those in brackets or
  after "NOT", "e.g.", "from" and the like: they are values or warnings.

Nothing is instantiated or executed: schemas are read from
``src/tooluniverse/data/*.json``. Do not replace this with a live run over many
tools -- some tool classes load multi-GB datasets when constructed.

A call is skipped when its own line or one of the four lines above it contains
``WRONG``, ``❌`` or ``noqa: skill-call`` (deliberate "wrong usage" examples).

Usage:
    python scripts/check_skill_tool_calls.py            # skills, examples and docs
    python scripts/check_skill_tool_calls.py skills/tooluniverse-toxicology
Exit status is 1 when any problem is found.
"""

import argparse
import ast
import json
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "src" / "tooluniverse" / "data"
CLASS_FILE = ROOT / "src" / "tooluniverse" / "execute_function.py"
MCP_FILE = ROOT / "src" / "tooluniverse" / "mcp_integration.py"
DEFAULT_PATHS = ("skills", "examples", "docs")
# Generated from the tool configs.
SKIP_DIRS = {"_build", "node_modules"}

# Options of the tools.NAME(...) wrapper itself, not tool arguments.
WRAPPER_KWARGS = {"use_cache", "stream_callback", "validate"}
# Skills that document how to write tools use made-up names on purpose.
SKIP_DIR_PARTS = ("devtu-", "custom-tool", "create-tooluniverse-skill")
# Names starting with mcp_ are created when an MCP server is loaded at runtime,
# so the shipped configs cannot say whether one exists.
RUNTIME_PREFIXES = ("mcp_",)
SUPPRESS = re.compile(r"WRONG|❌|noqa: skill-call")

_FENCE = re.compile(r"^```[A-Za-z0-9_+-]*[ \t]*\n(.*?)^```", re.S | re.M)
_PY_CALL = re.compile(r"tools\.([A-Za-z0-9_]+)\(")
_CLI = re.compile(r"tu run\s+([A-Za-z0-9_]+)\s+'(\{.*?\})'", re.S)
_PY_FENCE = re.compile(
    r"^[ \t]*```(?:python|py)[ \t]*\n(.*?)^[ \t]*```"
    r"|^\.\. code-block:: python[ \t]*\n((?:[ \t]+\S[^\n]*\n|[ \t]*\n)+)",
    re.S | re.M,
)
_DICT = re.compile(
    r"""["']name["']\s*:\s*["']([A-Za-z0-9_]+)["']\s*,\s*["']arguments["']\s*:\s*"""
    r"""(\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})""",
    re.S,
)


class Declared(dict):
    """The declared properties of a tool with their schemas; iterates as names."""


def _config_files(data_dir):
    """Every configuration file whose tools can be loaded.

    The package tools (get_numpy_info and the rest) live in data/packages/ and
    the remote tools in data/remote_tools/, so a plain glob of data/*.json
    reports them as tools that do not exist. data/broken_apis/ is deliberately
    left out: those tools are retired and a page that still calls one should be
    reported.
    """
    directory = Path(data_dir)
    files = list(directory.glob("*.json"))
    for name in ("packages", "remote_tools"):
        files += list((directory / name).glob("*.json"))
    return sorted(files)


def load_schemas(data_dir=DATA_DIR):
    """Return {tool name: (declared properties, required properties)}."""
    schemas = {}
    for path in _config_files(data_dir):
        try:
            entries = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and "name" in entry:
                params = entry.get("parameter") or {}
                schemas.setdefault(
                    entry["name"],
                    (
                        Declared(params.get("properties", {})),
                        set(params.get("required", [])),
                    ),
                )
    return schemas


def _suppressed(text, pos):
    before = text[:pos].splitlines()[-4:]
    rest_of_line = text[pos:].split("\n", 1)[0]
    return any(SUPPRESS.search(line) for line in before + [rest_of_line])


def _balanced(text, start):
    depth, i = 1, start
    while i < len(text) and depth:
        depth += (text[i] == "(") - (text[i] == ")")
        i += 1
    return text[start : i - 1]


def _literal_keys(source):
    try:
        value = json.loads(source)
    except ValueError:
        try:
            value = ast.literal_eval(source)
        except (ValueError, SyntaxError):
            return None
    return set(value) if isinstance(value, dict) else None


def iter_calls(markdown):
    """Yield (tool name, set of argument names or None, has_splat, position)."""
    for block in _FENCE.finditer(markdown):
        text, base = block.group(1), block.start(1)
        for m in _PY_CALL.finditer(text):
            try:
                call = ast.parse(
                    "f(" + _balanced(text, m.end()) + ")", mode="eval"
                ).body
            except SyntaxError:
                continue
            if call.args:
                continue
            names = {k.arg for k in call.keywords if k.arg} - WRAPPER_KWARGS
            splat = any(k.arg is None for k in call.keywords)
            yield m.group(1), names, splat, base + m.start(), text, m.start(), True
        for rx in (_CLI, _DICT):
            for m in rx.finditer(text):
                keys = _literal_keys(m.group(2))
                if keys is not None:
                    yield (
                        m.group(1),
                        keys,
                        False,
                        base + m.start(),
                        text,
                        m.start(),
                        False,
                    )


def _accepted(schema):
    """(JSON types, choices) a property schema accepts; None where it does not say."""
    options = [o for key in ("anyOf", "oneOf") for o in schema.get(key, [])]
    if options:
        parts = [_accepted(o) for o in options if isinstance(o, dict)]
        types = [part[0] for part in parts]
        return (None if None in types else set().union(*types)), None
    types = schema.get("type")
    if types is not None:
        types = {types} if isinstance(types, str) else set(types)
    choices = schema.get("enum")
    if choices is None and "const" in schema:
        choices = [schema["const"]]
    return types, choices


def _refused_value(node, schema):
    """Why ToolUniverse refuses this literal, or None. Follows its type coercion."""
    types, choices = _accepted(schema)
    if isinstance(node, (ast.List, ast.ListComp, ast.Tuple)):
        given = "array"
    elif isinstance(node, (ast.Dict, ast.DictComp)):
        given = "object"
    elif isinstance(node, ast.Constant) and node.value not in (None, ...):
        value = node.value
        given = {bool: "boolean", int: "integer", float: "number"}.get(
            type(value), "string"
        )
        if choices and types == {"string"} and value not in choices:
            return f"{value!r} is not one of {choices}"
        if given == "string" and types and types & {"array", "boolean"}:
            return None
        if given == "string" and types and types & {"integer", "number"}:
            try:
                float(value)
                return None
            except ValueError:
                pass
        if given == "integer" and types and "number" in types:
            return None
    else:
        return None
    if types is None or given in types:
        return None
    return f"{given} given, {' or '.join(sorted(types))} expected"


def _families(schemas):
    """How many tools share the first part of their name."""
    families = {}
    for name in schemas:
        families[name.split("_")[0]] = families.get(name.split("_")[0], 0) + 1
    return families


def _problem(name, args, splat, schemas, families):
    """What is wrong with one call, or None."""
    if name not in schemas:
        if name.startswith(RUNTIME_PREFIXES):
            return None
        known = "_" in name and families.get(name.split("_")[0], 0) >= 2
        return f"{name}: no such tool" if known else None
    props, required = schemas[name]
    unknown = sorted(a for a in args if props and a not in props and a != "operation")
    missing = [] if splat else sorted(r for r in required if r not in args)
    if unknown or missing:
        return f"{name}: unknown={unknown} missing_required={missing}"
    if isinstance(args, dict) and isinstance(props, Declared):
        for argument, node in args.items():
            refused = argument in props and _refused_value(node, props[argument])
            if refused:
                return f"{name}: {argument}: {refused}"
    return None


def check_markdown(markdown, schemas):
    """Return a list of human-readable problems for one markdown document."""
    families = _families(schemas)
    problems = []
    for name, args, splat, _, text, pos, _ in iter_calls(markdown):
        if not _suppressed(text, pos):
            problem = _problem(name, args, splat, schemas, families)
            if problem:
                problems.append(problem)
    return problems


def tooluniverse_methods(path=CLASS_FILE, attached=MCP_FILE):
    """Names defined on the ToolUniverse class, read without importing it."""
    names = {
        node.attr
        for node in ast.walk(ast.parse(Path(attached).read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and getattr(node.value, "id", None) == "tool_universe_cls"
    }
    for node in ast.parse(Path(path).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ClassDef) and node.name == "ToolUniverse":
            for inner in ast.walk(node):
                if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.add(inner.name)
                elif isinstance(inner, ast.Attribute) and isinstance(
                    inner.ctx, ast.Store
                ):
                    names.add(inner.attr)
    return names


def _dict_keys(node):
    if isinstance(node, ast.Dict) and all(
        isinstance(k, ast.Constant) for k in node.keys
    ):
        return {k.value: v for k, v in zip(node.keys, node.values)}
    return None


def iter_python_calls(tree, schemas):
    """Yield (line, tool name, {argument: value}, has unnamed arguments)."""
    imported = {
        alias.asname or alias.name: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name not in ("get_shared_client", "reset_shared_client")
        and (
            (node.module or "").startswith("tooluniverse.tools")
            or (node.module == "tooluniverse" and alias.name in schemas)
        )
    }
    # def run(name, **arguments): run("SomeTool", query="x")
    helpers = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.args.args and node.args.kwarg
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            entry = {
                k.value: v
                for k, v in zip(node.keys, node.values)
                if isinstance(k, ast.Constant)
            }
            name, keys = entry.get("name"), _dict_keys(entry.get("arguments"))
            if isinstance(name, ast.Constant) and keys is not None:
                yield node.lineno, name.value, keys, False
        if not isinstance(node, ast.Call):
            continue
        func, first = node.func, node.args[0] if node.args else None
        if isinstance(first, ast.Constant) and first.value in schemas:
            keys = _dict_keys(node.args[1]) if len(node.args) > 1 else None
            if keys is not None:
                yield node.lineno, first.value, keys, False
            elif isinstance(func, ast.Name) and func.id in helpers:
                given = {k.arg: k.value for k in node.keywords if k.arg}
                splat = len(node.args) > 1 or len(given) < len(node.keywords)
                yield node.lineno, first.value, given, splat
            continue
        name = None
        if isinstance(func, ast.Attribute):
            owner = func.value
            if getattr(owner, "attr", getattr(owner, "id", None)) == "tools":
                name = func.attr
        elif isinstance(func, ast.Name):
            name = imported.get(func.id)
        if name:
            given = {
                k.arg: k.value
                for k in node.keywords
                if k.arg and k.arg not in WRAPPER_KWARGS
            }
            splat = bool(node.args) or any(k.arg is None for k in node.keywords)
            yield node.lineno, name, given, splat


def check_python(source, schemas, methods=()):
    """[(line, problem)] for a piece of Python; empty when it does not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines()
    # A call may span many lines: accept the marker anywhere inside it, too.
    ends = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Dict, ast.Call)) and node.end_lineno:
            ends[node.lineno] = max(ends.get(node.lineno, 0), node.end_lineno)

    def suppressed(line):
        span = lines[max(line - 5, 0) : max(ends.get(line, line), line)]
        return any(SUPPRESS.search(text) for text in span)

    families = _families(schemas)
    problems = set()
    for line, name, args, splat in iter_python_calls(tree, schemas):
        # A call built from a variable has no name to check: tu.run(call).
        if name and not suppressed(line):
            problem = _problem(name, args, splat, schemas, families)
            if problem:
                problems.add((line, problem))
    for node in ast.walk(tree) if methods else ():
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "tu"
            and node.func.attr not in methods
            and not suppressed(node.lineno)
        ):
            problems.add((node.lineno, f"ToolUniverse has no method {node.func.attr}"))
    return sorted(problems)


_PARAMETER_HEADER = re.compile(
    r"^(?:(?:key|correct|actual|required|optional|critical|extra) )?"
    r"(?:param(?:eter)?s?|inputs?|required)$",
    re.I,
)
_TOOL_HEADER = re.compile(r"^(?:[\w/-]+ )*tools?(?: names?)?(?: \(.*\))?$", re.I)
_PARAMETER_LINE = re.compile(
    r"^\s*(?:[-*] )?\*{0,2}(?:Input|Param(?:eter)?s?|Required)\*{0,2}:\*{0,2}(.*)", re.I
)
_HEADING = re.compile(r"^\s*(?:#+|[-*]|\d+\.)?\s*\**`?([A-Za-z]\w*_\w+)`?\**")
# What follows one of these is a value, a source or a name not to use.
_ASIDE = re.compile(
    r"\b(?:NOT|not|never|e\.g\.|see|from|via|or use|instead of|like|returns?|where each)\b"
    r".*?(?=[,;]|$)"
)


def _listed_parameters(text):
    text = re.sub(r"\([^()]*\)|=\s*(?:\[[^\]]*\]|\"[^\"]*\"|'[^']*')", "", text)
    text = _ASIDE.sub("", text)
    return re.findall(r"`([a-z]\w*)(?=[`:=? ])", text)


def _cells(line):
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def iter_tables(markdown):
    """Yield (line, titles, cells) for every row of a table outside a code block."""
    header = previous = None
    fenced = False
    for number, line in enumerate(markdown.splitlines(), 1):
        fenced ^= line.lstrip().startswith("```")
        if fenced or not line.lstrip().startswith("|"):
            header = previous = None
        elif re.match(r"^\s*\|[\s:|-]+$", line):
            header = previous
        else:
            previous = _cells(line)
            if header and len(previous) == len(header):
                yield number, header, previous


def check_inline_calls(markdown, schemas):
    """[(line, problem)] for calls such as `TOOL(query="x")` outside code blocks.

    They are sketches, so a missing argument is no problem. A cell under a
    title such as "Wrong" shows what not to write.
    """
    text = _FENCE.sub(lambda block: "\n" * block.group().count("\n"), markdown)
    lines = dict(enumerate(text.splitlines(), 1))
    for number, titles, cells in iter_tables(markdown):
        lines[number] = " ".join(
            cell
            for title, cell in zip(titles, cells)
            if not re.search(r"wrong|incorrect|instead of", title, re.I)
        )
    found = []
    for number, line in lines.items():
        for match in re.finditer(r"`(?:tu\.)?(?:tools\.)?(\w+)\(([^`]*)\)`", line):
            name, arguments = match.groups()
            if name not in schemas:
                continue
            try:
                call = ast.parse(f"f({arguments})", mode="eval").body
            except SyntaxError:
                continue
            given = {k.arg: k.value for k in call.keywords if k.arg}
            problem = _problem(name, given, True, schemas, {})
            if problem:
                found.append((number, problem))
    return found


def documented_tools_that_do_not_exist(markdown, schemas):
    """[(line, problem)] for "Tool" columns and headings such as "### TOOL_NAME"."""
    families = _families(schemas)
    text = _FENCE.sub(lambda block: "\n" * block.group().count("\n"), markdown)
    named = [
        (number, match.group(1))
        for number, line in enumerate(text.splitlines(), 1)
        if (match := re.match(r"#+ +`?([A-Za-z]\w*)`?(?:\(.*\))? *$", line))
    ]
    named += [
        (number, name)
        for number, titles, cells in iter_tables(markdown)
        for title, cell in zip(titles, cells)
        if _TOOL_HEADER.match(title.strip("* "))
        for name in re.findall(r"(?:`|^)([A-Za-z]\w*)(?=[`(]|$)", cell)
    ]
    return [
        (number, problem)
        for number, name in named
        if name not in schemas
        and (problem := _problem(name, {}, True, schemas, families))
    ]


def iter_documented_parameters(markdown, schemas):
    """Yield (line, tool name, parameter names) from tables and "Parameters:" lines."""
    for number, header, cells in iter_tables(markdown):
        named = {w for c in cells for w in re.findall(r"\w+", c) if w in schemas}
        if len(named) == 1:
            listed = [
                name
                for title, cell in zip(header, cells)
                if _PARAMETER_HEADER.match(title.strip("* "))
                for name in _listed_parameters(cell)
            ]
            yield number, named.pop(), listed
    tool = None
    fenced = False
    for number, line in enumerate(markdown.splitlines(), 1):
        fenced ^= line.lstrip().startswith("```")
        if fenced or line.lstrip().startswith("|"):
            continue
        stated = _PARAMETER_LINE.match(line)
        if stated:
            if tool:
                yield number, tool, _listed_parameters(stated.group(1))
            continue
        heading = _HEADING.match(line)
        if heading or line.startswith("#"):
            named = {w for w in re.findall(r"\w+", line) if w in schemas}
            tool = named.pop() if heading and len(named) == 1 else None


def check_file(path, schemas, methods=()):
    """[(line, problem)] for a Python, markdown or reStructuredText file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".py":
        return check_python(text, schemas, methods)
    problems = []
    for block in _PY_FENCE.finditer(text):
        part = block.lastindex
        first = text.count("\n", 0, block.start(part))
        source = textwrap.dedent(
            re.sub(r"(?m)^\s+:\w+:.*$", "", block.group(part))
            if part == 2
            else block.group(part)
        )
        problems += [
            (first + n, problem)
            for n, problem in check_python(source, schemas, methods)
        ]
    seen = {problem for _, problem in problems}
    problems += [(0, p) for p in check_markdown(text, schemas) if p not in seen]
    lines = text.splitlines()
    problems += [
        (number, problem)
        for number, problem in documented_tools_that_do_not_exist(text, schemas)
        + check_inline_calls(text, schemas)
        if problem not in seen and not SUPPRESS.search(lines[number - 1])
    ]
    for number, tool, names in iter_documented_parameters(text, schemas):
        unknown = sorted(set(names) - set(schemas[tool][0]) - {"operation"})
        if unknown and schemas[tool][0] and not SUPPRESS.search(lines[number - 1]):
            problems.append((number, f"{tool}: lists undeclared parameters {unknown}"))
    return sorted(problems)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("paths", nargs="*", default=DEFAULT_PATHS)
    args = parser.parse_args(argv)
    schemas, methods = load_schemas(), tooluniverse_methods()
    total = 0
    for given in args.paths:
        base = ROOT / given
        for path in [base] if base.is_file() else sorted(base.rglob("*")):
            if path.suffix not in (".py", ".md", ".rst") or not path.is_file():
                continue
            shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
            if SKIP_DIRS & set(shown.parts) or str(shown).startswith("docs/tools"):
                continue
            if any(part in str(shown) for part in SKIP_DIR_PARTS):
                continue
            for line, problem in check_file(path, schemas, methods):
                total += 1
                print(f"{shown}:{line or '?'}: {problem}")
    print(f"{total} problem(s)")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
