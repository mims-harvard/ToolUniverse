"""Searching must not import markitdown, which brings in onnxruntime."""

import json
import os
import subprocess
import sys
import types

import pytest

from tooluniverse import lazy_markitdown

pytestmark = pytest.mark.unit

MODULES = (
    "arxiv_tool",
    "biostudies_tool",
    "core_tool",
    "semantic_scholar_tool",
    "unified_guideline_tools",
)


def test_the_tools_that_convert_load_without_it():
    code = (
        "import importlib, json, sys\n"
        f"for name in {MODULES!r}:\n"
        "    importlib.import_module('tooluniverse.' + name)\n"
        "from tooluniverse import ToolUniverse\n"
        "tu = ToolUniverse(load_workspace=False)\n"
        "tu.load_tools(categories=['arxiv', 'core', 'semantic_scholar', 'biostudies'])\n"
        "assert len([tu.init_tool(c) for c in tu.all_tools]) >= 8\n"
        "print(json.dumps([m for m in ('markitdown', 'onnxruntime') if m in sys.modules]))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "TOOLUNIVERSE_LIGHT_IMPORT": "true"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == []


def test_the_converter_is_built_once_on_first_use(monkeypatch):
    built = []

    class Converter:
        def __init__(self):
            built.append(self)

        def convert(self, path):
            return f"text of {path}"

    fake = types.ModuleType("markitdown")
    fake.MarkItDown = Converter
    monkeypatch.setitem(sys.modules, "markitdown", fake)

    converter = lazy_markitdown.MarkItDown()
    assert converter and built == []
    assert converter.convert("a.pdf") == "text of a.pdf"
    assert converter.convert("b.pdf") == "text of b.pdf"
    assert len(built) == 1


def test_the_real_one_converts():
    pytest.importorskip("markitdown")
    import io

    result = lazy_markitdown.MarkItDown().convert_stream(
        io.BytesIO(b"<html><body><h1>Title</h1></body></html>"), file_extension=".html"
    )
    assert "Title" in result.text_content
