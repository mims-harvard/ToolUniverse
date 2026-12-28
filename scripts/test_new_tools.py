#!/usr/bin/env python3
"""
Test ToolUniverse tools using their defined test_examples and return_schema.

This script validates:
- Tool execution success (no errors)
- 404 error detection (tracks separately)
- Schema validation against return_schema
- Clear reporting of failures

Usage:
    python scripts/test_new_tools.py [pattern] [--fail-fast] [--verbose]

Examples:
    python scripts/test_new_tools.py          # Test ALL tools
    python scripts/test_new_tools.py fda      # Test only tools matching "fda"
    python scripts/test_new_tools.py hpa -v   # Test "hpa" tools with verbose output
    python scripts/test_new_tools.py cbioportal  # Test cBioPortal tools
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Ensure we can import the package in a src/ layout checkout.
repo_root = Path(__file__).parent.parent
sys.path.insert(0, str(repo_root / "src"))
sys.path.insert(0, str(repo_root))

from tooluniverse import ToolUniverse  # noqa: E402

# The same truthy set the loader uses to decide whether an opt-in tool is
# switched on, imported rather than restated so the two cannot drift.
from tooluniverse.execute_function import _TRUTHY_VALUES  # noqa: E402

try:
    from jsonschema import validate, ValidationError

    JSONSCHEMA_AVAILABLE = True
except ImportError:
    JSONSCHEMA_AVAILABLE = False
    print(
        "⚠️  jsonschema not available. Schema validation will be skipped. "
        "Install with: pip install jsonschema"
    )


def _missing_distributions(names):
    """The declared distributions that are not installed, by pip name."""
    from importlib import metadata

    missing = []
    for name in names:
        try:
            metadata.version(name)
        except metadata.PackageNotFoundError:
            missing.append(name)
    return missing


def _missing_binaries(entries):
    """The declared executables this host cannot run, as the caller would name them.

    A tool that shells out to a system binary has no Python distribution to
    declare: mmseqs and foldseek are not pip-installable, so
    `required_packages` cannot describe them and `requires_local_input` is about
    the caller's data, not the host's software. Without a third declaration the
    sweep ran protein_similarity_local on a host with no mmseqs and counted two
    failures no change to the tool could clear.

    Resolution mirrors what the tools themselves do: an env var pointing at an
    executable file wins, else the name on PATH. Each entry is either the
    executable name or {"name": ..., "env_var": ...}.
    """
    import shutil

    missing = []
    for entry in entries:
        if isinstance(entry, str):
            name, variable = entry, None
        elif isinstance(entry, dict):
            name, variable = entry.get("name"), entry.get("env_var")
        else:
            continue
        if not name:
            continue
        override = os.environ.get(variable) if variable else None
        if override:
            candidate = Path(override).expanduser()
            if candidate.is_file() and os.access(candidate, os.X_OK):
                continue
        if shutil.which(name):
            continue
        missing.append(f"{name} (or ${variable})" if variable else name)
    return missing


def schema_describes_envelope(schema, _depth=0):
    """True when *schema* describes the {"status", "data"} envelope itself.

    A schema that declares its own `data` property is describing the envelope,
    so unwrapping before validation would leave that property absent from the
    object being checked -- and with nothing `required`, it then passes
    whatever the tool returned.

    The check looked only at top-level `properties`, which missed every schema
    declaring `data` inside a oneOf/anyOf/allOf branch -- 138 of them. All six
    unified_guideline tools reported "Schema Mismatch: At root: [...]" while
    both the tool and its schema were correct, because the envelope was
    unwrapped and the bare payload then checked against a schema that only
    ever described envelopes.

    Recursing alone is not enough, and this is the part that took three
    attempts. A branch can declare `data` because the *payload* has a field of
    that name: IDR's API answers {"data": [...], "meta": {...}} and the Art
    Institute's answers {"config", "data", "info", "pagination"}. Treating
    those as envelopes stops the unwrap that should happen, and measuring it
    showed exactly that -- one category fixed, idr and artic broken, the same
    pair a previous attempt at this broke.

    `status` is what separates them. The envelope is the thing that carries a
    status, so a branch describes it only when it declares `status` and `data`
    together. Measured across the 13 affected categories: unified_guideline
    fixed, idr and artic unchanged.
    """
    if not isinstance(schema, dict) or _depth > 4:
        return False
    properties = schema.get("properties") or {}
    if "data" in properties and "status" in properties:
        return True
    for keyword in ("oneOf", "anyOf", "allOf"):
        for branch in schema.get(keyword) or []:
            if schema_describes_envelope(branch, _depth + 1):
                return True
    return False


def load_all_tool_configs(
    data_dir: Path, pattern: str = None
) -> List[Tuple[Path, List[Dict]]]:
    """Load tool configurations matching the pattern."""
    configs = []
    # An exact category first. The substring glob below matches filenames, and
    # "ols" is inside "tools", so `test_new_tools.py ols` matched 647 of the
    # 688 config files and tested most of the repository. The sweep asks for
    # one category at a time, so that guaranteed a TIMEOUT for ols on every
    # weekly run -- measured: still going after 1500 s, at 22 of the
    # repository's tests. The next-worst name, ensembl, matches 13 files and
    # all 13 are genuinely ensembl's.
    exact = data_dir / f"{pattern}_tools.json" if pattern else None
    if exact is not None and exact.is_file():
        files = [exact]
        search_pattern = exact.name
    else:
        search_pattern = f"*{pattern}*" if pattern else "*"
        files = list(data_dir.glob(f"**/{search_pattern}.json"))

    # Fallback: If no files found matching pattern, maybe it's a tool name?
    # Try loading ALL files and letting the tool name filter handle it.
    if not files and pattern:
        print(
            f"⚠️  No files matched '{search_pattern}'. Scanning all files to filter "
            f"by tool name '{pattern}'..."
        )
        files = list(data_dir.glob("**/*.json"))

    # Filter out known non-tool files or problematic ones if necessary
    # files = [f for f in files if "boltz" not in f.name] # Example exclusion if needed

    # Skip broken_apis/ — those configs document non-functional upstream APIs
    # and the tools are not registered at runtime, so testing them produces
    # only false-positive "Tool not found" failures.
    files = [f for f in files if "broken_apis" not in f.parts]

    print(f"🔍 Found {len(files)} config files matching '{search_pattern}'")

    for file_path in files:
        try:
            with open(file_path, "r") as f:
                content = json.load(f)
                if isinstance(content, list):
                    configs.append((file_path, content))
                elif isinstance(content, dict):
                    configs.append((file_path, [content]))
        except Exception as e:
            print(f"⚠️  Error loading {file_path.name}: {e}")

    return configs


def validate_against_schema(
    data: Any, schema: Dict[str, Any]
) -> Tuple[bool, Optional[str]]:
    """Validate data against JSON schema."""
    if not JSONSCHEMA_AVAILABLE or not schema:
        return True, None

    # Skip validation if schema is explicitly null (some tools might still have this if not fixed)
    if schema.get("type") == "null":
        return True, None  # Treat as valid if we can't validate it

    try:
        validate(instance=data, schema=schema)
        return True, None
    except ValidationError as e:
        # Create a concise error message
        path = "->".join(str(p) for p in e.absolute_path) or "root"
        return False, f"At {path}: {e.message}"
    except Exception as e:
        return False, str(e)


def format_result(val: Any, max_len: int = 100) -> str:
    """Format result for display."""
    s = str(val)
    if len(s) > max_len:
        return s[:max_len] + "..."
    return s


def error_message(result: dict) -> Any:
    """The failure message of an envelope, wherever the tool put it.

    Many tools put it inside the envelope -- {"status": "error", "data":
    {"error": ...}}, about 87 return sites. Reading only the top level printed
    "Failed - None" for every one of them (pypi_package_inspector, run
    37273817054), which is the one line the weekly report quotes.
    """
    error = result.get("error")
    if error:
        return error
    inner = result.get("data")
    if isinstance(inner, dict):
        error = inner.get("error") or inner.get("message")
    return error or result.get("message")


def check_for_404_error(result: Any) -> bool:
    """Check if result contains a 404 error."""
    if isinstance(result, dict):
        error = result.get("error", "")
        if "404" in str(error):
            return True
    return False


def run_tests(
    tu: ToolUniverse, configs: List[Tuple[Path, List[Dict]]], args
) -> Dict[str, Any]:
    stats = {
        "files": 0,
        "tools": 0,
        "tests": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "schema_valid": 0,
        "schema_invalid": 0,
        "errors_404": 0,
        "errors_other": 0,
    }

    start_time = time.time()

    for file_path, tools in configs:
        stats["files"] += 1
        if args.verbose:
            print(f"\n📂 {file_path.name}")

        for tool in tools:
            name = tool.get("name")
            if not name:
                continue

            # Name filter logic (if pattern matches tool name directly)
            if (
                args.pattern
                and args.pattern.lower() not in name.lower()
                and args.pattern.lower() not in file_path.name.lower()
            ):
                continue

            stats["tools"] += 1
            examples = tool.get("test_examples", [])
            schema = tool.get("return_schema")

            # Skip a tool the operator has to switch on. A config carrying
            # `opt_in_env` is not loaded at all unless that variable is set
            # (execute_function records it in _excluded_opt_in_tools and
            # answers every call with "set <VAR>=1"), so running its examples
            # measures the opt-in, not the tool. Both python_executor tools
            # were reported as 7 test failures on every weekly sweep for a
            # refusal that is the shipped default since #995.
            opt_in_env = tool.get("opt_in_env")
            if (
                opt_in_env
                and os.getenv(opt_in_env, "").strip().lower() not in _TRUTHY_VALUES
            ):
                if args.verbose:
                    print(f"  ⏭️  {name}: Skipped (needs {opt_in_env} set)")
                stats["skipped"] += 1
                stats["skipped_opt_in"] = stats.get("skipped_opt_in", 0) + 1
                continue

            # Skip tools that require user-supplied local files (no fixture
            # we can ship covers the realistic use case). Tools that declare
            # `requires_local_input: true` are still loadable and runnable;
            # the harness just can't exercise them without real input data.
            if tool.get("requires_local_input"):
                if args.verbose:
                    print(
                        f"  ⏭️  {name}: Skipped (requires user-supplied local input file)"
                    )
                stats["skipped"] += 1
                stats["skipped_local_input"] = (
                    stats.get("skipped_local_input", 0) + 1
                )
                continue

            # Skip a tool whose own design allows a wait longer than the
            # sweep's per-category budget. ProteinsPlus submits a job and
            # polls: poll_interval 15 s and max_wait_time 1800 s, so one call
            # may legitimately block for half an hour and its six tools can
            # never fit in 600 s. Reporting that as TIMEOUT reads as a broken
            # tool, which it is not -- it is a tool the sweep cannot time-box.
            if tool.get("long_running"):
                if args.verbose:
                    print(
                        f"  ⏭️  {name}: Skipped (long-running: upstream job "
                        "polling exceeds the sweep budget)"
                    )
                stats["skipped"] += 1
                stats["skipped_long_running"] = (
                    stats.get("skipped_long_running", 0) + 1
                )
                continue

            # Check if tool requires API keys that are not available
            # Skip a tool whose declared packages are not installed.
            # required_packages has been declared by 119 tools and read by
            # nothing but `tu info`, so a tool needing pybiolib or py3Dmol was
            # run anyway and counted as a failure no fix to the tool could
            # clear. Checked by distribution name, which is what the field
            # holds -- biopython imports as Bio and pybiolib as biolib, so an
            # import-name check would need a mapping that drifts.
            missing_packages = _missing_distributions(
                tool.get("required_packages") or []
            )
            if missing_packages:
                if args.verbose:
                    print(
                        f"  ⏭️  {name}: Skipped (needs "
                        f"{', '.join(missing_packages)} installed)"
                    )
                stats["skipped"] += 1
                stats["skipped_missing_package"] = (
                    stats.get("skipped_missing_package", 0) + 1
                )
                continue

            # Skip a tool whose declared system binary is not on this host.
            # See _missing_binaries: pip cannot install mmseqs or foldseek, so
            # neither required_packages nor requires_local_input describes them.
            missing_binaries = _missing_binaries(tool.get("required_binaries") or [])
            if missing_binaries:
                if args.verbose:
                    print(
                        f"  ⏭️  {name}: Skipped (needs "
                        f"{', '.join(missing_binaries)} on this host)"
                    )
                stats["skipped"] += 1
                stats["skipped_missing_binary"] = (
                    stats.get("skipped_missing_binary", 0) + 1
                )
                continue

            required_keys = tool.get("required_api_keys", [])
            if required_keys:
                missing_keys = [key for key in required_keys if not os.getenv(key)]
                if missing_keys:
                    if args.verbose:
                        print(
                            f"  ⏭️  {name}: Skipped (missing API keys: {', '.join(missing_keys)})"
                        )
                    stats["skipped"] += 1
                    continue

            # Skip LLM-backed AgenticTool/SmolAgent tools if no LLM provider env
            # is set. Otherwise they show as "Schema Mismatch: None is not of
            # type object" once the provider call fails silently inside the agent.
            if tool.get("type") in (
                "AgenticTool",
                "SmolAgent",
                "SmolAgentTool",
                "ToolFinderLLM",
                "ToolFinderEmbedding",
                "ComposeTool",
                "EmbeddingDatabase",
            ):
                # Gemini fallback fails AgenticTool callers with
                # 'JSON mode not supported here' — agentic framework requires
                # structured-output support. Only count JSON-mode providers.
                providers = (
                    "OPENAI_API_KEY",
                    "AZURE_OPENAI_API_KEY",
                    "OPENROUTER_API_KEY",
                    "ANTHROPIC_API_KEY",
                    "BEDROCK_ACCESS_KEY_ID",
                )
                # Even if a key env is present, the actual key may be
                # invalid/expired (e.g. AZURE_OPENAI_API_KEY 401s). The
                # AgenticTool init prints those errors but the call still
                # returns None, failing schema validation. Require an opt-in
                # env LLM_PROVIDER_WORKING=1 to actually run these tests.
                if not os.getenv("LLM_PROVIDER_WORKING") or not any(
                    os.getenv(pk) for pk in providers
                ):
                    if args.verbose:
                        print(
                            f"  ⏭️  {name}: Skipped (set LLM_PROVIDER_WORKING=1 to run AgenticTool tests)"
                        )
                    stats["skipped"] += 1
                    stats["skipped_llm_provider"] = (
                        stats.get("skipped_llm_provider", 0) + 1
                    )
                    continue

            if not examples:
                if args.verbose:
                    print(f"  ⏭️  {name}: No test examples")
                stats["skipped"] += 1
                stats["skipped_no_examples"] = (
                    stats.get("skipped_no_examples", 0) + 1
                )
                continue

            if args.verbose:
                print(f"  Testing {name} ({len(examples)} examples)...")

            for idx, inputs in enumerate(examples):
                stats["tests"] += 1

                # Check for placeholders
                if any("example_string" in str(v) for v in inputs.values()):
                    print(f"  ⚠️  {name} Example {idx + 1}: Contains placeholder input")

                try:
                    # Execute
                    # Note: ToolUniverse.run_one_function expects specific dict format
                    result = tu.run_one_function({"name": name, "arguments": inputs})

                    # Check for 404 errors first
                    if check_for_404_error(result):
                        stats["failed"] += 1
                        stats["errors_404"] += 1
                        error = result.get("error", "Unknown 404 error")
                        print(f"    ❌ {name} Ex {idx + 1}: 404 ERROR - {error}")
                        if args.fail_fast:
                            print("Stopping due to --fail-fast")
                            return stats
                        continue

                    # ToolUniverse generic wrapper often returns dict with success/data/error
                    # or status/data/error (new style)
                    # But some specific tools might return raw data.
                    # Let's standardize interpretation.

                    success = False
                    data = None
                    error = None

                    if isinstance(result, dict):
                        # Check for status field (new API style)
                        if "status" in result:
                            success = result["status"] == "success"
                            # Only unwrap when a `data` key is actually there.
                            # Plenty of tools use `status` as a field of their
                            # own payload and never emit `data`: FAERS returns
                            # {"status", "reports", "total_available", ...} and
                            # its return_schema lists `status` among its own
                            # properties. Unwrapping those gave None, and every
                            # healthy call was reported as
                            # "Schema Mismatch: None is not of type 'object'".
                            #
                            # And do not unwrap when the schema itself declares
                            # `data`: it is describing the envelope, so checking
                            # the inner payload leaves the declared property
                            # absent and -- nothing being `required` -- passes
                            # whatever the tool returned. Matches cli.py.
                            declares_data = schema_describes_envelope(schema)
                            data = (
                                result["data"]
                                if "data" in result and not declares_data
                                else result
                            )
                            error = error_message(result)
                        # Check for success field (old style)
                        elif "success" in result:
                            success = result["success"]
                            if success:
                                data = result.get("data")
                            else:
                                error = result.get("error")
                        else:
                            # No status/success field, assume raw data
                            success = True
                            data = result
                    else:
                        # Assume raw return means success
                        success = True
                        data = result

                    if success:
                        stats["passed"] += 1
                        # return_schema describes the unwrapped data payload,
                        # never the {status,data,...} envelope — matches
                        # cli.py's `tu test` exactly (see devtu-fix-tool/
                        # SKILL.md: "Schema validates the data field content,
                        # NOT the full response"). A prior envelope-detection
                        # heuristic here tried to auto-pick the validation
                        # target, but any tool whose own payload legitimately
                        # has a field named "status" or "data" (e.g. ENCODE's
                        # own "status": "released", or IDR's own nested
                        # "data" key) fooled it into validating the wrong
                        # target. The real fix is upstream: correct schemas
                        # to describe `data` directly, not paper over
                        # incorrect ones here.
                        is_valid, schema_err = validate_against_schema(data, schema)
                        if is_valid:
                            stats["schema_valid"] += 1
                            if args.verbose:
                                print(f"    ✅ Ex {idx + 1}: Passed")
                        else:
                            stats["schema_invalid"] += 1
                            print(
                                f"    ⚠️  {name} Ex {idx + 1}: Schema Mismatch: {schema_err}"
                            )
                            if args.verbose:
                                print(f"       Data: {format_result(data)}")

                    else:
                        stats["failed"] += 1
                        stats["errors_other"] += 1
                        print(f"    ❌ {name} Ex {idx + 1}: Failed - {error}")
                        if args.fail_fast:
                            print("Stopping due to --fail-fast")
                            return stats

                except Exception as e:
                    stats["failed"] += 1
                    stats["errors_other"] += 1
                    print(f"    🔥 {name} Ex {idx + 1}: Exception - {e}")
                    if args.fail_fast:
                        return stats

    duration = time.time() - start_time
    stats["duration"] = duration
    return stats


def main():
    parser = argparse.ArgumentParser(description="Test ToolUniverse tools.")
    parser.add_argument(
        "pattern",
        nargs="?",
        help="Filter tools by filename or tool name pattern (e.g. 'fda')",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show passed tests detailed output",
    )
    parser.add_argument(
        "--fail-fast", action="store_true", help="Stop after first failure"
    )
    parser.add_argument(
        "--dir",
        default="src/tooluniverse/data",
        help="Directory containing tool JSONs",
    )

    args = parser.parse_args()

    # Setup paths
    repo_root = Path(__file__).parent.parent
    data_dir = repo_root / args.dir

    if not data_dir.exists():
        print(f"Error: Data directory not found at {data_dir}")
        sys.exit(1)

    # Load ToolUniverse
    print("Initializing ToolUniverse...")
    try:
        tu = ToolUniverse()
        tu.load_tools()
        print(f"Loaded {len(tu.tools)} tools into registry.")
    except Exception as e:
        print(f"Failed to load ToolUniverse: {e}")
        sys.exit(1)

    # Load Configs
    configs = load_all_tool_configs(data_dir, args.pattern)
    if not configs:
        print("No matching configuration files found.")
        sys.exit(0)

    # Run Tests
    print(f"Running tests on {len(configs)} files...")
    stats = run_tests(tu, configs, args)

    # Summary
    print("\n" + "=" * 50)
    print("TEST SUMMARY")
    print("=" * 50)
    print(f"Files Scanned:    {stats['files']}")
    print(f"Tools Tested:     {stats['tools']}")
    print(f"Tests Run:        {stats['tests']}")
    if stats["tests"]:
        pct = stats["passed"] / stats["tests"] * 100
        print(f"Passed:           {stats['passed']} ({pct:.1f}%)")
    else:
        print("Passed: 0")
    print(f"Failed:           {stats['failed']}")
    if stats["errors_404"] > 0:
        print(f"  └─ 404 Errors:  {stats['errors_404']}")
    if stats["errors_other"] > 0:
        print(f"  └─ Other Errors: {stats['errors_other']}")
    print(f"Skipped:          {stats['skipped']}")
    # Six different reasons share the skipped count, and the sweep labelled
    # every unnamed one of them "need a credential" -- including a tool that
    # ships no examples at all.
    if stats.get("skipped_local_input"):
        print(f"Skipped local input: {stats['skipped_local_input']}")
    if stats.get("skipped_long_running"):
        print(f"Skipped long running: {stats['skipped_long_running']}")
    if stats.get("skipped_missing_package"):
        print(f"Skipped missing package: {stats['skipped_missing_package']}")
    if stats.get("skipped_missing_binary"):
        print(f"Skipped missing binary: {stats['skipped_missing_binary']}")
    if stats.get("skipped_no_examples"):
        print(f"Skipped no examples: {stats['skipped_no_examples']}")
    if stats.get("skipped_llm_provider"):
        print(f"Skipped llm provider: {stats['skipped_llm_provider']}")
    if stats.get("skipped_opt_in"):
        print(f"Skipped opt in: {stats['skipped_opt_in']}")
    print("-" * 30)
    print(f"Schema Valid:     {stats['schema_valid']}")
    print(f"Schema Invalid:   {stats['schema_invalid']}")
    print(f"Duration:         {stats['duration']:.2f}s")
    print("=" * 50)

    if stats["failed"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
