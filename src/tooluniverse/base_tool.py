from .utils import extract_function_call_json, evaluate_function_call
from .exceptions import (
    ToolError,
    ToolValidationError,
    ToolAuthError,
    ToolRateLimitError,
    ToolUnavailableError,
    ToolConfigError,
    ToolDependencyError,
    ToolServerError,
)
import json
import marshal
from pathlib import Path
from typing import no_type_check, Optional, Dict, List, Any
import hashlib
import inspect
import re
from weakref import WeakKeyDictionary

from .credentials import get_credential
from .fork_connections import reset_sessions_after_fork


def request_url(sent: Any, endpoint: str) -> str:
    """The URI actually sent, falling back to ``endpoint``.

    A tool that puts its query in ``params=`` and then echoes the endpoint
    constant publishes a URL identical for every call, which no caller can
    replay -- so echo what the HTTP layer resolved instead. ``sent`` is a
    Response or a PreparedRequest; both carry ``.url``. Stubbed responses in
    tests carry a non-string there, which must never reach the payload.
    """
    resolved = getattr(sent, "url", None)
    return resolved if isinstance(resolved, str) and resolved else endpoint


# For BaseTool._where_to_get: a sentence of a tool's description that names the
# tool to get an identifier from.
_SENTENCE_END = re.compile(r"(?<=[.;])\s+(?=[A-Z])")
_FINDER_TOOL = re.compile(
    r"\b[A-Za-z0-9]+(?:_[A-Za-z0-9]+)*"
    # suggest/map/convert/translate name an id-resolving tool just as plainly
    # as search/find/lookup do: NCBIDatasets_suggest_taxonomy turns an organism
    # name into the tax_id that NCBIDatasets_get_taxonomy refuses without.
    r"_(?:search|find|lookup|resolve|list|get|suggest|map|convert|translate)_?\w*"
)
_IDENTIFIER_WORD = re.compile(
    r"\b(?:ids?|identifiers?|accessions?|\w+_ids?)\b", re.IGNORECASE
)


def _cut_on_a_word(text: str, limit: int) -> str:
    """``text`` shortened to ``limit`` characters without splitting a word.

    Cutting at a fixed offset halves whatever sits there, and what sits there
    is often the one token the caller needs. ModelDB_get_celltype's message
    stopped eight letters into the name of ModelDB_list_celltypes, leaving a
    name no tool has; Ensembl_get_assembly_info stopped three letters into the
    species saccharomyces_cerevisiae. Nothing is lost by stopping at the space
    before such a token, because a token the sentence is cut out of was
    already unusable.
    """
    if len(text) <= limit:
        return text
    head = text[: limit - 3]
    spaced = head.rsplit(" ", 1)[0] if " " in head else head
    return spaced.rstrip(" ,;:") + "..."


def resolve_configured_operation(tool_config: Any) -> Optional[str]:
    """Return the ``operation`` a tool's own config implies, if any.

    Many multi-operation tool classes are registered once per operation and
    still read ``arguments["operation"]``, so ToolUniverse fills that key in
    from the tool's own config (``fields.operation``, else the schema default)
    before the tool runs -- see
    ``ToolUniverse._apply_operation_default``. Both the injection and the
    validation-side recognition of the injected key resolve the value through
    this single function, so the two cannot drift apart.
    """
    if not isinstance(tool_config, dict):
        return None
    operation = (tool_config.get("fields") or {}).get("operation")
    if not operation:
        schema = tool_config.get("parameter") or {}
        prop = (schema.get("properties") or {}).get("operation")
        if isinstance(prop, dict):
            operation = prop.get("default")
    return operation if isinstance(operation, str) and operation else None


def undeclared_arguments(tool_config: Any, arguments: Any) -> List[str]:
    """Names in ``arguments`` that the tool's schema does not declare.

    Empty when the schema declares nothing to compare with, or says that it
    takes other names too.
    """
    schema = tool_config.get("parameter") if isinstance(tool_config, dict) else None
    if not isinstance(schema, dict) or not isinstance(arguments, dict):
        return []
    if schema.get("additionalProperties") or schema.get("patternProperties"):
        return []
    declared = set(schema.get("properties") or {})
    for key in ("anyOf", "oneOf", "allOf"):
        for branch in schema.get(key) or []:
            if isinstance(branch, dict):
                declared.update(branch.get("properties") or {})
    if not declared:
        return []
    # ToolUniverse fills in `operation` from the config; sending it is harmless.
    implied = resolve_configured_operation(tool_config)
    return [
        name
        for name, value in arguments.items()
        if name not in declared
        and value is not None
        and not (name == "operation" and value == implied)
    ]


def with_undeclared_warning(
    tool_config: Any, arguments: Any, result: Any, tool_name: Any = None
) -> Any:
    """``result`` with a warning naming the inputs the tool does not declare.

    The three entry points disagreed about an undeclared argument that is not a
    near-miss of a real one. Measured on `grep_tools {"pattern": "x",
    "bogus": 1}`: MCP refused it ("Unexpected keyword argument"), the CLI
    answered with a warning, and the Python SDK answered with all 289 rows and
    said nothing -- a filter accepted and never applied. The warning now goes
    on at the engine, so every caller sees it; it is a warning and not a
    refusal because some tools do read inputs their schema leaves out.

    Idempotent: adding the same sentence twice is not a second warning.
    """
    if not isinstance(result, dict):
        return result
    if result.get("status") == "error" or (
        "status" not in result and result.get("error")
    ):
        return result
    unknown = undeclared_arguments(tool_config, arguments)
    if not unknown:
        return result
    name = tool_name or (tool_config or {}).get("name") or "This tool"
    accepted = ", ".join((tool_config["parameter"].get("properties") or {}))
    warning = (
        f"{name} does not declare the input(s) {', '.join(unknown)}, so they "
        "were probably not applied and the answer may be broader than asked. "
        f"It takes: {accepted}."
    )
    earlier = result.get("warnings")
    if earlier is not None and not isinstance(earlier, list):
        earlier = [earlier]
    earlier = earlier or []
    if warning in earlier:
        return result
    # First, so that it survives a cut-off answer.
    return {
        "warnings": [warning, *earlier],
        **{key: value for key, value in result.items() if key != "warnings"},
    }


def null_result_error(tool_name: Any) -> Dict[str, Any]:
    """The response for a tool that returned ``None``.

    Fix-47-4: there is no tool for which ``None`` is a valid answer, but the
    dispatch wrappers used to fall back on a generic ``{"result": <value>}``
    envelope, so a ``None`` became ``{"result": None}`` -- a dict carrying
    neither ``status`` nor ``error``, which the CLI prints as
    ``{"result": null}`` and exits 0 on. Every one of those was a failed call
    presented as a successful empty answer: for the openFDA label family
    (157 tools) ``{"result": null}`` in reply to a boxed-warning question
    reads as "this drug has no boxed warning".

    The openFDA path that produced most of them is fixed at source in
    ``openfda_tool.search_openfda``, but a ``None`` from ANY tool reaches the
    caller through these wrappers, so the invariant is stated once here and
    applied by each of them rather than re-worded per call site.
    """
    return {
        "status": "error",
        "error": (
            f"Tool '{tool_name}' returned no result. This is a failure of the "
            "call, not an answer: it does not mean the query matched nothing, "
            "and no conclusion may be drawn from it. Retry, and if it "
            "persists report the tool name and arguments."
        ),
    }


# class -> (STATIC_CACHE_VERSION, hasher); weak, for classes made at run time
_class_version_hashers: "WeakKeyDictionary[type, Any]" = WeakKeyDictionary()


def _class_version_hasher(tool_class: type, static_version: str):
    """The part of get_cache_version() that all tools of a class share.

    Finding the source of a class takes up to 10 ms, so it is done once.
    """
    known_version, hasher = _class_version_hashers.get(tool_class, (None, None))
    if known_version != static_version:
        hasher = hashlib.sha256(static_version.encode("utf-8"))
        try:
            hasher.update(inspect.getsource(tool_class).encode("utf-8"))
        except (OSError, TypeError):
            pass
        _class_version_hashers[tool_class] = (static_version, hasher)
    return hasher.copy()


# Parameter schemas already found to be valid JSON Schema, by content.
_CHECKED_SCHEMAS: set = set()
_CHECKED_SCHEMAS_LIMIT = 4096


def _validate_arguments(arguments: Dict[str, Any], schema: Any) -> None:
    """``jsonschema.validate``, checking each schema itself only once.

    That function first validates the schema against its metaschema, on every
    call. That was most of the time spent on a small local call, and its answer
    cannot change while the schema does not. Remembered by content, so a schema
    edited in place is checked again.

    A program that puts its own ``jsonschema.validate`` in place, for example to
    bound the work on a hostile argument, still gets every call.
    """
    import jsonschema
    from jsonschema.exceptions import best_match
    from jsonschema.validators import validate, validator_for

    if jsonschema.validate is not validate:
        jsonschema.validate(arguments, schema)
        return

    validator_class = validator_for(schema)
    try:
        # Format 2, because later ones also encode which objects are shared.
        key = hashlib.sha256(marshal.dumps(schema, 2)).digest()
    except ValueError:  # Not plain JSON values: check it every time.
        key = None
    if key is None or key not in _CHECKED_SCHEMAS:
        validator_class.check_schema(schema)
        if key is not None:
            if len(_CHECKED_SCHEMAS) >= _CHECKED_SCHEMAS_LIMIT:
                _CHECKED_SCHEMAS.clear()
            _CHECKED_SCHEMAS.add(key)
    error = best_match(validator_class(schema).iter_errors(arguments))
    if error is not None:
        raise error


class BaseTool:
    STATIC_CACHE_VERSION = "1"

    def __init__(self, tool_config):
        self.tool_config = self._apply_defaults(tool_config)
        self._cached_version_hash: Optional[str] = None
        reset_sessions_after_fork(self)

    def credential(self, name: str, fallback: Optional[str] = None) -> Optional[str]:
        """Resolve a request-scoped credential with an environment fallback.

        Concrete tools should use this helper instead of reading a credential once during
        construction. Outside a request context, ``fallback`` takes precedence when supplied;
        otherwise the environment variable named by ``name`` is read. The fallback is ignored
        whenever a request credential context is active, including an explicitly empty context.
        """

        return get_credential(name, fallback)

    @classmethod
    def get_default_config_file(cls):
        """
        Get the path to the default configuration file for this tool type.

        This method uses a robust path resolution strategy that works across
        different installation scenarios:

        1. Installed packages: Uses importlib.resources for proper package
           resource access
        2. Development mode: Falls back to file-based path resolution
        3. Legacy Python: Handles importlib.resources and importlib_resources

        Override this method in subclasses to specify a custom defaults file.

        Returns
            Path or resource object pointing to the defaults file
        """
        tool_type = cls.__name__

        # Use importlib.resources for robust path resolution across different
        # installation methods
        try:
            import importlib.resources as pkg_resources
        except ImportError:
            # Fallback for Python < 3.9
            import importlib_resources as pkg_resources

        try:
            # Try to use package resources first (works with installed
            # packages). Use the newer files() API
            data_files = pkg_resources.files("tooluniverse.data")
            defaults_file = data_files / f"{tool_type.lower()}_defaults.json"

            # For compatibility, convert to a regular Path if possible
            if hasattr(defaults_file, "resolve"):
                return defaults_file.resolve()
            else:
                # For older Python versions or special cases, return resource
                # path
                return defaults_file

        except (FileNotFoundError, ModuleNotFoundError, AttributeError):
            # Fallback to file-based path resolution for development/local use
            current_dir = Path(__file__).parent
            defaults_file = current_dir / "data" / f"{tool_type.lower()}_defaults.json"
            return defaults_file

    @classmethod
    def load_defaults_from_file(cls):
        """Load defaults from the configuration file"""
        defaults_file = cls.get_default_config_file()

        # Handle both regular Path objects and importlib resource objects
        try:
            # Check if it's a regular Path object
            if hasattr(defaults_file, "exists") and not defaults_file.exists():
                return {}

            # Try to read the file (works for both Path and resource objects)
            if hasattr(defaults_file, "read_text"):
                # Resource object with read_text method
                content = defaults_file.read_text(encoding="utf-8")
                data = json.loads(content)
            else:
                # Regular file path
                with open(defaults_file, "r", encoding="utf-8") as f:
                    data = json.load(f)

            # Look for defaults under the tool type key
            tool_type = cls.__name__
            return data.get(f"{tool_type.lower()}_defaults", {})

        except (FileNotFoundError, json.JSONDecodeError):
            # File doesn't exist or invalid JSON, return empty defaults
            return {}
        except Exception as e:
            print(f"Warning: Could not load defaults for {cls.__name__}: {e}")
            return {}

    def _apply_defaults(self, tool_config):
        """Apply default configuration to the tool config"""
        # Load defaults from file
        defaults = self.load_defaults_from_file()

        if not defaults:
            # No defaults available, return original config
            return tool_config

        # Create merged configuration by starting with defaults
        merged_config = defaults.copy()

        # Override with tool-specific configuration
        merged_config.update(tool_config)

        return merged_config

    @no_type_check
    def run(self, arguments=None, stream_callback=None, use_cache=False, validate=True):
        """Execute the tool.

        The default BaseTool implementation accepts an optional arguments
        mapping to align with most concrete tool implementations which expect
        a dictionary of inputs.

        Args:
            arguments (dict, optional): Tool-specific arguments
            stream_callback (callable, optional): Callback for streaming responses
            use_cache (bool, optional): Whether result caching is enabled
            validate (bool, optional): Whether parameter validation was performed

        Note:
            These additional parameters (stream_callback, use_cache, validate) are
            passed from run_one_function() to provide context about the execution.
            Tools can use these for optimization or special handling.

            For backward compatibility, tools that don't accept these parameters
            will still work - they will only receive the arguments parameter.
        """

    def check_function_call(self, function_call_json):
        if isinstance(function_call_json, str):
            function_call_json = extract_function_call_json(function_call_json)
        if function_call_json is not None:
            return evaluate_function_call(self.tool_config, function_call_json)
        else:
            return False, "Invalid JSON string of function call"

    def get_schema_const_operation(self) -> str:
        """Return the operation value from the tool's parameter schema, or empty string.

        Checks `const` first (single fixed value), then falls back to the first
        value in `enum` (single-value enum is equivalent to const).
        """
        op_schema = (
            self.tool_config.get("parameter", {})
            .get("properties", {})
            .get("operation", {})
        )
        const = op_schema.get("const", "")
        if const:
            return const
        enum = op_schema.get("enum", [])
        return enum[0] if enum else ""

    def get_required_parameters(self):
        """
        Retrieve required parameters from the endpoint definition.
        Returns
        list: List of required parameters for the given endpoint.
        """
        schema = self.tool_config.get("parameter", {})
        required_params = schema.get("required", [])
        return required_params

    def _where_to_get(self, name: str) -> str:
        """What a missing parameter is and, when the config says, which tool finds it.

        A caller who has a name and not the id sent `query` to
        iNaturalist_get_taxon and was told only that 'taxon_id' is required.
        The tool's own description already says "Use iNaturalist_search_taxa
        first to find taxon IDs."
        """
        config = self.tool_config if isinstance(self.tool_config, dict) else {}
        properties = (config.get("parameter") or {}).get("properties") or {}
        about = properties.get(name)
        about = about.get("description") if isinstance(about, dict) else None
        parts = []
        if isinstance(about, str) and about.strip():
            about = " ".join(about.split())
            parts.append(f"{name}: {_cut_on_a_word(about, 200)}")
        for sentence in _SENTENCE_END.split(str(config.get("description") or "")):
            tools = set(_FINDER_TOOL.findall(sentence)) - {config.get("name")}
            if (
                tools
                and _IDENTIFIER_WORD.search(sentence)
                and not any(tool in part for tool in tools for part in parts)
            ):
                parts.append(" ".join(sentence.split()))
        if not parts:
            return ""
        return ". " + " ".join(
            p if p.endswith((".", "...")) else p + "." for p in parts
        )

    @staticmethod
    def _normalize_key(key: str) -> str:
        """Lowercase a parameter name and drop separators for fuzzy comparison."""
        return "".join(ch for ch in key.lower() if ch.isalnum())

    @staticmethod
    def _unknown_keys(arguments: Dict[str, Any], properties: Dict[str, Any]) -> list:
        """Return supplied argument names that are not declared in the schema.

        Returns an empty list when the schema declares no properties, since
        there is then nothing to compare against.
        """
        if not properties:
            return []
        return [k for k in arguments if k not in properties]

    @classmethod
    def _find_misspelled_key(
        cls,
        missing_prop: str,
        arguments: Dict[str, Any],
        properties: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Find which supplied key was probably meant to be ``missing_prop``.

        Only considers keys that are not themselves valid schema properties, so
        a legitimately-supplied sibling parameter is never reported as a typo.
        Matching widens in three stages: exact case-insensitive, then
        separator-insensitive (``geneName`` -> ``gene_name``), then fuzzy.
        """
        candidates = cls._unknown_keys(arguments, properties or {}) or list(arguments)
        if not candidates:
            return None

        target = missing_prop.lower()
        for key in candidates:
            if key.lower() == target:
                return key

        target_norm = cls._normalize_key(missing_prop)
        for key in candidates:
            if cls._normalize_key(key) == target_norm:
                return key

        # Fuzzy fallback for ordinary typos ('acession' -> 'accession').
        # The cutoff is deliberately high so that an unrelated parameter is
        # not mislabelled as a misspelling of the missing one.
        import difflib

        norm_to_key = {cls._normalize_key(k): k for k in candidates}
        match = difflib.get_close_matches(
            target_norm, list(norm_to_key), n=1, cutoff=0.8
        )
        return norm_to_key[match[0]] if match else None

    @classmethod
    def _best_property_match(
        cls, supplied_key: str, unset_props: list
    ) -> Optional[str]:
        """The inverse of ``_find_misspelled_key``: given one supplied key
        that isn't a schema property, find which *unset* property it was
        probably meant to be. Used when there are few unknown keys but many
        optional schema properties (a filter-heavy search endpoint), so the
        fuzzy match runs once per supplied key instead of once per schema
        property."""
        if not unset_props:
            return None
        target = supplied_key.lower()
        for prop in unset_props:
            if prop.lower() == target:
                return prop
        target_norm = cls._normalize_key(supplied_key)
        for prop in unset_props:
            if cls._normalize_key(prop) == target_norm:
                return prop
        import difflib

        norm_to_prop = {cls._normalize_key(p): p for p in unset_props}
        match = difflib.get_close_matches(
            target_norm, list(norm_to_prop), n=1, cutoff=0.8
        )
        return norm_to_prop[match[0]] if match else None

    @staticmethod
    def _format_instance_path(path) -> str:
        """Render a jsonschema instance path as the caller wrote it.

        ``['responses', 4]`` becomes ``responses[4]`` and
        ``['options', 'mode']`` becomes ``options.mode``. An empty path is
        ``root``.
        """
        rendered = ""
        for part in path:
            if isinstance(part, int):
                rendered += f"[{part}]"
            elif rendered:
                rendered += f".{part}"
            else:
                rendered = str(part)
        return rendered or "root"

    # Longer texts are cut, or replaced by where to find them, in a validation reply.
    _REPLY_TEXT_LIMIT = 200

    @classmethod
    def _describe_schema_failure(cls, error: Any) -> tuple:
        """Return ``(message, validation_error, expected)`` for a jsonschema error.

        ``str(error)`` prints the failing schema and the whole rejected value.
        The reply carries the schema in ``details["schema"]`` already, and the
        caller has the value, so an agent paid for the same text twice. What is
        kept is the message, the rule that failed and where it stands in that
        schema, and the rejected value where the message does not quote it.
        """
        limit = cls._REPLY_TEXT_LIMIT

        def indices(path):
            return "".join(f"[{part!r}]" for part in path)

        value = short_value = repr(error.instance)
        if len(value) > limit:
            short_value = f"{value[:limit]}... ({len(value)} characters)"
        message = error.message.replace(value, short_value, 1)

        # The whole message is in the reply's "error" already.
        quote = message if len(message) <= 2 * limit else f"{message[: 2 * limit]}..."
        rule = list(error.absolute_schema_path)
        text = (
            f"{quote}\n\nFailed validating {error.validator!r} "
            f"in schema{indices(rule[:-1])}\n"
            f"On instance{indices(error.absolute_path)}"
        )
        if value not in error.message:
            text += f": {short_value}"

        expected = str(error.validator_value)
        if len(expected) > limit:
            expected = f"see schema{indices(rule)}"
        return message, text, expected

    def validate_parameters(self, arguments: Dict[str, Any]) -> Optional[ToolError]:
        """
        Validate parameters against tool schema.

        This method provides standard parameter validation using jsonschema.
        Subclasses can override this method to implement custom validation
        logic.

        Args:
            arguments: Dictionary of arguments to validate

        Returns
            ToolError if validation fails, None if validation passes
        """
        schema = self.tool_config.get("parameter", {})

        if not schema:
            return None  # No schema to validate against

        try:
            import jsonschema
        except ImportError:
            # jsonschema not available, skip validation
            return None

        try:
            # Filter out internal control parameters before validation
            # Only filter known internal parameters, not all underscore-prefixed params
            # to allow optional streaming parameter _tooluniverse_stream
            internal_params = {"ctx", "_tooluniverse_stream"}
            properties = schema.get("properties", {})
            fixed_operation = (self.tool_config.get("fields") or {}).get("operation")
            filtered_arguments = {
                k: v
                for k, v in arguments.items()
                if k not in internal_params
                and not (
                    k == "operation"
                    and "operation" not in properties
                    and isinstance(fixed_operation, str)
                    and v == fixed_operation
                )
            }

            # Feature-26A-8: ToolUniverse fills `operation` into `arguments`
            # from the tool's own config before validation, for the tool
            # classes that read it from there. The caller never sent it, so
            # the unrecognized-parameter reporting below must not see it:
            # `Pharos_get_target_expression {"target": "EGFR"}` was answered
            # with "Unrecognized parameter(s): 'target', 'operation'", naming a
            # parameter the caller did not pass and could not remove. Drop the
            # key only when its value is exactly what the config would have
            # supplied -- a caller-supplied `operation` that says anything else
            # is a genuine mistake and stays in the report. Dropping it from
            # `checked_arguments` (not just from the message) also keeps the
            # total-mismatch guard honest in both directions: the injected key
            # must not pad the "recognized" side for the 348 configs that do
            # declare `operation`, nor pad the "unknown" side for the 235 that
            # do not. jsonschema itself still sees the full argument set.
            #
            # Feature-34A-1: this must be computed *before* the
            # `jsonschema.validate` call below, not after it. The caller-blame
            # reporting in the `except jsonschema.ValidationError` handler
            # needs `checked_arguments` too, and that handler runs precisely
            # when `validate` raised -- so a binding created after the call
            # would not exist there, and the handler fell back to the raw
            # `filtered_arguments`, re-introducing the exact blame this drop
            # exists to prevent: `ARCHS4_get_gene_expression
            # {"gene_symbol": "ATM"}` was answered with "'gene' is a required
            # property (unrecognized parameter(s): 'gene_symbol',
            # 'operation')". Keep passing the *full* `filtered_arguments` to
            # `jsonschema.validate` itself -- only the blame reporting uses
            # the filtered view, so no accept/reject outcome changes.
            checked_arguments = filtered_arguments
            auto_operation = resolve_configured_operation(self.tool_config)
            if auto_operation and filtered_arguments.get("operation") == auto_operation:
                checked_arguments = {
                    k: v for k, v in filtered_arguments.items() if k != "operation"
                }

            _validate_arguments(filtered_arguments, schema)

            # Feature-14A-01 / Feature-14B-01: jsonschema only rejects an
            # unknown key when it causes a *required* property to end up
            # missing. A tool whose schema has no required properties (a
            # common "all filters optional" search endpoint) silently drops
            # a misnamed parameter and falls back to its unfiltered default
            # result -- which still looks like a relevant "success"
            # response. Confirmed live two ways:
            #  - ChEMBL_search_drugs({"drug_name": "baricitinib"}) returned
            #    status=success with 20 unrelated drugs (its default page)
            #    because the schema's only search parameter is "query", not
            #    "drug_name" -- every supplied key was unrecognized.
            #  - OpenTargets_get_evidence_by_datasource({"efoId": ...,
            #    "ensemblId": ..., "datasourceId": "bogus"}) silently
            #    ignored the singular "datasourceId" (real param is plural
            #    "datasourceIds") and returned unfiltered evidence rows,
            #    even though efoId/ensemblId were valid and recognized.
            # Two checks, in order of confidence:
            #  1. A near-miss of an *unset* schema property (same fuzzy
            #     logic as the required-property "did you mean?" hint below)
            #     is flagged regardless of what else was supplied -- it's a
            #     typo, not intentional extra context.
            #  2. If nothing was recognized at all, the whole parameter set
            #     is almost certainly wrong even without a fuzzy near-miss.
            # A caller mixing one valid key with an unrelated extra key
            # (no near-miss, not a total mismatch) is left alone -- lower
            # risk of being a genuine mistake, and flagging it risks
            # rejecting legitimate pass-through/forward-compatible callers.
            properties = schema.get("properties", {})
            if properties and checked_arguments:
                unknown = self._unknown_keys(checked_arguments, properties)
                if unknown:
                    unset_props = [p for p in properties if p not in checked_arguments]
                    # Match each *unknown supplied key* (typically 1-2) against
                    # the unset schema properties (can be 30+ for a
                    # filter-heavy endpoint), rather than the reverse -- same
                    # result, but O(unknown) fuzzy-match calls instead of
                    # O(unset schema properties).
                    hints = [
                        (key, match)
                        for key in unknown
                        if (match := self._best_property_match(key, unset_props))
                        is not None
                    ]
                    if hints:
                        hint_text = "; ".join(
                            f"'{k}' — did you mean '{p}'?" for k, p in hints
                        )
                        return ToolValidationError(
                            f"Unrecognized parameter(s): {hint_text}",
                            details={
                                "unknown_parameters": unknown,
                                "valid_parameters": sorted(properties),
                            },
                        )
                    if len(unknown) == len(checked_arguments):
                        return ToolValidationError(
                            f"Unrecognized parameter(s): "
                            f"{', '.join(repr(k) for k in unknown)}. "
                            f"This tool accepts: {', '.join(sorted(properties))}.",
                            details={
                                "unknown_parameters": unknown,
                                "valid_parameters": sorted(properties),
                            },
                        )
            return None
        except jsonschema.ValidationError as e:
            # Name the failure by its whole path. The last path element alone
            # is an array index for a bad list element ('4' for responses[4])
            # and drops the parent for a nested key. absolute_path, not path:
            # under anyOf/oneOf, jsonschema reports a sub-error whose `path`
            # is relative to the parameter, so it starts at the index.
            instance_path = list(e.absolute_path)
            message, validation_error, expected = self._describe_schema_failure(e)
            error_msg = (
                f"Parameter validation failed for "
                f"'{self._format_instance_path(instance_path)}': {message}"
            )

            # Add type hint if it's a type error
            if e.validator == "type":
                error_msg += (
                    f". Expected {e.validator_value}, got {type(e.instance).__name__}."
                )

            # Feature-25A-03: when a required property is missing, check if the user
            # provided a case-variant of it (e.g. kinase_id instead of kinase_ID).
            # If so, surface a "Did you mean?" hint to help them fix the typo.
            # Feature-R3-01: case-variants were the ONLY form matched, so the far
            # more common real-world errors -- an ordinary typo ('acession'), or
            # separator/camelCase drift ('geneName' for 'gene_name') -- produced a
            # bare "'accession' is a required property" with no indication that the
            # key the user actually passed was unrecognized. Widen the match to
            # separator-insensitive and fuzzy comparison, and when nothing matches
            # at all, name the unrecognized keys instead of staying silent.
            if e.validator == "required" and isinstance(filtered_arguments, dict):
                # e.message looks like: "'kinase_ID' is a required property"
                # Extract the missing property name from the message.
                import re as _re

                _m = _re.match(r"'([^']+)' is a required property", e.message)
                if _m:
                    missing_prop = _m.group(1)
                    wrong_key = self._find_misspelled_key(
                        missing_prop,
                        checked_arguments,
                        properties=schema.get("properties", {}),
                    )
                    if wrong_key is not None:
                        error_msg += (
                            f" (you passed '{wrong_key}' — "
                            f"did you mean '{missing_prop}'?)"
                        )
                    else:
                        unknown = self._unknown_keys(
                            checked_arguments, schema.get("properties", {})
                        )
                        if unknown:
                            error_msg += (
                                f" (unrecognized parameter(s): "
                                f"{', '.join(repr(k) for k in unknown)})"
                            )
                    error_msg += self._where_to_get(missing_prop)

            # A value the schema's `pattern` refuses is the same problem as a
            # missing one: the caller has the wrong kind of thing, and a regular
            # expression does not say what the right kind is.
            # NCBIDatasets_get_orthologs({"gene_id": "BRCA1"}) answered only
            # "'BRCA1' does not match '^[1-9][0-9]*$'" -- 1,369 characters that
            # never say the parameter is an NCBI Gene id, nor which tool turns a
            # symbol into one, although the parameter's own description says the
            # first and the pattern rejects the value before any tool code can
            # say the second. Reuse the hint built for the missing-property case.
            # Only `pattern`: an `enum` failure already lists the values it
            # accepts, which is the same information in a shorter form.
            if (
                e.validator == "pattern"
                and len(instance_path) == 1
                and isinstance(instance_path[0], str)
            ):
                error_msg += self._where_to_get(str(instance_path[0]))

            # Feature-14B-02: a "oneOf: [{required: [a]}, {required: [b]}, ...]"
            # schema (pick exactly one of several alternative search
            # parameters) produces a bare, unhelpful "is not valid under any
            # of the given schemas" when none of the alternatives are
            # present -- unlike a plain "required" failure, e.path is empty
            # and e.message names no specific property, so the typo-hint
            # logic above never runs. Confirmed live:
            # gwas_get_associations_for_trait({"trait": "narcolepsy"}) (the
            # schema's alternatives are disease_trait/efo_uri/efo_id/
            # efo_trait, not "trait") gave only "{'trait': 'narcolepsy'} is
            # not valid under any of the given schemas" with no hint that
            # "trait" isn't even a real parameter, let alone which
            # alternative it was probably meant to be. Collect the
            # alternative-required property names from the oneOf branches
            # and reuse the same fuzzy "did you mean?" match.
            if e.validator == "oneOf" and isinstance(filtered_arguments, dict):
                alt_props = []
                for branch in e.validator_value or []:
                    alt_props.extend(branch.get("required", []))
                for alt_prop in dict.fromkeys(alt_props):  # de-dup, keep order
                    if alt_prop in filtered_arguments:
                        continue
                    wrong_key = self._find_misspelled_key(
                        alt_prop,
                        checked_arguments,
                        properties=schema.get("properties", {}),
                    )
                    if wrong_key is not None:
                        error_msg += (
                            f" (you passed '{wrong_key}' — did you mean '{alt_prop}'?)"
                        )
                        break
                else:
                    unknown = self._unknown_keys(
                        checked_arguments, schema.get("properties", {})
                    )
                    if unknown:
                        error_msg += (
                            f" (unrecognized parameter(s): "
                            f"{', '.join(repr(k) for k in unknown)}; "
                            f"provide one of: {', '.join(alt_props)})"
                        )

            return ToolValidationError(
                error_msg,
                details={
                    "validation_error": validation_error,
                    "path": instance_path,
                    "schema": schema,
                    # The top level argument the caller passed; the full
                    # path stays in "path" above.
                    "parameter": str(instance_path[0]) if instance_path else "root",
                    "expected": expected,
                },
            )
        except Exception as e:
            return ToolValidationError(f"Validation error: {str(e)}")

    # Require credential context: scientific errors also mention tokens,
    # authors, auth_seq_id, and residue/coordinate values containing 401/403.
    _AUTH_ERROR_PATTERNS = tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\b(?:authentication|authori[sz]ation|unauthori[sz]ed|unauthenticated|forbidden)\b",
            r"\bauth[ _-]+(?:failed|failure|error|required|missing|denied)\b",
            r"\bapi[ _-]?key\b",
            r"\b(?:access|refresh|bearer|auth(?:entication)?)[ _-]+token\b",
            r"\btoken(?:\s+(?:is|has))?\s+(?:expired|revoked)\b",
            r"\b(?:expired|revoked)\s+token\b",
            r"^\s*(?:(?:invalid|missing|incorrect)\s+token|token\s+(?:invalid|missing|incorrect))[.!]?\s*$",
            r"\b(?:http(?:/\d+(?:\.\d+)?)?|status(?:[_ -]?code)?|response)\s*[:=]?\s*(?:401|403)\b",
            r"^\s*(?:401|403)\s*$",
        )
    )

    # Maps keyword groups to (ToolError subclass, message prefix).
    # Checked in order; first match wins.
    _ERROR_CLASSIFICATION = [
        (
            {"rate limit", "429", "quota", "limit exceeded"},
            ToolRateLimitError,
            "Rate limit exceeded",
        ),
        (
            {"unavailable", "timeout", "connection", "network", "not found", "404"},
            ToolUnavailableError,
            "Tool unavailable",
        ),
        (
            {"validation", "invalid", "schema", "parameter"},
            ToolValidationError,
            "Validation error",
        ),
        ({"config", "configuration", "setup"}, ToolConfigError, "Configuration error"),
        (
            {"import", "module", "dependency", "package"},
            ToolDependencyError,
            "Dependency error",
        ),
    ]

    def handle_error(self, exception: Exception) -> ToolError:
        """
        Classify a raw exception into a structured ToolError.

        This method provides standard error classification. Subclasses can
        override this method to implement custom error handling logic.

        Args:
            exception: The raw exception to classify

        Returns
            Structured ToolError instance
        """
        # ValueError always signals a caller-side input problem (not server error)
        if isinstance(exception, ValueError):
            return ToolValidationError(f"Validation error: {exception}")

        # Feature-25A-01: for HTTP errors, include the response body so callers see
        # the upstream API's actual message rather than a generic "Base API error".
        response = getattr(exception, "response", None)
        response_detail = ""
        if response is not None:
            try:
                body = response.json()
                # Surface common error fields used across APIs
                for key in ("message", "error", "detail", "description", "reason"):
                    if key in body:
                        response_detail = f" — API said: {body[key]}"
                        break
                else:
                    # Fall back to raw text (truncated to avoid noise)
                    text = response.text
                    if text:
                        response_detail = f" — API response: {text[:200]}"
            except Exception:
                text = getattr(response, "text", "")
                if text:
                    response_detail = f" — API response: {text[:200]}"

        error_str = str(exception).lower()
        full_msg = f"{exception}{response_detail}"

        if getattr(response, "status_code", None) in (401, 403) or any(
            pattern.search(error_str) for pattern in self._AUTH_ERROR_PATTERNS
        ):
            return ToolAuthError(f"Authentication failed: {full_msg}")

        for keywords, error_class, prefix in self._ERROR_CLASSIFICATION:
            if any(kw in error_str for kw in keywords):
                return error_class(f"{prefix}: {full_msg}")

        return ToolServerError(f"Unexpected error: {full_msg}")

    def get_cache_key(self, arguments: Dict[str, Any]) -> str:
        """
        Generate a cache key for this tool call.

        This method provides standard cache key generation. Subclasses can
        override this method to implement custom caching logic.

        Args:
            arguments: Dictionary of arguments for the tool call

        Returns
            String cache key
        """
        # Include tool name and arguments in cache key
        cache_data = {
            "tool_name": self.tool_config.get("name", self.__class__.__name__),
            "arguments": arguments,
        }
        serialized = json.dumps(cache_data, sort_keys=True)
        return hashlib.md5(serialized.encode()).hexdigest()

    def supports_streaming(self) -> bool:
        """
        Check if this tool supports streaming responses.

        Returns
            True if tool supports streaming, False otherwise
        """
        return self.tool_config.get("supports_streaming", False)

    def supports_caching(self) -> bool:
        """
        Check if this tool's results can be cached.

        Returns
            True if tool results can be cached, False otherwise
        """
        return self.tool_config.get("cacheable", True)

    def get_batch_concurrency_limit(self) -> int:
        """Return maximum concurrent executions allowed during batch runs (0 = unlimited)."""
        limit = self.tool_config.get("batch_max_concurrency")
        if limit is None:
            return 0
        try:
            parsed = int(limit)
        except (TypeError, ValueError):
            return 0
        return max(0, parsed)

    def get_cache_namespace(self) -> str:
        """Return cache namespace identifier for this tool."""
        return self.tool_config.get("name", self.__class__.__name__)

    def get_cache_version(self) -> str:
        """Return a stable cache version fingerprint for this tool."""
        if self._cached_version_hash:
            return self._cached_version_hash

        hasher = _class_version_hasher(type(self), self.STATIC_CACHE_VERSION)
        try:
            schema = json.dumps(self.tool_config.get("parameter", {}), sort_keys=True)
            hasher.update(schema.encode("utf-8"))
        except (TypeError, ValueError):
            pass

        self._cached_version_hash = hasher.hexdigest()[:16]
        return self._cached_version_hash

    def get_cache_ttl(self, result: Any = None) -> Optional[int]:
        """Return TTL (seconds) for cached results; None means no expiration."""
        ttl = self.tool_config.get("cache_ttl")
        return int(ttl) if ttl is not None else None

    def get_tool_info(self) -> Dict[str, Any]:
        """
        Get comprehensive information about this tool.

        Returns
            Dictionary containing tool metadata
        """
        return {
            "name": self.tool_config.get("name", self.__class__.__name__),
            "description": self.tool_config.get("description", ""),
            "supports_streaming": self.supports_streaming(),
            "supports_caching": self.supports_caching(),
            "required_parameters": self.get_required_parameters(),
            "parameter_schema": self.tool_config.get("parameter", {}),
            "tool_type": self.__class__.__name__,
        }
