#!/usr/bin/env python3
"""Statically check that tool calls in skills, examples and docs match the tool schemas.

For every call written as ``tools.NAME(kw=...)``, ``tu run NAME '{json}'``,
``call("NAME", {...})`` or ``{"name": "NAME", "arguments": {...}}``, in markdown,
reStructuredText and Python files, for a bare ``NAME(kw=...)`` inside a code
fence of any language (or none), and for ```NAME(kw=...)``` in running text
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
In a table that sets wrong usage beside right usage, the marker suppresses the
Wrong *cell* only: the Correct cell is a claim and is checked, because a
correctness table whose Correct column is itself wrong is the worst page of all.

A bare ``NAME(...)`` counts as a call only when ``NAME`` is one of the loaded
tools and the document does not define it itself (a ``def``, a ``class``, an
assignment or an import) and it is not a method of ``ToolUniverse`` or of the
MCP server. ``NAME (...)`` with a space before the bracket is running text.

Usage:
    python scripts/check_skill_tool_calls.py            # everything shipped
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
# Every name the Python and MCP surface defines: a bare call of one of these is
# a call of the library, even where a tool happens to carry the same name.
API_FILES = (
    CLASS_FILE,
    MCP_FILE,
    ROOT / "src" / "tooluniverse" / "smcp.py",
    ROOT / "src" / "tooluniverse" / "__init__.py",
)
# Everywhere a shipped tool call can be written. compose_scripts is executable
# code, not prose: a wrong argument there is rejected at run time rather than
# merely read, and check_open_targets_fields.py already scans it for the same
# class of defect. plugin/ and plugins/ carry the synced copies of skills/ that
# the marketplace serves, so a sync that drops behind ships the stale call.
DEFAULT_PATHS = (
    "skills",
    "examples",
    "docs",
    "src/tooluniverse/compose_scripts",
    "plugin",
    "plugins",
    "README.md",
)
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

_FENCE = re.compile(r"^[ \t]*```[A-Za-z0-9_+-]*[ \t]*\n(.*?)^[ \t]*```", re.S | re.M)
_PY_CALL = re.compile(r"tools\.([A-Za-z0-9_]+)\(")
# A call written without the tools. prefix. No space before the bracket: "NAME ("
# in running text is prose. A leading "." or word character means an attribute or
# a longer identifier, which the tools. form above already covers.
_BARE_CALL = re.compile(r"(?<![\w.])([A-Za-z][A-Za-z0-9_]*)\(")
# Names the page defines itself, which are therefore not calls of a tool.
_LOCAL_NAME = (
    re.compile(r"^[ \t]*(?:async +)?def +([A-Za-z_]\w*)", re.M),
    re.compile(r"^[ \t]*class +([A-Za-z_]\w*)", re.M),
    re.compile(r"^[ \t]*([A-Za-z_]\w*)[ \t]*=[ \t]*(?!=)", re.M),
    re.compile(r"\b(?:from|import) +([\w.]+)"),
    re.compile(r"\bimport +\w+ +as +([A-Za-z_]\w*)"),
)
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
    """The arguments of a call, from just after its "(". Brackets in a string
    literal do not count, so ``f(x="a)b")`` yields the whole argument."""
    depth, i, quote = 1, start, ""
    while i < len(text) and depth:
        character = text[i]
        if quote:
            if character == "\\":
                i += 2
                continue
            if character == quote:
                quote = ""
        elif character in "\"'":
            quote = character
        else:
            depth += (character == "(") - (character == ")")
        i += 1
    return text[start : i - 1]


def locally_defined(text):
    """Names the document defines itself: a def, a class, an assignment, an import."""
    return {name for pattern in _LOCAL_NAME for name in pattern.findall(text)}


def _literal_keys(source):
    try:
        value = json.loads(source)
    except ValueError:
        try:
            value = ast.literal_eval(source)
        except (ValueError, SyntaxError):
            return None
    return set(value) if isinstance(value, dict) else None


def iter_calls(markdown, schemas=(), ignore=()):
    """Yield (tool name, set of argument names or None, has_splat, position).

    ``schemas`` and ``ignore`` are only used for the bare ``NAME(...)`` form,
    which is a call of a tool only when the tool exists and the page does not
    define that name itself.
    """
    for block in _FENCE.finditer(markdown):
        text, base = block.group(1), block.start(1)
        for pattern in (_PY_CALL, _BARE_CALL):
            for m in pattern.finditer(text):
                if pattern is _BARE_CALL and (
                    m.group(1) not in schemas or m.group(1) in ignore
                ):
                    continue
                try:
                    call = ast.parse(
                        "f(" + _balanced(text, m.end()).strip().rstrip(",") + ")",
                        mode="eval",
                    ).body
                except SyntaxError:
                    continue
                if call.args:
                    continue
                names = {k.arg for k in call.keywords if k.arg} - WRAPPER_KWARGS
                splat = any(k.arg is None for k in call.keywords)
                # A bare NAME() with nothing in it names the tool rather than
                # calling it, so a required argument is not missing there.
                splat = splat or (pattern is _BARE_CALL and not call.keywords)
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
    unknown = sorted(a for a in args if props and a not in props)
    missing = [] if splat else sorted(r for r in required if r not in args)
    if unknown or missing:
        return f"{name}: unknown={unknown} missing_required={missing}"
    if isinstance(args, dict) and isinstance(props, Declared):
        for argument, node in args.items():
            refused = argument in props and _refused_value(node, props[argument])
            if refused:
                return f"{name}: {argument}: {refused}"
    return None


def check_markdown_lines(markdown, schemas, methods=()):
    """[(line, problem)] for the calls inside the code fences of one document."""
    families = _families(schemas)
    ignore = locally_defined(markdown) | set(methods or ())
    problems = []
    for name, args, splat, at, text, pos, _ in iter_calls(markdown, schemas, ignore):
        if not _suppressed(text, pos):
            problem = _problem(name, args, splat, schemas, families)
            if problem:
                problems.append((markdown.count("\n", 0, at) + 1, problem))
    return problems


def check_markdown(markdown, schemas, methods=()):
    """Return a list of human-readable problems for one markdown document."""
    return [problem for _, problem in check_markdown_lines(markdown, schemas, methods)]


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


def api_names(files=API_FILES):
    """Every name the Python and MCP surface defines, read without importing it.

    Wider than :func:`tooluniverse_methods`, which answers only "does the
    ToolUniverse class have this method". A bare ``list_tools(...)`` in a page
    is a call of the library, not of a tool of the same name.
    """
    names = set()
    for path in files:
        try:
            tree = ast.parse(Path(path).read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                names.add(node.attr)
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
# A cell under one of these shows what not to write; one under a "correct" title
# states what to write instead, and is read as a claim about the tool.
_WRONG_HEADER = re.compile(r"wrong|incorrect|mistake|instead of|avoid|don'?t", re.I)
# Plain "Use" is left out on purpose: it titles a column of what a tool is for.
_CORRECT_HEADER = re.compile(
    r"^(?:correct|right|fix(?:ed)?|use (?:this|instead)|should be)"
    r"(?: (?:param(?:eter)?s?|name|value|call|usage|form))?$",
    re.I,
)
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


def _blank_fences(markdown):
    """Every code fence replaced by spaces, in place.

    Character for character: a substitution that shortens the text drifts every
    line number taken from it, which misreported a hit at line 368 as line 43.
    """
    return _FENCE.sub(lambda block: re.sub(r"[^\n]", " ", block.group()), markdown)


def _right_cells(titles, cells):
    """The cells of a row that are not under a "Wrong" title."""
    return [
        cell
        for title, cell in zip(titles, cells)
        if not _WRONG_HEADER.search(title.strip("* "))
    ]


def check_inline_calls(markdown, schemas):
    """[(line, problem)] for calls such as `TOOL(query="x")` outside code blocks.

    They are sketches, so a missing argument is no problem. A cell under a
    title such as "Wrong" shows what not to write.
    """
    text = _blank_fences(markdown)
    lines = dict(enumerate(text.splitlines(), 1))
    for number, titles, cells in iter_tables(markdown):
        lines[number] = " ".join(_right_cells(titles, cells))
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
    text = _blank_fences(markdown)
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
    """Yield (line, tool name, parameter names, the row is column-aware).

    From tables and from "Parameters:" lines. In a table the "Correct" column is
    read as well as the "Parameters" one, and the "Wrong" column is left out, so
    a row that carries a WRONG marker is still checked where it makes a claim.
    """
    for number, header, cells in iter_tables(markdown):
        right = _right_cells(header, cells)
        named = {w for c in right for w in re.findall(r"\w+", c) if w in schemas}
        if len(named) == 1:
            listed = [
                name
                for title, cell in zip(header, cells)
                if not _WRONG_HEADER.search(title.strip("* "))
                and (
                    _PARAMETER_HEADER.match(title.strip("* "))
                    or _CORRECT_HEADER.match(title.strip("* "))
                )
                for name in _listed_parameters(cell)
            ]
            yield number, named.pop(), listed, True
    tool = None
    fenced = False
    for number, line in enumerate(markdown.splitlines(), 1):
        fenced ^= line.lstrip().startswith("```")
        if fenced or line.lstrip().startswith("|"):
            continue
        stated = _PARAMETER_LINE.match(line)
        if stated:
            if tool:
                yield number, tool, _listed_parameters(stated.group(1)), False
            continue
        heading = _HEADING.match(line)
        if heading or line.startswith("#"):
            named = {w for w in re.findall(r"\w+", line) if w in schemas}
            tool = named.pop() if heading and len(named) == 1 else None


def check_file(path, schemas, methods=(), api=()):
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
    problems += [
        (number, problem)
        for number, problem in check_markdown_lines(text, schemas, api)
        if problem not in seen
    ]
    lines = text.splitlines()
    problems += [
        (number, problem)
        for number, problem in documented_tools_that_do_not_exist(text, schemas)
        + check_inline_calls(text, schemas)
        if problem not in seen and not SUPPRESS.search(lines[number - 1])
    ]
    for number, tool, names, column_aware in iter_documented_parameters(text, schemas):
        unknown = sorted(set(names) - set(schemas[tool][0]))
        quiet = not column_aware and SUPPRESS.search(lines[number - 1])
        if unknown and schemas[tool][0] and not quiet:
            problems.append((number, f"{tool}: lists undeclared parameters {unknown}"))
    return sorted(problems)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("paths", nargs="*", default=DEFAULT_PATHS)
    args = parser.parse_args(argv)
    schemas, methods, api = load_schemas(), tooluniverse_methods(), api_names()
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
            for line, problem in check_file(path, schemas, methods, api):
                total += 1
                print(f"{shown}:{line or '?'}: {problem}")
    print(f"{total} problem(s)")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
