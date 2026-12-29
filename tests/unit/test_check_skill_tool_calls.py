"""scripts/check_skill_tool_calls.py flags wrong tool calls in skill markdown."""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SPEC = importlib.util.spec_from_file_location(
    "check_skill_tool_calls",
    Path(__file__).parent.parent.parent / "scripts" / "check_skill_tool_calls.py",
)
checker = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(checker)

SCHEMAS = {
    "Foo_search": ({"query", "limit"}, {"query"}),
    "Foo_get": ({"foo_id"}, {"foo_id"}),
    "Foo_list": ({"page"}, set()),
}


def _md(code):
    return "text\n\n```python\n" + code + "\n```\n"


def _check(code):
    return checker.check_markdown(_md(code), SCHEMAS)


def test_valid_call_passes():
    assert _check('tu.tools.Foo_search(query="x", limit=3)') == []


def test_unknown_argument_is_reported():
    (problem,) = _check('tu.tools.Foo_search(query="x", size=3)')
    assert "Foo_search" in problem and "'size'" in problem


def test_missing_required_argument_is_reported():
    (problem,) = _check("tu.tools.Foo_get()")
    assert "missing_required=['foo_id']" in problem


def test_nonexistent_tool_is_reported_only_for_a_known_prefix():
    assert _check("tu.tools.Foo_delete(x=1)") == ["Foo_delete: no such tool"]
    assert _check("tu.tools.Zzz_delete(x=1)") == []  # prefix not shared by 2+ tools


def test_wrapper_options_are_not_tool_arguments():
    assert _check('tu.tools.Foo_search(query="x", use_cache=True)') == []


def test_splat_arguments_skip_the_required_check():
    assert _check("tu.tools.Foo_get(**params)") == []


def test_positional_calls_are_skipped():
    assert _check('tu.tools.Foo_search("x")') == []


def test_wrong_usage_examples_are_suppressed():
    assert _check("# WRONG - rejected\ntu.tools.Foo_search(query='x', size=3)") == []
    assert _check("# ❌ bad\ntu.tools.Foo_search(query='x', size=3)") == []
    assert _check("tu.tools.Foo_search(query='x', size=3)  # noqa: skill-call") == []
    assert _check("# noqa: skill-call\ntu.tools.Foo_search(query='x', size=3)") == []


def test_cli_json_form_is_checked():
    (problem,) = _check("""tu run Foo_search '{"query": "x", "bogus": 1}'""")
    assert "'bogus'" in problem


def test_dict_form_is_checked():
    (problem,) = _check("tu.run({'name': 'Foo_get', 'arguments': {'foo': 'x'}})")
    assert "'foo'" in problem and "missing_required=['foo_id']" in problem


def test_a_call_through_a_helper_of_the_file_is_checked():
    helper = "def run(name, **arguments):\n    return call(name, arguments)\n\n\n"
    good = "run('Foo_search', query='x')\n"
    bad = "run('Foo_search', q='x')\n"
    assert not checker.check_python(helper + good, SCHEMAS)
    assert "unknown=['q']" in checker.check_python(helper + bad, SCHEMAS)[0][1]
    # another function given a tool's name is no call of the tool
    assert not checker.check_python("log('Foo_search', level='x')\n", SCHEMAS)


def test_the_shared_client_is_not_taken_for_a_tool():
    assert not checker.check_python(
        "from tooluniverse.tools import get_shared_client\nget_shared_client()\n",
        SCHEMAS,
    )


def test_calls_outside_code_fences_are_ignored():
    assert checker.check_markdown("prose tools.Foo_get() and more", SCHEMAS) == []


TYPED = {
    "Foo_search": (
        checker.Declared(
            {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
                "species": {"type": "string", "enum": ["human", "mouse"]},
                "genes": {"type": "array"},
            }
        ),
        {"query"},
    )
}


def _typed(code):
    return [problem for _, problem in checker.check_python(code, TYPED)]


def test_a_literal_of_the_wrong_type_is_reported():
    (problem,) = _typed('tu.tools.Foo_search(query=["x"])')
    assert "query: array given, string expected" in problem
    (problem,) = _typed('tu.tools.Foo_search(query="x", limit=1.5)')
    assert "limit: number given, integer expected" in problem


def test_coercible_literals_are_accepted():
    """ToolUniverse coerces a string to a number and wraps one in a list."""
    assert _typed('tu.tools.Foo_search(query="x", limit="5")') == []
    assert _typed('tu.tools.Foo_search(query="x", genes="TP53")') == []


def test_a_value_outside_the_declared_choices_is_reported():
    (problem,) = _typed('tu.tools.Foo_search(query="x", species="rat")')
    assert "'rat' is not one of ['human', 'mouse']" in problem
    assert _typed('tu.tools.Foo_search(query="x", species="mouse")') == []


def test_a_variable_is_not_judged():
    assert _typed("tu.tools.Foo_search(query=term, limit=rows)") == []


def test_a_method_the_class_does_not_have_is_reported():
    methods = {"run", "load_tools"}
    (problem,) = checker.check_python(
        'tu.run_tool("Foo_search", {"query": "x"})', TYPED, methods
    )
    assert problem == (1, "ToolUniverse has no method run_tool")
    assert checker.check_python('tu.run({"name": "x"})', TYPED, methods) == []


def test_the_real_class_has_run_and_not_run_tool():
    methods = checker.tooluniverse_methods()
    assert {"run", "load_tools", "list_built_in_tools"} <= methods
    assert "run_tool" not in methods and "execute_tool" not in methods
    # Attached by mcp_integration.py rather than defined in the class body.
    assert "load_mcp_tools" in methods


def test_names_created_by_an_mcp_server_are_not_reported():
    assert _check("tu.tools.mcp_my_analyzer(question='x')") == []


def test_the_marker_counts_inside_a_multi_line_call():
    code = (
        "tu.run(\n"
        "    {\n"
        '        "name": "Foo_get",  # noqa: skill-call\n'
        '        "arguments": {},\n'
        "    }\n"
        ")\n"
    )
    assert checker.check_python(code, SCHEMAS) == []


def _page(tmp_path, text, schemas=TYPED):
    page = tmp_path / "page.md"
    page.write_text(text, encoding="utf-8")
    return checker.check_file(page, schemas)


def test_a_table_listing_an_undeclared_parameter_is_reported(tmp_path):
    (problem,) = _page(
        tmp_path,
        "| Tool | Parameters |\n"
        "|------|------------|\n"
        "| `Foo_search` | `query`, `size` |\n",
    )
    assert problem == (3, "Foo_search: lists undeclared parameters ['size']")


def test_a_parameters_line_under_a_tool_heading_is_reported(tmp_path):
    (problem,) = _page(tmp_path, "### `Foo_search`\n\nParameters: `query`, `size`\n")
    assert problem == (3, "Foo_search: lists undeclared parameters ['size']")


def test_a_table_of_declared_parameters_passes(tmp_path):
    assert (
        _page(
            tmp_path,
            "| Tool | Parameters | Note |\n"
            "|------|------------|------|\n"
            "| `Foo_search` | `query`, `limit` | not `size` |\n",
        )
        == []
    )


def test_real_schemas_load():
    schemas = checker.load_schemas()
    assert len(schemas) > 2000
    props, required = schemas["ChEMBL_search_activities"]
    assert "target_chembl_id" in props and "target_chembl_id__exact" not in props


def test_nonexistent_tool_is_reported_in_cli_and_dict_forms_too():
    assert _check("""tu run Foo_delete '{"x": 1}'""") == ["Foo_delete: no such tool"]
    assert _check("tu.run({'name': 'Foo_delete', 'arguments': {'x': 1}})") == [
        "Foo_delete: no such tool"
    ]
    assert _check("tu.run({'name': 'Alice_smith', 'arguments': {'x': 1}})") == []


def test_no_doc_shows_a_tool_call_the_schemas_reject(capsys):
    """Guard: the documentation must not show calls the tools would refuse."""
    status = checker.main([str(Path(checker.ROOT) / "docs")])
    assert status == 0, capsys.readouterr().out


def test_no_skill_shows_a_tool_call_the_schemas_reject(capsys):
    """Guard: skills must not document undeclared arguments or nonexistent tools.

    Fails with the offending file, tool and arguments. Mark a deliberate
    wrong-usage example with WRONG, ❌ or `# noqa: skill-call` on or above it.
    """
    status = checker.main([str(Path(checker.ROOT) / "skills")])
    output = capsys.readouterr().out
    assert status == 0, output


def test_an_operation_value_the_tool_refuses_is_reported():
    """`operation` is filled from the config, but a page that passes one must
    pass a value the tool accepts: HMDB_get_metabolite declares const
    "get_info" and refuses "get_metabolite"."""
    schemas = {
        "Foo_get_thing": (
            checker.Declared(
                {
                    "operation": {"type": "string", "const": "get_info"},
                    "thing_id": {"type": "string"},
                }
            ),
            set(),
        )
    }
    ((_, problem),) = checker.check_python(
        'tu.tools.Foo_get_thing(operation="get_thing", thing_id="A1")', schemas, None
    )
    assert "operation" in problem and "get_info" in problem
    assert (
        checker.check_python(
            'tu.tools.Foo_get_thing(operation="get_info", thing_id="A1")', schemas, None
        )
        == []
    )


def test_an_operation_the_config_pins_is_an_unknown_argument():
    """CellMarker_search_by_gene and its siblings pin their operation in
    ``fields.operation`` and declare no such property. A page that tells a
    caller to pass one names an argument the tool does not take, so `operation`
    is checked against the declaration like any other name. Where a config does
    declare it (PharmacoDB and the rest), passing it stays right."""
    (problem,) = _check('tu.tools.Foo_search(query="x", operation="search")')
    assert "unknown=['operation']" in problem
    declares = {"Foo_search": ({"query", "operation"}, {"query"})}
    assert (
        checker.check_markdown(
            _md('tu.tools.Foo_search(query="x", operation="search")'), declares
        )
        == []
    )


def test_a_call_built_from_a_variable_is_skipped_not_a_crash():
    """tu.run(call) names no tool; the checker used to raise on it."""
    assert _check("call = {'name': name, 'arguments': {}}\ntu.run(call)") == []


def test_the_package_and_remote_tools_are_part_of_the_schemas():
    """data/packages/ and data/remote_tools/ hold loadable tools too; leaving
    them out reported get_numpy_info as a tool that does not exist."""
    schemas = checker.load_schemas()
    assert "get_numpy_info" in schemas
    assert "get_biopython_info" in schemas
    assert "boltz2_docking" in schemas


def test_retired_configs_are_not_loaded():
    """broken_apis/ holds withdrawn tools: a page still calling one of those by
    a name no live config carries must be reported, so the directory is left
    out of the schemas."""
    retired_dir = Path(checker.DATA_DIR) / "broken_apis"
    assert list(retired_dir.glob("*.json")), "no retired configs to check against"
    loaded = checker._config_files(checker.DATA_DIR)
    assert loaded, "no configs loaded at all"
    assert not [path for path in loaded if retired_dir in path.parents]


def test_a_table_naming_a_tool_that_does_not_exist_is_reported(tmp_path):
    """No parameters stand beside it; the name alone was never looked at."""
    page = """
| Tool | Returns |
|------|---------|
| `Foo_delete` | nothing |
| Foo_remove | nothing |
| `Foo_get(foo_id)` | a foo |
| `Zzz_delete` | the prefix belongs to no tool |

| Primary tool | Library |
|---|---|
| `Foo_get` | `Foo_2024` |
"""
    assert _page(tmp_path, page, SCHEMAS) == [
        (4, "Foo_delete: no such tool"),
        (5, "Foo_remove: no such tool"),
    ]


def test_a_heading_naming_a_tool_that_does_not_exist_is_reported(tmp_path):
    page = "### Foo_delete\n\n### `Foo_get`\n\n### Foo_delete in words\n"
    assert _page(tmp_path, page, SCHEMAS) == [(1, "Foo_delete: no such tool")]


def test_a_call_in_running_text_is_checked(tmp_path):
    """A sketch may leave arguments out, but not give one the tool lacks."""
    ((line, problem),) = _page(
        tmp_path,
        "Ask `Foo_search(limit=3)` or `Foo_get(...)`,\n"
        'then `Foo_search(query="x", size=3)`.\n',
        SCHEMAS,
    )
    assert line == 2 and "'size'" in problem and "Foo_search" in problem


def test_a_column_of_wrong_calls_is_not_reported(tmp_path):
    page = "| Wrong | Correct |\n|---|---|\n| `Foo_get(id=1)` | `Foo_get(foo_id=1)` |\n"
    assert _page(tmp_path, page, SCHEMAS) == []


def test_a_bare_call_in_an_untagged_fence_is_checked():
    """Most fences in the guides carry no language tag and spell the call
    without the tools. prefix, so their arguments went unread."""
    page = "Steps:\n\n```\nFoo_search(query='x', size=3)\n```\n"
    assert checker.check_markdown(page, SCHEMAS) == [
        "Foo_search: unknown=['size'] missing_required=[]"
    ]


def test_a_bare_name_is_a_call_only_when_it_is_a_tool_of_its_own():
    """The guards against noise: a name the page defines itself, a method of
    the library, and a name with a space before the bracket."""
    defined = "```\ndef Foo_search(**kw):\n    pass\n\n\nFoo_search(size=3)\n```\n"
    assert checker.check_markdown(defined, SCHEMAS) == []
    assigned = "```\nFoo_search = helper\nFoo_search(size=3)\n```\n"
    assert checker.check_markdown(assigned, SCHEMAS) == []
    library = "```\nFoo_search(size=3)\n```\n"
    assert checker.check_markdown(library, SCHEMAS, {"Foo_search"}) == []
    prose = "```\nFoo_search (query, size) returns rows\n```\n"
    assert checker.check_markdown(prose, SCHEMAS) == []
    # A bare name with nothing in the brackets points at the tool, so a
    # required argument is not missing there.
    assert checker.check_markdown("```\nFoo_get()\n```\n", SCHEMAS) == []


def test_the_real_library_names_are_read_from_four_files():
    """api_names is wider than tooluniverse_methods: a bare list_tools(...) in a
    page is a call of the server, not of a tool that carries the same name."""
    names = checker.api_names()
    assert {"run", "load_tools", "load_mcp_tools"} <= names
    assert "SMCP" in names


def test_a_row_marked_wrong_is_checked_where_it_claims_to_be_right(tmp_path):
    """The marker suppressed the whole row, so a correctness table whose
    Correct cell was itself wrong was the one thing the checker could not see."""
    page = (
        "| Tool | Wrong | Correct |\n"
        "|---|---|---|\n"
        "| `Foo_get` | WRONG: `id` | `foo` |\n"
    )
    assert _page(tmp_path, page, SCHEMAS) == [
        (3, "Foo_get: lists undeclared parameters ['foo']")
    ]


def test_a_correct_column_that_names_a_declared_parameter_passes(tmp_path):
    page = (
        "| Tool | WRONG | CORRECT |\n|---|---|---|\n| `Foo_get` | `id` | `foo_id` |\n"
    )
    assert _page(tmp_path, page, SCHEMAS) == []


def test_a_blanked_fence_keeps_the_offsets_of_the_document():
    """Positions are taken from the blanked text and read against the original,
    so the two must agree character for character. Replacing a fence with its
    newlines alone shortens the document and moves every later position: a hit
    at line 34 below came out as line 7."""
    page = "```\n" + "code\n" * 30 + "```\n\nAsk `Foo_search(size=3)`.\n"
    blank = checker._blank_fences(page)
    assert len(blank) == len(page)
    assert blank.index("Ask") == page.index("Ask")
    assert page.count("\n", 0, blank.index("Ask")) + 1 == 34
    assert blank.splitlines()[3].strip() == ""


def test_a_placeholder_is_no_value():
    assert _typed("tu.tools.Foo_search(query=..., limit=...)") == []


def test_no_example_shows_a_tool_call_the_schemas_reject(capsys):
    """Guard: examples/ must not call tools that no longer exist.

    An example is the first thing a reader runs. Fails with the offending
    file, tool and arguments; mark a deliberate wrong call with
    `# noqa: skill-call` on or inside it.
    """
    status = checker.main([str(Path(checker.ROOT) / "examples")])
    assert status == 0, capsys.readouterr().out


def test_the_pull_request_workflow_runs_the_checker():
    """A checker nothing runs is the same as no checker.

    This script shipped with the skills and no workflow ever invoked it; the
    only thing aiming it at the repository was the test above, over examples/
    alone, which left skills/, docs/ and the compose scripts unguarded. Assert
    the wiring, not just the logic, so the gate cannot go back to being an
    orphan.
    """
    workflow = (Path(checker.ROOT) / ".github/workflows/tests.yml").read_text()

    assert "on:\n  push:" in workflow and "pull_request:" in workflow
    for script in (
        "scripts/check_skill_tool_calls.py",
        "scripts/validate_documentation.py",
        "scripts/check_open_targets_fields.py",
    ):
        assert f"python {script}" in workflow, script


def test_the_default_scope_covers_every_place_a_call_ships():
    """The gate runs the checker with no arguments, so its default scope is the
    gate's scope: a directory missing here is a directory nothing checks."""
    assert set(checker.DEFAULT_PATHS) >= {
        "skills",
        "examples",
        "docs",
        "src/tooluniverse/compose_scripts",
    }
    for given in checker.DEFAULT_PATHS:
        assert (Path(checker.ROOT) / given).exists(), given
