#!/usr/bin/env python3
"""Check that skills, examples and docs read fields the Open Targets tools give.

Open Targets renames and drops fields (``knownDrugs``, ``isApproved``), and a
script that reads the old name with ``.get()`` then reports "none found". What a
tool gives is known without a call: its GraphQL query names every field, and its
``return_schema`` the ones ToolUniverse adds.

Checked, each against the one tool it belongs to:

* Python (files, and fenced blocks in markdown): string keys read from a value
  that came from a call naming an ``OpenTargets_*`` tool, followed through
  assignments, loops and comprehensions;
* markdown: a response written as ``{data: {target: {...}}}`` or as
  ``data.target.x`` beside the name of the tool.

Anything that cannot be traced to one tool is left alone, so a name in prose or
a value handed to another function is never reported.

Usage:
    python scripts/check_open_targets_fields.py            # everything shipped
    python scripts/check_open_targets_fields.py skills/tooluniverse-gwas-drug-discovery
Exit status is 1 when any problem is found.
"""

import argparse
import ast
import json
import re
import sys
from pathlib import Path

from graphql import parse
from graphql.language import FieldNode, InlineFragmentNode, OperationDefinitionNode

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "src" / "tooluniverse" / "data"
DEFAULT_PATHS = ("skills", "examples", "docs", "src/tooluniverse/compose_scripts")
# Generated from the tool configs, or not ours to edit.
SKIP_PARTS = {"tools", "_build", "__pycache__", "node_modules"}

_TOOL = re.compile(r"\bOpenTargets_[A-Za-z0-9_]+")
_FENCE = re.compile(
    r"^[ \t]*```(?:python|py)[ \t]*\n(.*?)^[ \t]*```"
    r"|^\.\. code-block:: python[ \t]*\n((?:[ \t]+\S[^\n]*\n|[ \t]*\n)+)",
    re.S | re.M,
)
_TOKEN = re.compile(r"[{}\[\],:]|\.\.\.|[^\s{}\[\],:]+")
_DOTTED = re.compile(r"\bdata(?:\.[A-Za-z_]\w*(?:\[\w*\])?)+")
# Every tool answers with these around its own fields.
_ENVELOPE = ("status", "data", "error", "metadata", "message")


# A tree maps a field to the tree below it; lists are transparent, and an empty
# tree is a value whose inside is not declared and is not judged.
def _merge(into, other):
    for key, below in other.items():
        _merge(into.setdefault(key, {}), below)
    return into


def _from_query(selection_set):
    tree = {}
    for node in selection_set.selections if selection_set else ():
        if isinstance(node, FieldNode):
            name = (node.alias or node.name).value
            _merge(tree.setdefault(name, {}), _from_query(node.selection_set))
        elif isinstance(node, InlineFragmentNode):
            _merge(tree, _from_query(node.selection_set))
    return tree


def _from_schema(schema):
    tree = {}
    if isinstance(schema, dict):
        for key, below in (schema.get("properties") or {}).items():
            _merge(tree.setdefault(key, {}), _from_schema(below))
        _merge(tree, _from_schema(schema.get("items")))
        for variants in ("oneOf", "anyOf", "allOf"):
            for variant in schema.get(variants) or ():
                _merge(tree, _from_schema(variant))
    return tree


def query_tree(tool):
    """The fields the query of a tool config asks for, below ``data``."""
    tree = {}
    if tool.get("query_schema"):
        for node in parse(tool["query_schema"]).definitions:
            if isinstance(node, OperationDefinitionNode):
                _merge(tree, _from_query(node.selection_set))
    return tree


def schema_tree(tool):
    """The fields its return_schema declares, below ``data``."""
    declared = _from_schema(tool.get("return_schema"))
    return declared.get("data", declared)


def load_trees(data_dir=DATA_DIR):
    """{tool name: tree of the fields it can answer with}."""
    trees = {}
    for path in sorted(Path(data_dir).glob("*.json")):
        entries = json.loads(path.read_text(encoding="utf-8"))
        for tool in entries if isinstance(entries, list) else ():
            name = tool.get("name", "") if isinstance(tool, dict) else ""
            if name.startswith("OpenTargets_"):
                tree = {key: {} for key in _ENVELOPE}
                tree["data"] = _merge(schema_tree(tool), query_tree(tool))
                trees[name] = tree
    return trees


class _Reader:
    """Follows the answers of Open Targets calls through one piece of Python."""

    def __init__(self, trees):
        self.trees = trees
        self.problems = []

    def _step(self, value, key, line):
        """``value`` is (tool, path, tree); returns the value under ``key``."""
        tool, path, tree = value
        if not tree:
            return None
        if key in tree:
            return tool, (*path, key), tree[key]
        if not path:
            # A helper of the script may have unwrapped the envelope already;
            # any other key here belongs to that helper.
            data = tree["data"]
            return (tool, ("data", key), data[key]) if key in data else None
        self.problems.append((line, tool, ".".join((*path, key))))
        return None

    def _called_tool(self, node):
        named = set()
        for part in [node.func, *node.args, *(k.value for k in node.keywords)]:
            for inner in ast.walk(part):
                for attribute in ("value", "attr", "id"):
                    name = getattr(inner, attribute, None)
                    if isinstance(name, str) and name in self.trees:
                        named.add(name)
        return named.pop() if len(named) == 1 else None

    def value(self, node, env):
        """The Open Targets value of an expression, or None; checks what it reads."""
        if isinstance(node, ast.Name):
            return env.get(node.id)
        if isinstance(node, (ast.Await, ast.Starred, ast.NamedExpr)):
            return self.value(node.value, env)
        if isinstance(node, ast.Subscript):
            value = self.value(node.value, env)
            self.value(node.slice, env)
            if value and isinstance(node.slice, ast.Constant):
                if isinstance(node.slice.value, str):
                    return self._step(value, node.slice.value, node.lineno)
            return value
        if isinstance(node, (ast.BoolOp, ast.IfExp)):
            parts = (
                node.values
                if isinstance(node, ast.BoolOp)
                else [node.test, node.body, node.orelse]
            )
            found = [self.value(part, env) for part in parts]
            if isinstance(node, ast.IfExp):
                found = found[1:]
            return next((value for value in found if value), None)
        if isinstance(node, ast.Call):
            return self._call(node, env)
        if isinstance(
            node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
        ):
            inner = dict(env)
            for part in node.generators:
                self._bind(part.target, self.value(part.iter, inner), inner)
                for test in part.ifs:
                    self.value(test, inner)
            if isinstance(node, ast.DictComp):
                self.value(node.key, inner)
                self.value(node.value, inner)
                return None
            return self.value(node.elt, inner)
        if isinstance(node, ast.Lambda):
            return None
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self.value(child, env)
        return None

    def _call(self, node, env):
        func = node.func
        owner = self.value(func.value, env) if isinstance(func, ast.Attribute) else None
        arguments = [self.value(argument, env) for argument in node.args]
        for keyword in node.keywords:
            self.value(keyword.value, env)
        if owner:
            key = node.args[0] if node.args else None
            if func.attr == "get" and isinstance(key, ast.Constant):
                return self._step(owner, key.value, node.lineno)
            return None
        name = func.id if isinstance(func, ast.Name) else ""
        if name in ("list", "sorted", "reversed", "tuple", "next", "iter"):
            return arguments[0] if arguments else None
        if name == "enumerate":
            return ("enumerate", arguments[0]) if arguments and arguments[0] else None
        tool = self._called_tool(node)
        return (tool, (), self.trees[tool]) if tool else None

    def _bind(self, target, value, env):
        if value and value[0] == "enumerate":
            if isinstance(target, ast.Tuple) and len(target.elts) == 2:
                self._bind(target.elts[0], None, env)
                self._bind(target.elts[1], value[1], env)
                return
            value = None
        if isinstance(target, ast.Name):
            env[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._bind(element, None, env)

    def block(self, body, env):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.block(node.body, dict(env))
                continue
            if isinstance(node, ast.Assign):
                value = self.value(node.value, env)
                for target in node.targets:
                    self._bind(target, value, env)
                continue
            if isinstance(node, ast.AnnAssign):
                self._bind(node.target, node.value and self.value(node.value, env), env)
                continue
            if isinstance(node, (ast.For, ast.AsyncFor)):
                self._bind(node.target, self.value(node.iter, env), env)
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr) and child is not getattr(
                    node, "target", None
                ):
                    if not isinstance(node, (ast.For, ast.AsyncFor)):
                        self.value(child, env)
                elif isinstance(child, ast.withitem):
                    self.value(child.context_expr, env)
            for part in ("body", "orelse", "finalbody"):
                self.block(getattr(node, part, None) or [], env)
            for handler in getattr(node, "handlers", None) or []:
                self.block(handler.body, env)


def check_python(source, trees):
    """[(line, tool, path)] of the fields read that the tool does not give."""
    try:
        module = ast.parse(source)
    except SyntaxError:
        return []
    reader = _Reader(trees)
    reader.block(module.body, {})
    return sorted(set(reader.problems))


def _read_shape(tokens):
    """The tree of a ``{a, b: {c}, d: [{e}]}`` shape; tokens[0] opened it."""
    tree, key = {}, None
    while tokens:
        token = tokens.pop(0)
        if token in "}]":
            return tree
        if token in "{[":
            below = _read_shape(tokens)
            _merge(tree if key is None else tree.setdefault(key, {}), below)
        elif token == ":":
            continue
        elif token == ",":
            key = None
        elif key is None and re.fullmatch(r"[\"']?[A-Za-z_]\w*[\"']?", token):
            key = token.strip("\"'")
            tree.setdefault(key, {})
    return tree


def _not_given(shape, tree, path=()):
    for key, below in shape.items():
        if tree and key not in tree:
            yield (*path, key)
        else:
            yield from _not_given(below, tree.get(key, {}), (*path, key))


def _shapes(line):
    """(position, tree) of every answer written out in a line of markdown."""
    for start in re.finditer(r"\{[\"']?data[\"']?\s*:", line):
        yield start.start(), _read_shape(_TOKEN.findall(line[start.start() + 1 :]))
    for dotted in _DOTTED.finditer(line):
        shape = below = {}
        for key in re.sub(r"\[\w*\]", "", dotted.group()).split("."):
            below = below.setdefault(key, {})
        yield dotted.start(), shape


def check_markdown(text, trees):
    problems = []
    for block in _FENCE.finditer(text):
        part = block.lastindex
        first = text.count("\n", 0, block.start(part))
        lines = block.group(part).split("\n")
        if part == 2:  # the options of an rst directive
            lines = ["" if re.match(r"\s+:\w+:", line) else line for line in lines]
        margin = min(
            (len(line) - len(line.lstrip()) for line in lines if line.strip()),
            default=0,
        )
        source = "\n".join(line[margin:] for line in lines)
        problems += [(first + n, t, p) for n, t, p in check_python(source, trees)]
    tool = None
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        named = [m for m in _TOOL.finditer(line) if m.group() in trees]
        if not named and (
            re.search(r"\b[A-Za-z]+_\w+\(", line)
            or (
                not line.strip()
                if fenced
                else re.match(r"\s*(#+ |\||[-*]? ?(\*\*)?`?[A-Za-z]+_\w+)", line)
            )
        ):
            tool = None  # another tool, row, section or step

        # A shape belongs to the tool named before it: on its line, else above.
        for start, shape in _shapes(line):
            before = [m.group() for m in named if m.start() < start]
            owner = before[-1] if before else tool
            if owner:
                problems += [
                    (number, owner, ".".join(path))
                    for path in _not_given(shape, trees[owner])
                ]
        if named:
            tool = named[-1].group() if len({m.group() for m in named}) == 1 else None
    return sorted(set(problems))


def check_file(path, trees):
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if "OpenTargets_" not in text:
        return []
    return (check_python if path.suffix == ".py" else check_markdown)(text, trees)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("paths", nargs="*", default=DEFAULT_PATHS)
    args = parser.parse_args(argv)
    trees = load_trees()
    failed = False
    for given in args.paths:
        base = ROOT / given
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        for path in files:
            if path.suffix not in (".py", ".md", ".rst") or not path.is_file():
                continue
            if SKIP_PARTS & set(path.relative_to(ROOT).parts[:-1]):
                continue
            for line, tool, field in check_file(path, trees):
                failed = True
                print(f"{path.relative_to(ROOT)}:{line}: {tool} gives no {field}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
