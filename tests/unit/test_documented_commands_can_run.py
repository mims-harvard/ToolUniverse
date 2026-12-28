"""Every command line and MCP config in the documentation fits the real options."""

import argparse
import contextlib
import importlib
import io
import json
import re
import shlex
import textwrap

from pathlib import Path

import pytest
import yaml

from tooluniverse.default_config import default_tool_files

tomllib = pytest.importorskip("tomllib")

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"
]["scripts"]
# These read their options with argparse, so they can be asked without being run.
CHECKED = {
    "tooluniverse",
    "tooluniverse-mcp",
    "tooluniverse-smcp",
    "tooluniverse-smcp-server",
    "tooluniverse-smcp-stdio",
    "tooluniverse-http-api",
    "tu",
    "tu-datastore",
}
MODULES = {
    "tooluniverse.smcp_server": "tooluniverse-smcp",
    "tooluniverse.cli": "tu",
    "tooluniverse.database_setup.cli": "tu-datastore",
}
SHELL = {"bash", "shell", "sh", "console", "literal"}
STDIO = {"tooluniverse", "tooluniverse-smcp-stdio"}
PAGES = [
    page
    for pattern in (
        "*.md",
        "docs/**/*.rst",
        "docs/**/*.md",
        "examples/**/*.md",
        "skills/**/*.md",
        "plugin/commands/**/*.md",
        "plugin/*.md",
        "mcpb/*.md",
        "src/tooluniverse/**/*.md",
    )
    for page in sorted(REPO.glob(pattern))
    if not {"locale", "_build", "old"} & set(page.parts)
]


def _blocks(page):
    """(language, code) of every code block of a page."""
    text = page.read_text(encoding="utf-8")
    if page.suffix == ".rst":
        pattern = r"^( *)\.\. code-block:: *([\w-]+) *\n((?:\1 +.*\n|[ \t]*\n)+)"
        for match in re.finditer(pattern, text, re.M):
            yield match[2].lower(), textwrap.dedent(match[3])
        for match in re.finditer(r"::\n[ \t]*\n((?: +.*\n|[ \t]*\n)+)", text):
            if not match.string[: match.start()].endswith(("code-block", "include")):
                yield "literal", textwrap.dedent(match[1])
    else:
        pattern = r"^( *)(`{3,})([\w-]+)[^\n]*\n(.*?)^\1\2"
        for match in re.finditer(pattern, text, re.M | re.S):
            yield match[3].lower(), textwrap.dedent(match[4])


class _Parsed(Exception):
    """Carries the parser and the options it read."""


def _parse(name, arguments):
    """(parser, options) as the command reads them, or the message of its refusal."""
    module, function = SCRIPTS[name].split(":")
    main = getattr(importlib.import_module(module), function)
    original = argparse.ArgumentParser.parse_args

    def parse_only(self, *args, **kwargs):
        raise _Parsed(self, original(self, *args, **kwargs))

    output = io.StringIO()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(argparse.ArgumentParser, "parse_args", parse_only)
        patch.setattr("sys.argv", [name, *arguments])
        with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            try:
                main()
            except _Parsed as parsed:
                return parsed.args
            except SystemExit as stop:
                if not stop.code:  # --help, --version
                    return None, argparse.Namespace()
    return output.getvalue().strip().splitlines()[-1]


def _command(words):
    """(script, arguments) of a command line, or None when it is not one of ours."""
    words = [w for w in words if not re.fullmatch(r"[A-Z_][A-Z0-9_]*=.*", w)]
    for number, word in enumerate(words[:8]):
        name = word.rsplit("/", 1)[-1].split("==")[0]
        if word == "-m" and number and "python" in words[number - 1]:
            module = words[number + 1] if len(words) > number + 1 else ""
            if module.split(".")[0] != "tooluniverse":
                return None
            return MODULES.get(module, module), words[number + 2 :]
        if name in SCRIPTS and (number == 0 or words[0].endswith(("uv", "uvx"))):
            if words[number - 1] in ("--from", "--with", "--directory") and number:
                continue
            return name, words[number + 1 :]
        if number == 0 and not name.startswith(("uv", "python", "$")):
            return None
    return None


def _shell(code):
    """The command lines of a shell block that call one of our commands."""
    code = re.sub(r"\\\n\s*", " ", code)
    code = re.sub(r"\[[^\]\n]*\](?=[ \n]|$)", "", code)  # [OPTIONS]
    code = re.sub(r"<([\w .-]+)>", "PLACEHOLDER", code)
    lines = iter(code.splitlines())
    for line in lines:
        line = re.sub(r"^\s*[$>] ", "", line)
        if "<<" in line:  # skip the text of a here-document
            end = re.search(r"<<-?\s*['\"]?(\w+)", line)
            for text in lines:
                if end is None or text.strip() == end[1]:
                    break
            continue
        while True:
            try:
                lexer = shlex.shlex(line, posix=True, punctuation_chars="|&;<>()")
                lexer.whitespace_split = True
                words = list(lexer)
                break
            except ValueError:  # an open quote: the command goes on in the next line
                following = next(lines, None)
                if following is None:
                    words = []
                    break
                line += "\n" + following
        part = []
        for word in [*words, ";"]:
            if re.fullmatch(r"[|&;<>()]+", word):
                found = _command(part)
                if found:
                    yield found
                part = []
            else:
                part.append(word)


def _servers(value):
    """The command line of every MCP server in a config, whatever the client."""
    if isinstance(value, dict):
        command = value.get("command")
        if isinstance(command, (str, list)):
            first = [command] if isinstance(command, str) else command
            found = _command([*first, *map(str, value.get("args") or [])])
            if found:
                yield found
        for item in value.values():
            yield from _servers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _servers(item)


def _module_can_run(name):
    path = REPO / "src" / name.replace(".", "/")
    if (path / "__main__.py").is_file():
        return True
    path = path.with_suffix(".py")
    return path.is_file() and "__main__" in path.read_text(encoding="utf-8")


def _problem(name, arguments):
    if name not in SCRIPTS:
        return None if _module_can_run(name) else f"python -m {name} does not work"
    if name not in CHECKED:
        return None
    if arguments[:1] in (["PLACEHOLDER"], ["COMMAND"]):
        return None
    parsed = _parse(name, arguments)
    if isinstance(parsed, str):
        return None if "invalid choice: 'PLACEHOLDER'" in parsed else parsed
    options = parsed[1]
    for option in ("categories", "exclude_categories"):
        for category in getattr(options, option, None) or []:
            if category not in default_tool_files:
                return f"no category {category!r}"
    profile = getattr(options, "load", None)
    if profile and not re.match(r"hf:|https?://|.*\.(ya?ml|json)$", profile):
        return f"--load {profile}: neither hf:, a URL nor a file"
    return None


def test_every_console_script_exists():
    for name, target in SCRIPTS.items():
        module = target.split(":")[0].replace(".", "/")
        assert (REPO / "src" / f"{module}.py").is_file(), name


def test_every_documented_command_line_is_accepted():
    problems, seen = [], 0
    for page in PAGES:
        for language, code in _blocks(page):
            if language in SHELL and not re.search(r"^\s*tu = ", code, re.M):
                for name, arguments in _shell(code):
                    seen += 1
                    problem = _problem(name, arguments)
                    if problem:
                        where = page.relative_to(REPO)
                        problems.append(f"{where}: {name} {arguments}: {problem}")
    assert not problems, "\n".join(problems)
    assert seen > 300


def test_every_documented_mcp_config_starts_a_stdio_server():
    problems, seen = [], 0
    for page in PAGES:
        where = page.relative_to(REPO)
        for language, code in _blocks(page):
            if "tooluniverse" not in code or "command" not in code:
                continue
            if language not in ("json", "jsonc", "toml"):
                continue
            try:
                config = tomllib.loads(code) if language == "toml" else json.loads(code)
            except ValueError as error:
                problems.append(f"{where}: not valid {language}: {error}")
                continue
            for name, arguments in _servers(config):
                seen += 1
                problem = _problem(name, arguments)
                if not problem and name not in STDIO:
                    options = _parse(name, arguments)[1]
                    transport = getattr(options, "transport", "http")
                    if transport != "stdio":
                        problem = "starts an HTTP server, a client needs stdio"
                if problem:
                    problems.append(f"{where}: {name} {arguments}: {problem}")
    assert not problems, "\n".join(problems)
    assert seen > 50


@pytest.mark.parametrize("name", sorted(CHECKED))
def test_the_examples_in_the_help_of_a_command_are_accepted(name):
    required = {
        "tu": ["list"],
        "tu-datastore": ["search", "--collection", "c", "--query", "q"],
    }
    parsed = _parse(name, required.get(name, []))
    assert not isinstance(parsed, str), parsed
    problems = []
    for command, arguments in _shell(textwrap.dedent(parsed[0].epilog or "")):
        problem = _problem(command, arguments)
        if problem:
            problems.append(f"{command} {arguments}: {problem}")
    assert not problems, "\n".join(problems)


def test_the_command_reference_names_only_real_options_and_defaults():
    text = (REPO / "docs/reference/cli_tools.rst").read_text(encoding="utf-8")
    parts = re.split(r"^([\w-]+)\n~{3,}\n", text, flags=re.M)
    sections = [
        (name, re.sub(r"``tooluniverse-smcp`` \(.*?\)", "", section), "``")
        for name, section in zip(parts[1::2], parts[2::2])
        if name in CHECKED - {"tu", "tu-datastore"}
    ]
    page = REPO / "docs/guide/building_ai_scientists/mcp_support.rst"
    for _, code in _blocks(page):
        usage = re.match(r"([\w-]+) \[OPTIONS\]\n", code)
        if usage:
            sections.append((usage[1], code, ""))
    assert len(sections) >= 5
    problems = []
    for name, section, quote in sections:
        parser, defaults = _parse(name, [])
        for option in re.findall(rf"(?<![\w-]){quote}(--[\w-]+)", section):
            if option not in parser._option_string_actions:
                problems.append(f"{name} has no {option}")
        for option in ("host", "port", "workers"):
            for stated in re.findall(
                rf"--{option}(?:``\n +- | [A-Z]+ .*Default: )([\w.]+)", section
            ):
                if stated != str(getattr(defaults, option)):
                    problems.append(f"{name} --{option}: {stated} is not the default")
    assert not problems, "\n".join(problems)


def _tools_of_profiles():
    for page in PAGES:
        for language, code in _blocks(page):
            code = "\n".join(re.findall(r"^(?!.*<<|\s*EOF).*$", code, re.M))
            if language in ("yaml", "yml") and re.search(r"^tools:", code, re.M):
                yield page.relative_to(REPO), yaml.safe_load(code)["tools"]
    for path in sorted((REPO / "examples/spaces").glob("*.yaml")):
        yield path.relative_to(REPO), yaml.safe_load(path.read_text())["tools"]


def test_every_category_in_a_documented_profile_exists():
    problems, seen = [], 0
    for where, tools in _tools_of_profiles():
        for key in ("categories", "exclude_categories"):
            for category in (tools or {}).get(key) or []:
                seen += 1
                if category not in default_tool_files:
                    problems.append(f"{where}: {category}")
    assert not problems, "\n".join(problems)
    assert seen > 100


def test_every_example_profile_in_the_documentation_exists():
    problems = []
    for page in PAGES:
        text = page.read_text(encoding="utf-8")
        for name in re.findall(r"examples/spaces/([\w.-]+\.ya?ml)", text):
            if not (REPO / "examples/spaces" / name).is_file():
                problems.append(f"{page.relative_to(REPO)}: {name}")
    assert not problems, "\n".join(problems)
