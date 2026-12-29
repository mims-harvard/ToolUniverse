import yaml
import json
import re
import hashlib
import os
import stat
import time
import sys
from typing import Dict, Any, Union, List, Optional

from .logging_config import get_logger

logger = get_logger(__name__)

# Heavy optional dependencies — imported lazily inside the functions that need
# them so that `import tooluniverse` does not pay their cost at startup.


def download_from_hf(tool_config):
    # Extract dataset configuration
    hf_parameters = tool_config.get("hf_dataset_path")
    relative_local_path = hf_parameters.get("save_to_local_dir")

    # Compute absolute path to save locally
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

    # If not provided or empty, default to user cache directory under datasets
    if not relative_local_path or (
        isinstance(relative_local_path, str) and not relative_local_path.strip()
    ):
        absolute_local_dir = os.path.join(get_user_cache_dir(), "datasets")
    else:
        # Expand '~' and environment variables
        expanded_path = os.path.expanduser(os.path.expandvars(relative_local_path))
        if os.path.isabs(expanded_path):
            absolute_local_dir = expanded_path
        else:
            absolute_local_dir = os.path.join(project_root, expanded_path)

    # Ensure the directory exists
    os.makedirs(absolute_local_dir, exist_ok=True)

    # Download the CSV from Hugging Face Hub
    try:
        # Prepare download arguments
        download_args = {
            "repo_id": hf_parameters.get("repo_id"),
            "filename": hf_parameters.get("path_in_repo"),
            "repo_type": "dataset",
            "local_dir": absolute_local_dir,
        }

        # Only add token if it's not None and not empty
        token = hf_parameters.get("token")
        if token is not None and token.strip():
            download_args["token"] = token
        else:
            download_args["token"] = False

        from huggingface_hub import hf_hub_download

        downloaded_path = hf_hub_download(**download_args)

        # The downloaded file path is returned by hf_hub_download
        result = {"success": True, "local_path": downloaded_path}
    except Exception as e:
        result = {"success": False, "error": str(e)}

    return result


def get_md5(input_str):
    """Return the hexadecimal MD5 digest of the given string."""
    return hashlib.md5(input_str.encode("utf-8")).hexdigest()


def owned_by_another_user(path: str) -> bool:
    """Whether ``path``, or what it links to, is neither this user's nor root's.

    For root in a container, files of a user without an account there do not count
    as another user's: they come from a folder that was mounted into the container.
    Always False on systems without file owners (Windows).
    """
    if not hasattr(os, "geteuid"):
        return False
    owners = {look(path).st_uid for look in (os.lstat, os.stat)}
    others = owners - {os.geteuid(), 0}
    return bool(others) and not (
        os.geteuid() == 0
        and any(map(os.path.exists, _CONTAINER_SIGNS))
        and not any(map(_has_account, others))
    )


# Only root can make these, so another user cannot pretend that this is a container
_CONTAINER_SIGNS = (
    "/.dockerenv",
    "/run/.containerenv",  # Podman
    "/var/run/secrets/kubernetes.io",
)


def _has_account(uid: int) -> bool:
    import pwd

    try:
        pwd.getpwuid(uid)
    except KeyError:
        return False
    return True


def open_to_everybody(folder: str) -> Optional[str]:
    """``folder``, or one above it, in which everybody can replace files; else None.

    Whoever can do that can put another file in place while a checked one is opened,
    so looking at the owner of the file is not enough there. The sticky bit, as on
    /tmp, prevents it. Always None on systems without file owners (Windows).
    """
    if not hasattr(os, "geteuid"):
        return None
    for start in dict.fromkeys((os.path.abspath(folder), os.path.realpath(folder))):
        while True:
            mode = os.stat(start).st_mode
            if mode & stat.S_IWOTH and not mode & stat.S_ISVTX:
                return start
            above = os.path.dirname(start)
            if above == start:
                break
            start = above
    return None


def taken_by_another_user(folder: str) -> Optional[str]:
    """``folder``, or one above it, of another user in a folder like /tmp; else None.

    There anybody can take a name before its user does. A folder of somebody else in
    another place, such as a group's project folder, is no accident.
    """
    for start in dict.fromkeys((os.path.abspath(folder), os.path.realpath(folder))):
        above = os.path.dirname(start)
        while above != start:
            if os.stat(above).st_mode & stat.S_IWOTH and owned_by_another_user(start):
                return start
            start, above = above, os.path.dirname(above)
    return None


def get_user_cache_dir() -> str:
    """
    Return a cross-platform user cache directory for ToolUniverse.

    macOS: ~/Library/Caches/ToolUniverse
    Linux: $XDG_CACHE_HOME or ~/.cache/tooluniverse
    Windows: %LOCALAPPDATA%\\ToolUniverse\\Cache
    """
    # Allow explicit override via environment variable
    override_dir = os.getenv("TOOLUNIVERSE_TMPDIR")
    if override_dir and override_dir.strip():
        return os.path.expanduser(os.path.expandvars(override_dir))

    platform = sys.platform
    home_dir = os.path.expanduser("~")

    if platform == "darwin":
        return os.path.join(home_dir, "Library", "Caches", "ToolUniverse")

    if platform.startswith("win"):
        local_app_data = os.getenv("LOCALAPPDATA") or os.path.join(
            home_dir, "AppData", "Local"
        )
        return os.path.join(local_app_data, "ToolUniverse", "Cache")

    # Default: Linux/Unix
    xdg_cache = os.getenv("XDG_CACHE_HOME")
    if xdg_cache and xdg_cache.strip():
        return os.path.join(xdg_cache, "tooluniverse")
    return os.path.join(home_dir, ".cache", "tooluniverse")


def yaml_to_dict(yaml_file_path):
    """
    Convert a YAML file to a dictionary.

    Args:
        yaml_file_path (str): Path to the YAML file.

    Returns
        dict or None: Dictionary representation of the YAML file content,
                      or None if the file is not found or has YAML errors.
    """
    try:
        with open(yaml_file_path, "r", encoding="utf-8") as file:
            return yaml.safe_load(file)
    except FileNotFoundError:
        print(f"File not found: {yaml_file_path}")
        return None
    except yaml.YAMLError as exc:
        print(f"Error in YAML file: {exc}")
        return None


def read_json_list(file_path):
    """
    Reads a list of JSON objects from a file.

    Parameters
    file_path (str): The path to the JSON file.

    Returns
    list: A list of dictionaries containing the JSON objects.
    """
    with open(file_path, "r", encoding="utf-8") as file:
        data = json.load(file)
    return data


def function_call_problem(function_call):
    """Why ``function_call`` cannot be a call at all, or None. A missing name is not judged."""
    if not isinstance(function_call, dict):
        kind = type(function_call).__name__
        return f"A function call must be a dictionary, got {kind}."
    name = function_call.get("name")
    if name is not None and not isinstance(name, str):
        return f"Function name must be a string, got {type(name).__name__}."
    return None


def evaluate_function_call(tool_definition, function_call):
    # Map for type conversion
    from pydantic._internal._model_construction import ModelMetaclass

    type_map = {
        "string": str,
        "integer": int,
        "number": float,
        "boolean": bool,
        "array": list,
        "object": dict,
        "pydantic": ModelMetaclass,
    }

    if not isinstance(function_call, dict):
        return False, function_call_problem(function_call)

    # Normalise arguments: missing key, None, or non-dict types all become {}
    raw_args = function_call.get("arguments")
    if not isinstance(raw_args, dict):
        function_call = dict(function_call)  # shallow copy so we don't mutate caller
        function_call["arguments"] = {}

    # Check if the function name matches
    if tool_definition["name"] != function_call.get("name"):
        return False, "Function name does not match."

    # Handle the case where properties is None (no arguments expected)
    if tool_definition["parameter"]["properties"] is None:
        # If properties is None, the function should not have any arguments
        if function_call.get("arguments") and len(function_call["arguments"]) > 0:
            return False, "This function does not accept any arguments."
        return True, "Function call is valid."

    # Check if all required parameters are present
    schema_required = tool_definition["parameter"].get("required")
    required_params = list(schema_required) if isinstance(schema_required, list) else []
    required_params += [
        key
        for key, value in tool_definition["parameter"]["properties"].items()
        if value.get("required", False) and key not in required_params
    ]
    missing_params = [
        param for param in required_params if param not in function_call["arguments"]
    ]
    if missing_params:
        return False, f"Missing required parameters: {missing_params}"

    # Check if all provided parameters are valid and their data types are correct
    valid_params = tool_definition["parameter"]["properties"]
    invalid_params = []
    type_mismatches = []

    for param, value in function_call["arguments"].items():
        # Skip validation for special parameters that are handled internally
        if param == "_tooluniverse_stream":
            continue
        if param not in valid_params:
            invalid_params.append(param)
        else:
            param_schema = valid_params[param]

            # Handle both simple and complex parameter schemas
            expected_type = None

            # Case 1: Simple schema with direct "type" field
            if "type" in param_schema:
                expected_type = param_schema["type"]
                # Handle list-style type (e.g., ["string", "null"]) - treat as nullable
                if isinstance(expected_type, list):
                    # Allow None for nullable types
                    if value is None and "null" in expected_type:
                        continue
                    # Extract primary non-null type
                    non_null_types = [t for t in expected_type if t != "null"]
                    expected_type = non_null_types[0] if non_null_types else None

            # Case 2: Complex schema with "anyOf" (common in MCP tools)
            elif "anyOf" in param_schema:
                # Extract the primary type from anyOf, ignoring null types
                for type_option in param_schema["anyOf"]:
                    if type_option.get("type") and type_option["type"] != "null":
                        expected_type = type_option["type"]
                        break

            # Case 3: Complex schema with "oneOf" (e.g., string or array)
            elif "oneOf" in param_schema:
                # For oneOf, we need to check if the value matches any of the types
                # Extract all non-null types from oneOf
                one_of_types = []
                for type_option in param_schema["oneOf"]:
                    if type_option.get("type") and type_option["type"] != "null":
                        one_of_types.append(type_option["type"])

                # Check if value matches any of the oneOf types
                value_matches = False
                for one_of_type in one_of_types:
                    if one_of_type == "array" and isinstance(value, list):
                        # For array type, also check items if specified
                        items_schema = None
                        for type_option in param_schema["oneOf"]:
                            if type_option.get("type") == "array":
                                items_schema = type_option.get("items", {})
                                break
                        # If items schema exists, validate items (simplified check)
                        if items_schema:
                            items_type = items_schema.get("type", "string")
                            if all(
                                isinstance(item, type_map.get(items_type, str))
                                for item in value
                            ):
                                value_matches = True
                                break
                        else:
                            value_matches = True
                            break
                    elif one_of_type in type_map and isinstance(
                        value, type_map[one_of_type]
                    ):
                        value_matches = True
                        break

                if value_matches:
                    # Value matches one of the oneOf types, validation passes - skip to next parameter
                    continue
                else:
                    # Value doesn't match any oneOf type
                    type_mismatches.append(
                        (param, f"oneOf{one_of_types}", type(value).__name__)
                    )
                    # Continue to next parameter (don't fall through to expected_type check)
                    continue

            # If we still don't have a type, skip validation for this parameter
            if not expected_type:
                continue

            if expected_type not in type_map:
                return False, f"Unsupported parameter type: {expected_type}"

            # Special handling for 'number' type which should accept both int and float
            if expected_type == "number":
                if not isinstance(value, (int, float)):
                    type_mismatches.append((param, expected_type, type(value).__name__))
            else:
                if not isinstance(value, type_map[expected_type]):
                    type_mismatches.append((param, expected_type, type(value).__name__))

    if invalid_params:
        return False, f"Invalid parameters provided: {invalid_params}"

    if type_mismatches:
        return False, f"Type mismatches: {type_mismatches}"

    return True, "Function call is valid."


def evaluate_function_call_from_toolbox(toolbox, function_call):
    if not isinstance(function_call, dict):
        return False, function_call_problem(function_call)
    tool_name = function_call.get("name")
    if not isinstance(tool_name, str):
        return False, "Missing or invalid function name."
    this_tool_dec = toolbox.tool_specification(tool_name, return_prompt=True)
    if this_tool_dec is None:
        return False, "Tool not found."
    results, results_message = evaluate_function_call(this_tool_dec, function_call)
    return results, results_message


def compare_function_calls(
    pred_function_call, gt_function_call, compare_arguments=True, compare_value=True
):
    # Extracting the name and arguments from the predicted function call
    pred_name = pred_function_call["name"]
    pred_arguments = pred_function_call["arguments"]

    # Extracting the name and arguments from the ground truth function call
    gt_name = gt_function_call["name"]
    gt_arguments = gt_function_call["arguments"]

    # Compare function names
    if pred_name != gt_name:
        return False, "Function names do not match."

    if compare_arguments:
        # Compare arguments
        if set(pred_arguments.keys()) != set(gt_arguments.keys()):
            missing_in_pred = set(gt_arguments.keys()) - set(pred_arguments.keys())
            missing_in_gt = set(pred_arguments.keys()) - set(gt_arguments.keys())
            return (
                False,
                f"Argument keys do not match. Missing in predicted: {missing_in_pred}, Missing in ground truth: {missing_in_gt}",
            )
    if compare_value:
        # Compare argument values
        mismatched_values = []
        for key in pred_arguments:
            if pred_arguments[key] != gt_arguments[key]:
                mismatched_values.append((key, pred_arguments[key], gt_arguments[key]))

        if mismatched_values:
            return False, f"Argument values do not match: {mismatched_values}"

    return True, "Function calls match."


def extract_function_call_json(lst, return_message=False, verbose=True, format="llama"):
    # Handle different input types
    if isinstance(lst, dict):
        if return_message:
            return lst, ""
        return lst
    elif isinstance(lst, list):
        # Pieces of text are joined below; anything else is a list of calls, and a
        # call in it that is malformed gets its own error when it is run.
        if not lst or not all(isinstance(item, str) for item in lst):
            if return_message:
                return lst, ""
            return lst
        # Otherwise, treat as string list to join
        result_str = "".join(lst)
    else:
        # Single string or other type
        result_str = str(lst)

    if verbose:
        print("\033[1;34mPossible LLM outputs for function call:\033[0m", result_str)
    try:
        function_call_json = json.loads(result_str.strip())
        if return_message:
            return function_call_json, ""
        return function_call_json
    except json.JSONDecodeError:
        try:
            if format == "llama":
                index_start = result_str.find("[TOOL_CALLS]")
                index_end = result_str.find("</s>")
                if index_end == -1:
                    index_end = result_str.find("<|eom_id|>")
                if index_end == -1:
                    function_call_str = result_str[index_start + len("[TOOL_CALLS]") :]
                else:
                    function_call_str = result_str[
                        index_start + len("[TOOL_CALLS]") : index_end
                    ]
                function_call_json = json.loads(function_call_str.strip())
            elif format == "qwen":
                index_start = result_str.find("<tool_call>")
                function_call_str = result_str[index_start:]

                pattern = re.compile(r"<tool_call>(.*?)</tool_call>", re.DOTALL)
                matches = pattern.findall(function_call_str)
                function_call_json = []

                for match in matches:
                    # Clean up the JSON string
                    json_str = match.strip()
                    data = json.loads(json_str)
                    function_call_json.append(data)

            if return_message:
                message = result_str[:index_start]
                return function_call_json, message
            return function_call_json

        except json.JSONDecodeError as e:
            print("Not a function call:", e)
            if return_message:
                return None, result_str
            return None


def format_error_response(
    error: Exception, tool_name: str = None, context: Dict[str, Any] = None
) -> Dict[str, Any]:
    """
    Format error responses in a consistent structure.

    This function ensures all error responses follow the same format for better
    error handling and debugging.

    Args:
        error (Exception): The error that occurred
        tool_name (str, optional): Name of the tool that failed
        context (Dict[str, Any], optional): Additional context about the error

    Returns
        Dict[str, Any]: Standardized error response
    """
    from .exceptions import ToolError

    # If it's already a ToolError, use its structured format
    if isinstance(error, ToolError):
        return {
            "status": "error",
            "error": str(error),
            "error_type": error.error_type,
            "retriable": error.retriable,
            "next_steps": error.next_steps,
            "details": error.details,
            "tool_name": tool_name,
            "timestamp": time.time(),
        }

    # For regular exceptions, create a basic structure
    return {
        "status": "error",
        "error": str(error),
        "error_type": type(error).__name__,
        "retriable": False,
        "next_steps": [],
        "details": context or {},
        "tool_name": tool_name,
        "timestamp": time.time(),
    }


def error_payload(message: str, /, **context: Any) -> Dict[str, Any]:
    """The documented failure shape: ``status`` and ``error`` at the top level.

    ``docs/guide/coding_api.rst`` states that "a failure carries ``status`` and
    ``error``", and its worked example reads ``result["error"]`` directly. Nine
    tool modules built their failures as ``{"status": "error", "data":
    {"error": ...}}`` instead -- 114 sites, measured on 2026-11-28 -- putting
    the message exactly where the contract says it is not, so
    ``result["error"]`` raised ``KeyError`` for every one of them and a caller
    checking ``result.get("error")`` saw a failure with no reason.

    BiGG's whole catalogue was in that state: ``bigg.ucsd.edu``'s TLS
    certificate has expired, every one of its tools fails, and the reason sat
    inside ``data`` where nothing documented looks.

    The nested copy stays. It is the shape some thirty tests already pin, and
    it is what ``cli.py`` learned to read as a workaround, so removing it would
    be a second break made to fix the first. What changes is that the
    documented key is there as well.

    Args:
        message: The reason, as the caller should read it.
        **context: Extra fields the tool already reported beside the error
            (``detail``, ``query``, ``url``, ``operation`` ...); they stay
            inside ``data`` where they were.

    Returns:
        Dict[str, Any]: ``{"status": "error", "error": message, "data": {...}}``
    """
    return {
        "status": "error",
        "error": message,
        "data": {"error": message, **context},
    }


def with_failure_status(answer: Any) -> Any:
    """A failure a tool returned without ``status``, brought to the contract.

    About 120 return statements build a failure by hand as ``{"error": ...}``
    or ``{"success": False, "error": ...}``, and a few search tools, whose
    answers are lists, as ``[{"error": ...}]``. A caller that checks
    ``answer.get("status") == "error"``, as ``docs/guide/coding_api.rst`` says,
    takes these for results; the list even reads as one hit.

    Every tool call passes through here, so a new tool cannot leave it out.

    Args:
        answer: What the tool's ``run`` returned.

    Returns:
        Any: The answer itself unless it is such a failure. A dict keeps all
        its fields; a list is kept under ``data``.
    """
    if isinstance(answer, dict):
        failed = (
            answer.get("status") is None
            and isinstance(answer.get("error"), (str, dict, list))
            and bool(answer["error"])
            and answer.get("success") is not True
        )
        return {**answer, "status": "error"} if failed else answer
    if isinstance(answer, list) and len(answer) == 1 and isinstance(answer[0], dict):
        # openFDA count rows have "term"; one of them is no failure.
        error = answer[0].get("error")
        if isinstance(error, str) and error and "term" not in answer[0]:
            return {"status": "error", "error": error, "data": answer}
    return answer


def hoist_error(data: Any, /, **top: Any) -> Dict[str, Any]:
    """The same contract for a failure whose payload was already built.

    26 further sites wrapped an error object they had just assembled --
    ``_format_error_response``, ``create_error_response``, a dbfetch message
    string -- as ``{"status": "error", "data": <that>}``, so the reason was one
    level down from where ``docs/guide/coding_api.rst`` says to read it. See
    :func:`error_payload`; this one does not rebuild the payload, it only
    copies the reason up to the documented key.

    Args:
        data: The payload as the tool built it; it is returned unchanged under
            ``data``. A dict's ``error``, ``message`` or ``detail`` is taken as
            the reason, as is a plain string.
        **top: Fields the tool already reported beside ``data`` (``url`` ...).

    Returns:
        Dict[str, Any]: ``{"status": "error", "error": ..., "data": data, ...}``
    """
    message = ""
    if isinstance(data, dict):
        for key in ("error", "message", "detail"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                message = value
                break
    elif isinstance(data, str):
        message = data
    # Better an explicit admission than a silent empty string: a caller that
    # reads `error` must never be told a failure has no reason when the real
    # answer is that the tool never gave one.
    return {
        "status": "error",
        "error": message.strip() or "the tool reported a failure with no message",
        "data": data,
        **top,
    }


def lift_query_fixed_fields(
    rows: List[Dict[str, Any]],
    fields: Any,
) -> tuple:
    """Lift fields the caller's own query fixed out of the rows.

    A long answer that repeats the caller's own query -- the study accession on
    every one of its associations, the gene symbol on every tissue, the disease
    on every experiment -- spends its room restating what the caller already
    knows. On the hosted service one answer is capped at 50,000 characters, so
    the repetition is what pushes real records out of the answer.

    ``fields`` names fields the CALLER has established are constant *by
    construction* for this request: ``gwas_get_associations_for_study`` was
    given the study accession, so every association it returns carries that
    accession, on every answer to that shape of call, for ever. The rows are
    never inspected to decide.

    That distinction is the whole point. An earlier version of this helper
    lifted a field whenever every row of the answer at hand happened to agree,
    which made the row shape depend on the data: a caller reading
    ``row["host_type"]`` worked while they queried broadly and raised
    ``KeyError`` the first time they asked something narrow enough for the
    rows to agree -- the common case, and the one nothing marked. Deciding from
    the query instead gives a shape that is knowable before the request, the
    same on every answer to that call, and statable in the return schema, so a
    program can be written against it.

    Where a field is constant only by accident, leave it on the rows. The
    characters that costs are the price of a shape a caller can rely on.

    Args:
        rows: The answer's rows. Returned unchanged if empty, or if any entry
            is not a dict.
        fields: Field names the request fixed. A field no row carries is
            skipped.

    Returns:
        tuple: ``(rows, lifted)`` -- the rows without the lifted fields, and a
        dict of the lifted ``field: value`` pairs. ``lifted`` is empty when
        none of the fields was present, and then ``rows`` is the list that was
        passed in.
    """
    if not rows or not all(isinstance(row, dict) for row in rows):
        return rows, {}

    lifted: Dict[str, Any] = {}
    for field in fields:
        present = [row[field] for row in rows if field in row]
        if not present:
            continue
        value = present[0]
        if any(other != value for other in present[1:]):
            # The caller said the request fixed this field and the service
            # disagreed. Lifting one of the values would report the wrong one,
            # so the rows keep it and the caller's claim is what needs fixing.
            logger.warning(
                "%s was lifted as query-fixed but holds more than one value in "
                "this answer; leaving it on the rows",
                field,
            )
            continue
        lifted[field] = value
    if not lifted:
        return rows, {}
    return (
        [{k: v for k, v in row.items() if k not in lifted} for row in rows],
        lifted,
    )


def get_parameter_schema(tool_config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Get parameter schema from tool configuration.

    Args:
        tool_config (Dict[str, Any]): Tool configuration dictionary

    Returns
        Dict[str, Any]: Parameter schema dictionary
    """
    return tool_config.get("parameter", {})


def validate_query(query: Dict[str, Any]) -> bool:
    """
    Validate a query dictionary for required fields and structure.

    Args:
        query (Dict[str, Any]): The query dictionary to validate

    Returns
        bool: True if query is valid, False otherwise
    """
    if not isinstance(query, dict):
        return False

    # Check for basic required fields (customize based on your needs)
    required_fields = ["query", "parameters"]
    for field in required_fields:
        if field not in query:
            return False

    # Additional validation logic can be added here
    return True


def normalize_gene_symbol(gene_symbol: str) -> str:
    """
    Normalize a gene symbol to standard format.

    Args:
        gene_symbol (str): The gene symbol to normalize

    Returns
        str: Normalized gene symbol
    """
    if not isinstance(gene_symbol, str):
        return str(gene_symbol)

    # Convert to uppercase and strip whitespace
    normalized = gene_symbol.strip().upper()

    # Remove common prefixes/suffixes if needed
    # This is a basic implementation - customize as needed
    normalized = re.sub(r"^GENE[-_]?", "", normalized)
    normalized = re.sub(r"[-_]?GENE$", "", normalized)

    return normalized


def format_api_response(
    response_data: Any, format_type: str = "json"
) -> Union[str, Dict[str, Any], List[Any]]:
    """
    Format API response data into a standardized format.

    Args:
        response_data (Any): The response data to format
        format_type (str): The desired output format ('json', 'pretty', 'minimal')

    Returns
        Union[str, Dict[str, Any]]: Formatted response
    """
    if format_type == "json":
        if isinstance(response_data, (dict, list)):
            return response_data
        else:
            return {"data": response_data, "status": "success"}

    elif format_type == "pretty":
        if isinstance(response_data, dict):
            return json.dumps(response_data, indent=2, ensure_ascii=False)
        else:
            return json.dumps(
                {"data": response_data, "status": "success"},
                indent=2,
                ensure_ascii=False,
            )

    elif format_type == "minimal":
        if isinstance(response_data, dict) and "data" in response_data:
            return response_data["data"]
        else:
            return response_data

    else:
        return response_data


def validate_hook_config(config: Dict[str, Any]) -> bool:
    """
    Validate hook configuration for correctness and completeness.

    This function checks that the hook configuration contains all required
    fields and that the structure is valid for the hook system.

    Args:
        config (Dict[str, Any]): Hook configuration to validate

    Returns
        bool: True if configuration is valid, False otherwise
    """
    from .output_hook import hook_config_faults

    if hook_config_faults(config):
        return False
    groups = [
        config,
        *config.get("tool_specific_hooks", {}).values(),
        *config.get("category_hooks", {}).values(),
    ]
    return all(
        validate_hook_conditions(hook.get("conditions", {}))
        for group in groups
        for hook in group.get("hooks", [])
        if isinstance(hook, dict)
    )


def validate_hook_conditions(conditions: Dict[str, Any]) -> bool:
    """
    Validate hook trigger conditions.

    This function checks that the hook conditions are properly structured
    and contain valid operators and thresholds.

    Args:
        conditions (Dict[str, Any]): Hook conditions to validate

    Returns
        bool: True if conditions are valid, False otherwise
    """
    try:
        if not isinstance(conditions, dict):
            return False

        # Validate output length conditions
        if "output_length" in conditions:
            length_condition = conditions["output_length"]
            if not isinstance(length_condition, dict):
                return False

            # Check for required fields
            if "threshold" not in length_condition:
                return False
            if "operator" not in length_condition:
                return False

            # Validate threshold is numeric
            threshold = length_condition["threshold"]
            if not isinstance(threshold, (int, float)) or threshold < 0:
                return False

            # Validate operator
            operator = length_condition["operator"]
            if operator not in [">", ">=", "<", "<=", "==", "!="]:
                return False

        # Validate content type conditions
        if "content_type" in conditions:
            content_type = conditions["content_type"]
            if not isinstance(content_type, str):
                return False
            if content_type not in ["json", "text"]:
                return False

        # Validate tool type and tool name conditions
        for key in ("tool_type", "tool_name"):
            name = conditions.get(key, "")
            if isinstance(name, dict):
                if name.get("operator", "==") not in ["==", "!="]:
                    return False
                name = name.get("value")
            if not isinstance(name, str):
                return False

        return True

    except Exception:
        return False


def leaf_exception(exc: BaseException) -> BaseException:
    """The innermost exception: through exception groups, causes and contexts.

    anyio and asyncio wrap a single network failure in an exception group whose str() is
    "unhandled errors in a TaskGroup (1 sub-exception)", which says nothing about what failed.
    """
    seen = set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        children = getattr(current, "exceptions", None)
        if children:
            current = children[0]
            continue
        # A context raised `from None` was deliberately replaced by this exception's message;
        # Python's own traceback hides it too.
        nested = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
        if nested is not None:
            current = nested
            continue
        return current
    return exc


def concise_exception_message(exc: BaseException) -> str:
    """Return the most useful leaf message without dumping an exception group."""
    leaf = leaf_exception(exc)
    message = str(leaf).strip() or str(exc).strip()
    return message or type(leaf).__name__
