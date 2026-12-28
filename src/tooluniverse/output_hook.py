"""
Output Hook System for ToolUniverse

This module provides a comprehensive hook-based output processing system that allows
for intelligent post-processing of tool outputs. The system supports various types
of hooks including summarization, filtering, and transformation hooks.

Key Components:
- HookRule: Defines conditions for when hooks should trigger
- OutputHook: Base class for all output hooks
- SummarizationHook: Specialized hook for output summarization
- HookManager: Manages and coordinates all hooks

The hook system integrates seamlessly with ToolUniverse's existing architecture,
leveraging AgenticTool and ComposeTool for intelligent output processing.
"""

import copy
import json
import operator
import os
import re
import stat
import threading
import time
import uuid
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Dict, Any, List, Optional
from pathlib import Path
from tooluniverse.logging_config import get_logger
from tooluniverse.utils import open_to_everybody, taken_by_another_user

_logger = get_logger(__name__)


class HookProcessingError(RuntimeError):
    """A deliberate hook failure that must propagate to the caller."""


_OPERATORS = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
}


_DEFAULT_CONFIG_PATH = "template/hook_config.json"
_CONFIG_KEYS = (
    "hooks",
    "tool_specific_hooks",
    "category_hooks",
    "hook_type_defaults",
    "exclude_tools",
    "config_path",
)


# The tool finders, by name or type. A summary of their answer would lose some of the
# tools they found, so no hook touches these, whatever exclude_tools says.
_TOOL_FINDERS = (
    "Tool_RAG",
    "ToolFinderEmbedding",
    "ToolFinderLLM",
    "ToolFinderKeyword",
    "ToolFinderJev",
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_text(value: Any) -> bool:
    return isinstance(value, str)


def _is_text_or_null(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _is_path_or_empty(value: Any) -> bool:
    return not value or isinstance(value, (str, os.PathLike))


def _is_list_of_text(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


# The settings of each hook type that its hook cannot do without: what they must be,
# and how to check it. Settings that fall back to a default are not listed.
_SETTINGS = {
    "SummarizationHook": {
        "composer_tool": ("the name of a tool", _is_text_or_null),
    },
    "FileSaveHook": {
        "temp_dir": ("the path of a folder", _is_path_or_empty),
        "file_prefix": ("text", _is_text_or_null),
    },
    "FilteringHook": {
        "filter_patterns": ("a list of regular expressions", _is_list_of_text),
        "replacement_text": ("text", _is_text),
    },
    "FormattingHook": {
        "max_line_length": ("a number", _is_number),
    },
    "ValidationHook": {
        "error_action": (
            '"warn", "fix" or "fail"',
            lambda value: value in ("warn", "fix", "fail"),
        ),
        "strict_mode": ("true or false", lambda value: isinstance(value, bool)),
        "required_fields": (
            "a list of field names",
            lambda value: _is_list_of_text(value) and all(value),
        ),
        "validation_schema": (
            "a JSON schema",
            lambda value: value is None or isinstance(value, dict),
        ),
    },
    "LoggingHook": {
        "log_file": ("the path of a file", _is_path_or_empty),
        "max_log_size": (
            "a whole number",
            lambda value: value is None or isinstance(value, int),
        ),
    },
}


def _setting_faults(
    where: str, hook_type: str, settings: Dict[str, Any], prefix: str = ""
) -> List[str]:
    """Describe the settings of a hook that have a wrong type."""
    return [
        f"{prefix + key!r} of {where} must be {expected}"
        for key, (expected, fits) in _SETTINGS.get(hook_type, {}).items()
        if prefix + key in settings and not fits(settings[prefix + key])
    ]


def _hook_faults(where: str, hook: Any) -> List[str]:
    """Describe what is wrong with the definition of one hook."""
    if not isinstance(hook, dict):
        return [f"{where} must be an object"]
    faults = []
    hook_type = hook.get("type", "SummarizationHook")
    if not isinstance(hook_type, str):
        faults.append(f"'type' of {where} must be the name of a hook type")
        hook_type = ""
    if not _is_number(hook.get("priority", 1)):
        faults.append(f"'priority' of {where} must be a number")
    if not isinstance(hook.get("hook_config", {}), dict):
        faults.append(f"'hook_config' of {where} must be an object")
    else:
        faults += _setting_faults(where, hook_type, hook.get("hook_config", {}))
    conditions = hook.get("conditions", {})
    if not isinstance(conditions, dict):
        # null included: it must not turn into "every output"
        return [*faults, f"'conditions' of {where} must be an object"]
    if "output_length" in conditions:
        length = conditions["output_length"]
        if (
            not isinstance(length, dict)
            or not _is_number(length.get("threshold", 0))
            or not isinstance(length.get("operator", ">"), str)
        ):
            faults.append(
                f"'output_length' of {where} must have the form "
                '{"operator": ">", "threshold": 5000}'
            )
    for key in ("tool_name", "tool_type"):
        if key in conditions:
            name, operator = conditions[key], "=="
            if isinstance(name, dict):
                name, operator = name.get("value"), name.get("operator", "==")
            if not isinstance(name, str) or not isinstance(operator, str):
                faults.append(
                    f"{key!r} of {where} must be a name or have the form "
                    '{"operator": "==", "value": "name"}'
                )
    if not isinstance(conditions.get("content_type", ""), str):
        faults.append(f'\'content_type\' of {where} must be "json" or "text"')
    return faults


def _label(number: int, hook: Any) -> str:
    """Name a hook for a message."""
    name = hook.get("name") if isinstance(hook, dict) else None
    return f"hook {name!r}" if name else f"hook {number}"


def _is_off(hook: Any) -> bool:
    return isinstance(hook, dict) and not hook.get("enabled", True)


def hook_config_faults(config: Any) -> List[str]:
    """
    Describe everything in a hook configuration that HookManager cannot use.

    A hook that is switched off cannot keep the others from starting, so it is not
    looked at here; HookManager leaves it out if it has a fault.

    Args:
        config (Any): Hook configuration

    Returns
        List[str]: One sentence for each fault; empty if the configuration is usable
    """
    if not isinstance(config, dict):
        return ["the configuration must be an object"]
    faults = []
    groups = [("hooks", config.get("hooks", []))]
    for section in ("tool_specific_hooks", "category_hooks"):
        members = config.get(section, {})
        if not isinstance(members, dict):
            faults.append(f"{section!r} must be an object")
            continue
        for name, group in members.items():
            where = f"{section}[{name!r}]"
            if isinstance(group, dict) and isinstance(group.get("hooks", []), list):
                if group.get("enabled", True):
                    groups.append((where, group.get("hooks", [])))
            else:
                faults.append(
                    f'{where} must have the form {{"enabled": true, "hooks": [...]}}'
                )
    used_types = set()
    for where, hooks in groups:
        if not isinstance(hooks, list):
            faults.append(f"{where!r} must be a list of hooks")
            continue
        for number, hook in enumerate(hooks, 1):
            if _is_off(hook):
                continue
            faults += _hook_faults(f"{_label(number, hook)} in {where}", hook)
            if isinstance(hook, dict):
                used_types.add(str(hook.get("type", "SummarizationHook")))

    excluded = config.get("exclude_tools") or []
    if not isinstance(excluded, str) and not (
        isinstance(excluded, list) and all(isinstance(name, str) for name in excluded)
    ):
        faults.append("'exclude_tools' must be a list of names")
    defaults = config.get("hook_type_defaults", {})
    if not isinstance(defaults, dict) or not all(
        isinstance(value, dict) for value in defaults.values()
    ):
        faults.append("'hook_type_defaults' must be an object of objects")
    else:
        for hook_type in sorted(used_types & set(defaults)):
            faults += _setting_faults(
                f"hook_type_defaults[{hook_type!r}]",
                hook_type,
                defaults[hook_type],
                prefix="default_",
            )
    return faults


class HookRule:
    """
    Defines rules for when hooks should be triggered.

    A hook runs when all of its conditions are met; without conditions it always
    runs. The conditions are:

    - output_length: {"operator": ">", "threshold": 5000}, with any of
      > >= < <= == !=
    - tool_name, tool_type: a name, or {"operator": "==" or "!=", "value": name}
    - content_type: "json" (objects, lists and text holding either) or "text"

    A condition this class cannot check is left out, and a warning names it.

    Args:
        conditions (Dict[str, Any]): Dictionary containing condition specifications

    Attributes:
        conditions (Dict[str, Any]): The condition specifications
    """

    def __init__(self, conditions: Dict[str, Any]):
        """
        Initialize the hook rule with conditions.

        Args:
            conditions (Dict[str, Any]): Condition specifications including
                output_length, content_type, tool_type, etc.
        """
        self.conditions = conditions
        for problem in self._unchecked():
            _logger.warning("Hook condition not checked: %s", problem)

    def _unchecked(self) -> List[str]:
        """Describe the conditions that evaluate() cannot check."""
        problems = []
        for key, condition in self.conditions.items():
            if key not in ("output_length", "tool_name", "tool_type", "content_type"):
                problems.append(f"unknown condition {key!r}")
            elif key == "content_type":
                if condition not in ("json", "text"):
                    problems.append(f"content_type {condition!r} (json or text)")
            elif isinstance(condition, dict):
                known = list(_OPERATORS) if key == "output_length" else ["==", "!="]
                used = condition.get("operator", known[0])
                if used not in known:
                    problems.append(f"{key} operator {used!r} (one of {known})")
        return problems

    def evaluate(
        self,
        result: Any,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Dict[str, Any],
    ) -> bool:
        """
        Evaluate whether all conditions are met.

        Args:
            result (Any): The tool output to evaluate
            tool_name (str): Name of the tool that produced the output
            arguments (Dict[str, Any]): Arguments passed to the tool
            context (Dict[str, Any]): Additional context information

        Returns
            bool: True if every condition is met, False otherwise
        """
        length = self.conditions.get("output_length")
        if length is not None:
            compare = _OPERATORS.get(length.get("operator", ">"))
            if compare and not compare(len(str(result)), length.get("threshold", 5000)):
                return False

        for key, actual in (
            ("tool_name", tool_name),
            ("tool_type", context.get("tool_type", "")),
        ):
            if key in self.conditions and not self._name_matches(
                actual, self.conditions[key]
            ):
                return False

        is_text = isinstance(result, str)
        content_type = self.conditions.get("content_type")
        if content_type == "text":
            return is_text
        if content_type == "json":
            return isinstance(result, (dict, list)) or (
                is_text and result.lstrip()[:1] in ("{", "[")
            )
        return True

    @staticmethod
    def _name_matches(actual: str, condition: Any) -> bool:
        """Compare a name with a plain name or an {"operator", "value"} object."""
        if not isinstance(condition, dict):
            return actual == condition
        compare = {"==": operator.eq, "!=": operator.ne}.get(
            condition.get("operator", "==")
        )
        return compare is None or compare(actual, condition.get("value"))


class OutputHook:
    """
    Base class for all output hooks.

    This abstract base class defines the interface that all output hooks must implement.
    Hooks are used to process tool outputs after execution, enabling features like
    summarization, filtering, transformation, and validation.

    Args:
        config (Dict[str, Any]): Hook configuration including name, enabled status,
            priority, and conditions

    Attributes:
        config (Dict[str, Any]): Hook configuration
        name (str): Name of the hook
        enabled (bool): Whether the hook is enabled
        priority (int): Hook priority (lower numbers execute first)
        rule (HookRule): Rule for when this hook should trigger
    """

    def __init__(self, config: Dict[str, Any]):
        """
        Initialize the output hook with configuration.

        Args:
            config (Dict[str, Any]): Hook configuration containing:
                - name: Hook identifier
                - enabled: Whether hook is active
                - priority: Execution priority
                - conditions: Trigger conditions
        """
        self.config = config
        self.name = config.get("name", "unnamed_hook")
        self.enabled = config.get("enabled", True)
        self.priority = config.get("priority", 1)
        self.rule = HookRule(config.get("conditions", {}))

    def should_trigger(
        self,
        result: Any,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Dict[str, Any],
    ) -> bool:
        """
        Determine if this hook should be triggered for the given output.

        Args:
            result (Any): The tool output to evaluate
            tool_name (str): Name of the tool that produced the output
            arguments (Dict[str, Any]): Arguments passed to the tool
            context (Dict[str, Any]): Additional context information

        Returns
            bool: True if hook should trigger, False otherwise
        """
        if not self.enabled:
            return False
        return self.rule.evaluate(result, tool_name, arguments, context)

    def process(
        self,
        result: Any,
        tool_name: str | None = None,
        arguments: Dict[str, Any] | None = None,
        context: Dict[str, Any] | None = None,
    ) -> Any:
        """
        Process the tool output.

        This method must be implemented by subclasses to define the specific
        processing logic for the hook.

        Args:
            result (Any): The tool output to process
            tool_name (str): Name of the tool that produced the output
            arguments (Dict[str, Any]): Arguments passed to the tool
            context (Dict[str, Any]): Additional context information

        Returns
            Any: The processed output

        Raises:
            NotImplementedError: If not implemented by subclass
        """
        raise NotImplementedError("Subclasses must implement process method")


@dataclass
class SummarizationHookConfig:
    composer_tool: str = "OutputSummarizationComposer"
    chunk_size: int = (
        30000  # Increased to 30000 to minimize chunk count and improve success rate
    )
    focus_areas: str = "key_findings_and_results"
    max_summary_length: int = 3000
    composer_timeout_sec: int = 300

    def validate(self) -> "SummarizationHookConfig":
        # Validate numeric fields; clamp to sensible defaults if invalid
        if not isinstance(self.chunk_size, int) or self.chunk_size <= 0:
            self.chunk_size = 30000
        if not isinstance(self.max_summary_length, int) or self.max_summary_length <= 0:
            self.max_summary_length = 3000
        if (
            not isinstance(self.composer_timeout_sec, int)
            or self.composer_timeout_sec <= 0
        ):
            self.composer_timeout_sec = 300
        if not isinstance(self.composer_tool, str) or not self.composer_tool:
            self.composer_tool = "OutputSummarizationComposer"
        return self


class SummarizationHook(OutputHook):
    """
    Hook for intelligent output summarization using AI.

    This hook uses the ToolUniverse's AgenticTool and ComposeTool infrastructure
    to provide intelligent summarization of long tool outputs. It supports
    chunking large outputs, processing each chunk with AI, and merging results.

    Args:
        config (Dict[str, Any]): Hook configuration including summarization parameters
        tooluniverse: Reference to the ToolUniverse instance

    Attributes:
        tooluniverse: ToolUniverse instance for tool execution
        composer_tool (str): Name of the ComposeTool for summarization
        chunk_size (int): Size of chunks for processing large outputs
        focus_areas (str): Areas to focus on during summarization
        max_summary_length (int): Maximum length of final summary
    """

    def __init__(self, config: Dict[str, Any] | SummarizationHookConfig, tooluniverse):
        """
        Initialize the summarization hook.

        Args:
            config (Dict[str, Any]): Hook configuration
            tooluniverse: ToolUniverse instance for executing summarization tools
        """
        super().__init__(config if isinstance(config, dict) else {"hook_config": {}})
        self.tooluniverse = tooluniverse
        # Normalize input to config dataclass
        if isinstance(config, SummarizationHookConfig):
            cfg = config
        else:
            raw = config.get("hook_config", {}) if isinstance(config, dict) else {}
            # Breaking change: only support composer_tool going forward
            cfg = SummarizationHookConfig(
                composer_tool=raw.get("composer_tool", "OutputSummarizationComposer"),
                # Default should match SummarizationHookConfig and documentation.
                chunk_size=raw.get("chunk_size", 30000),
                focus_areas=raw.get("focus_areas", "key_findings_and_results"),
                max_summary_length=raw.get("max_summary_length", 3000),
                composer_timeout_sec=raw.get("composer_timeout_sec", 300),
            )
        self.config_obj = cfg.validate()
        self.composer_tool = self.config_obj.composer_tool
        self.chunk_size = self.config_obj.chunk_size
        self.focus_areas = self.config_obj.focus_areas
        self.max_summary_length = self.config_obj.max_summary_length
        self.composer_timeout_sec = self.config_obj.composer_timeout_sec

    def process(
        self,
        result: Any,
        tool_name: Optional[str] = None,
        arguments: Optional[Dict[str, Any]] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """
        Execute summarization processing using Compose Summarizer Tool.

        This method orchestrates the summarization workflow by:
        1. Preparing parameters for the Compose Summarizer Tool
        2. Calling the tool through ToolUniverse
        3. Processing and returning the summarized result

        Args:
            result (Any): The tool output to summarize
            tool_name (str): Name of the tool that produced the output
            arguments (Dict[str, Any]): Arguments passed to the tool
            context (Dict[str, Any]): Additional context information

        Returns
            Any: The summarized output, or original output if summarization fails
        """
        try:
            # Backward-compat: allow calling process(result) only
            if tool_name is None:
                tool_name = "unknown_tool"
            if arguments is None:
                arguments = {}
            if context is None:
                context = {}
            # Explicitly preserve None and empty string semantics
            if result is None:
                return None
            if isinstance(result, str) and result == "":
                return ""
            # Debug: basic context
            try:
                _len = len(str(result))
            except Exception:
                _len = -1
            _logger.debug(
                "SummarizationHook process: tool=%s, result_len=%s, chunk_size=%s, max_summary_length=%s",
                tool_name,
                _len,
                self.chunk_size,
                self.max_summary_length,
            )
            # Check if the required tools are available
            if (
                self.composer_tool not in self.tooluniverse.callable_functions
                and self.composer_tool not in self.tooluniverse.all_tool_dict
            ):
                _logger.warning(
                    "Summarization tool '%s' not available; returning original output",
                    self.composer_tool,
                )
                return result

            # Prepare parameters for Compose Summarizer Tool
            composer_args = {
                "tool_output": str(result),
                "query_context": self._extract_query_context(context),
                "tool_name": tool_name,
                "chunk_size": self.chunk_size,
                "focus_areas": self.focus_areas,
                "max_summary_length": self.max_summary_length,
            }

            # Call Compose Summarizer Tool through ToolUniverse
            _logger.debug(
                "Calling composer tool '%s' (timeout=%ss)",
                self.composer_tool,
                self.composer_timeout_sec,
            )
            # Run composer with timeout to avoid hangs
            try:
                # A daemon thread, not a ThreadPoolExecutor: leaving a pool's `with`
                # block waits for its worker, and so does the interpreter at exit, so
                # a late summary kept the caller waiting past the limit.
                _future: Future = Future()

                def _call_composer():
                    try:
                        _future.set_result(
                            self.tooluniverse.run_one_function(
                                {"name": self.composer_tool, "arguments": composer_args}
                            )
                        )
                    except BaseException as _e:  # raised again by result() below
                        _future.set_exception(_e)

                threading.Thread(
                    target=_call_composer, name="tu-summarization-hook", daemon=True
                ).start()
                composer_result = _future.result(timeout=self.composer_timeout_sec)
            except Exception as _e_timeout:
                # Timeout or execution error; log and fall back to original output
                _logger.warning("Composer execution failed/timeout: %s", _e_timeout)
                return result
            # Debug: show composer result meta
            try:
                if isinstance(composer_result, dict):
                    success = composer_result.get("success", False)
                    summary_len = len(composer_result.get("summary", ""))
                    _logger.debug(
                        "Composer result: success=%s summary_len=%s",
                        success,
                        summary_len,
                    )
            except Exception as _e_dbg:
                _logger.debug("Debug error inspecting composer_result: %s", _e_dbg)

            # Process Compose Tool result
            if isinstance(composer_result, dict) and composer_result.get("success"):
                return composer_result.get("summary", result)
            elif isinstance(composer_result, str):
                return composer_result
            else:
                _logger.warning(
                    "Compose Summarizer Tool returned unexpected result: %s",
                    composer_result,
                )
                return result

        except Exception as e:
            error_msg = str(e)
            _logger.error("Error in summarization hook: %s", error_msg)
            # Check if the error is due to missing tools
            if "not found" in error_msg.lower() or "ToolOutputSummarizer" in error_msg:
                _logger.error(
                    "Required summarization tools are not available. Please ensure the SMCP server is started with hooks enabled."
                )
            return result

    def _extract_query_context(self, context: Dict[str, Any]) -> str:
        """
        Extract query context from execution context.

        This method attempts to identify the original user query or intent
        from the context information to provide better summarization.

        Args:
            context (Dict[str, Any]): Execution context containing arguments and metadata

        Returns
            str: Extracted query context or fallback description
        """
        arguments = context.get("arguments", {})

        # Common query parameter names
        query_keys = ["query", "question", "input", "text", "search_term", "prompt"]
        for key in query_keys:
            if key in arguments:
                return str(arguments[key])

        # If no explicit query found, return tool name as context
        return f"Tool execution: {context.get('tool_name', 'unknown')}"


class HookManager:
    """
    Manages and coordinates all output hooks.

    The HookManager is responsible for loading hook configurations, creating
    hook instances, and applying hooks to tool outputs. It provides a unified
    interface for hook management and supports dynamic configuration updates.

    Args:
        config (Dict[str, Any]): Hook manager configuration
        tooluniverse: Reference to the ToolUniverse instance

    Attributes:
        config (Dict[str, Any]): Hook manager configuration
        tooluniverse: ToolUniverse instance for tool execution
        hooks (List[OutputHook]): List of loaded hook instances
        enabled (bool): Whether hook processing is enabled
        config_path (str): Path to hook configuration file
    """

    def __init__(self, config: Dict[str, Any], tooluniverse):
        """
        Initialize the hook manager.

        Args:
            config (Dict[str, Any]): Configuration for hook manager
            tooluniverse: ToolUniverse instance for executing tools
        """
        if not isinstance(config, dict):
            raise ValueError("Hook config: the configuration must be an object")
        self.config = config
        self.tooluniverse = tooluniverse
        self.hooks: List[OutputHook] = []
        self.enabled = True
        # Alias for tests that expect hooks_enabled flag
        self.hooks_enabled = self.enabled
        self.config_path = config.get("config_path") or _DEFAULT_CONFIG_PATH
        if not isinstance(self.config_path, (str, Path)):
            raise ValueError("Hook config: 'config_path' must be the path of a file")
        self._pending_tools_to_load: List[str] = []
        # Cache excluded patterns for performance
        self._excluded_patterns_cache = None
        self._allow_unavailable_llm_hooks = False
        self._waits_for_llm = False
        self._load_hook_config()
        self._refuse_faults()
        self._start()

    def _refuse_faults(self):
        """Refuse a configuration that would fail on every tool call."""
        faults = hook_config_faults(self.config)
        if faults:
            raise ValueError(f"Hook config: {'; '.join(faults)}")

    def _start(self):
        """Create the hooks of the current configuration."""
        unused = [
            key
            for key in self.config
            if key not in _CONFIG_KEYS and not key.startswith("_")
        ]
        if unused:
            _logger.warning("Hook config settings that have no effect: %s", unused)

        # Only summarization hooks require an LLM. Local hooks remain useful in
        # environments without model credentials.
        self._llm_hooks_available = self._validate_llm_api_keys()
        local = self._has_local_hooks()
        self._waits_for_llm = (
            not self._llm_hooks_available
            and not local
            and not self._allow_unavailable_llm_hooks
        )
        if self._waits_for_llm:
            _logger.warning("LLM API keys not available. LLM hooks will be disabled.")
            _logger.info(
                "To enable hooks, please set LLM API keys environment variable."
            )
            self.hooks = []
            self.enabled = self.hooks_enabled = False
            return

        if not self._llm_hooks_available:
            _logger.warning(
                "LLM API keys not available. Local hooks will remain enabled; "
                "summarization hooks will be skipped."
            )

        self._load_hooks()
        self.hooks_enabled = self.enabled

    def apply_hooks(
        self,
        result: Any,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Any:
        """
        Apply all applicable hooks to the tool output.

        This method iterates through all loaded hooks, checks if they should
        be applied to the current output, and processes the output through
        each applicable hook in priority order.

        Args:
            result (Any): The tool output to process
            tool_name (str): Name of the tool that produced the output
            arguments (Dict[str, Any]): Arguments passed to the tool
            context (Dict[str, Any]): Additional context information

        Returns
            Any: The processed output after applying all applicable hooks

        Raises:
            HookProcessingError: If a hook deliberately rejects the output
        """
        if not self.enabled:
            return result

        context = context or {}
        try:
            # Prevent recursive hook processing
            if self._is_hook_tool(tool_name, context.get("tool_type")):
                return result
            # Sort hooks by priority (lower numbers execute first)
            sorted_hooks = sorted(self.hooks, key=lambda h: h.priority)
        except Exception:
            # The configuration was changed after it was checked. A tool call still
            # gets its answer.
            _logger.exception("Hooks failed for tool %s; result unchanged", tool_name)
            return result

        summarized = saved = False
        for hook in sorted_hooks:
            try:
                if not hook.enabled:
                    continue
                # One summary and one file for each output. After that, what is left
                # is a summary, or a notice that must keep the path of its file.
                if isinstance(hook, SummarizationHook) and (summarized or saved):
                    continue
                if isinstance(hook, FileSaveHook) and saved:
                    continue

                # Check if hook is applicable to current tool
                if self._is_hook_applicable(hook, tool_name, context):
                    if hook.should_trigger(result, tool_name, arguments, context):
                        _logger.debug(
                            "Applying hook: %s for tool: %s", hook.name, tool_name
                        )
                        if isinstance(hook, SummarizationHook):
                            # Only now: checking the key of its model is a model call
                            self._load_pending_tools()
                            summarized = True
                        result = hook.process(result, tool_name, arguments, context)
                        saved = saved or isinstance(hook, FileSaveHook)
            except HookProcessingError:
                raise
            except Exception:
                _logger.exception(
                    "Hook %s failed for tool %s; preserving the current result",
                    hook.name,
                    tool_name,
                )

        return result

    def _validate_llm_api_keys(self) -> bool:
        """
        Validate that LLM API keys are available for hook tools.

        Returns
            bool: True if API keys are available, False otherwise
        """
        from .agentic_tool import AgenticTool

        if AgenticTool.has_any_api_keys():
            _logger.debug("LLM API keys validated successfully")
            return True
        else:
            _logger.error("LLM API key validation failed: No API keys available")
            _logger.info("To enable hooks, please set API key environment variables.")
            return False

    def enable_hook(self, hook_name: str):
        """
        Enable a specific hook by name.

        Args:
            hook_name (str): Name of the hook to enable
        """
        hook = self.get_hook(hook_name)
        if hook:
            hook.enabled = True
            _logger.info("Enabled hook: %s", hook_name)
        else:
            _logger.error("Hook not found: %s", hook_name)

    def disable_hook(self, hook_name: str):
        """
        Disable a specific hook by name.

        Args:
            hook_name (str): Name of the hook to disable
        """
        hook = self.get_hook(hook_name)
        if hook:
            hook.enabled = False
            _logger.info("Disabled hook: %s", hook_name)
        else:
            _logger.error("Hook not found: %s", hook_name)

    def toggle_hooks(self, enabled: bool):
        """
        Enable or disable all hooks globally.

        Args:
            enabled (bool): True to enable all hooks, False to disable
        """
        waited, self._waits_for_llm = self._waits_for_llm, False
        self.enabled = enabled
        self.hooks_enabled = enabled
        if enabled and waited:  # a model key may have been set since
            self._start()
        status = "enabled" if enabled else "disabled"
        _logger.info("Hooks %s", status)

    # Backward-compat: tests reference enable_hooks/disable_hooks APIs
    def enable_hooks(self):
        """Enable hooks and (re)load configurations and required tools."""
        # This explicit API preserves the historical opt-in behavior: callers
        # may configure the credential after constructing the manager.
        self._allow_unavailable_llm_hooks = True
        self.toggle_hooks(True)
        self._load_hooks()
        if any(isinstance(hook, SummarizationHook) for hook in self.hooks):
            self._ensure_hook_tools_loaded()

    def disable_hooks(self):
        """Disable hooks and clear in-memory hook instances."""
        self.toggle_hooks(False)
        # Do not destroy config; just clear active hooks
        self.hooks = []

    def reload_config(self, config_path: Optional[str] = None):
        """
        Reload hook configuration from file.

        A file that cannot be used raises, and the hooks stay as they are.

        Args:
            config_path (Optional[str]): Path to configuration file.
                If None, reads the current config_path again. A configuration that
                was given as a dict, without a path, is kept.
        """
        before = dict(vars(self))
        try:
            if config_path:
                self.config_path = str(config_path)
            if self.config_path != _DEFAULT_CONFIG_PATH:
                self.config = {}
            self._load_hook_config()
            self._refuse_faults()
            self._excluded_patterns_cache = None  # Clear cache on reload
            if self._waits_for_llm:  # off for want of a model, not by the user
                self.enabled = True
            self._start()
        except Exception:
            vars(self).update(before)
            raise
        _logger.info("Reloaded hook configuration")

    def get_hook(self, hook_name: str) -> Optional[OutputHook]:
        """
        Get a hook instance by name.

        Args:
            hook_name (str): Name of the hook to retrieve

        Returns
            Optional[OutputHook]: Hook instance if found, None otherwise
        """
        for hook in self.hooks:
            if hook.name == hook_name:
                return hook
        return None

    def _load_hook_config(self):
        """
        Load hook configuration from file.

        A `config_path` in the configuration, or given to reload_config(), names a
        JSON file; settings given next to it win over those in the file. A
        configuration without any hooks, such as only exclude_tools, changes the
        default configuration.

        Raises:
            OSError, ValueError: If the file at config_path cannot be used
        """
        if self.config_path != _DEFAULT_CONFIG_PATH:
            content = json.loads(Path(self.config_path).read_text(encoding="utf-8"))
            if not isinstance(content, dict):
                raise ValueError(f"Hook config {self.config_path} must be an object")
            self.config = {**content, **self.config}

        if any(
            section in self.config
            for section in ("hooks", "tool_specific_hooks", "category_hooks")
        ):
            return

        try:
            config_file = self._get_config_file_path()
            content = (
                config_file.read_text(encoding="utf-8")
                if hasattr(config_file, "read_text")
                else Path(config_file).read_text(encoding="utf-8")
            )
            self.config = {**json.loads(content), **self.config}
        except Exception as e:
            print(f"Warning: Could not load hook config: {e}")

    def _get_config_file_path(self):
        """
        Get the path to the default hook configuration file.

        Returns
            Path: Path to the configuration file
        """
        try:
            import importlib.resources as pkg_resources
        except ImportError:
            import importlib_resources as pkg_resources

        try:
            data_files = pkg_resources.files("tooluniverse.template")
            config_file = data_files / "hook_config.json"
            return config_file
        except Exception:
            # Fallback to file-based path resolution
            current_dir = Path(__file__).parent
            config_file = current_dir / "template" / "hook_config.json"
            return config_file

    def _load_hooks(self):
        """
        Load hook configurations and create hook instances.

        This method processes the configuration and creates appropriate
        hook instances for global, tool-specific, and category-specific hooks.
        It also automatically loads any tools required by the hooks.
        """
        self.hooks = []

        # Work on copies because hook metadata and defaults are added while loading.
        all_hook_configs = []
        for hook_config in self._collect_hook_configs():
            faults = _is_off(hook_config) and _hook_faults("the hook", hook_config)
            if faults:
                self._leave_out(hook_config, "; ".join(faults))
            else:
                all_hook_configs.append(hook_config)

        # Do not initialize LLM-backed tools when only local hooks can run.
        loadable_hook_configs = all_hook_configs
        if not self._llm_hooks_available and not self._allow_unavailable_llm_hooks:
            loadable_hook_configs = [
                config
                for config in all_hook_configs
                if config.get("type", "SummarizationHook") != "SummarizationHook"
            ]
        self._auto_load_hook_tools(loadable_hook_configs)

        # Note: Hook tools will be pre-loaded when ToolUniverse.load_tools() is called
        # This is handled in the _load_pending_tools method

        # Create hook instances
        for number, hook_config in enumerate(all_hook_configs, 1):
            try:
                hook = self._create_hook_instance(hook_config)
            except Exception as error:
                if _is_off(hook_config):
                    self._leave_out(hook_config, str(error))
                    continue
                raise ValueError(
                    f"Hook config: {_label(number, hook_config)} cannot start: {error}"
                ) from error
            if hook:
                self.hooks.append(hook)

    @staticmethod
    def _leave_out(hook_config: Dict[str, Any], fault: str):
        """Say that a hook that is switched off cannot be switched on later."""
        _logger.warning(
            "Hook %r is switched off and left out, because it cannot be used: %s",
            hook_config.get("name", "unnamed_hook"),
            fault,
        )

    def _collect_hook_configs(self) -> List[Dict[str, Any]]:
        """Collect enabled hook definitions without mutating user configuration."""
        all_hook_configs = copy.deepcopy(self.config.get("hooks", []))

        for section, target in (
            ("tool_specific_hooks", "tool_name"),
            ("category_hooks", "category"),
        ):
            for name, group in self.config.get(section, {}).items():
                if not group.get("enabled", True):
                    continue
                for hook_config in copy.deepcopy(group.get("hooks", [])):
                    hook_config[target] = name
                    all_hook_configs.append(hook_config)

        return all_hook_configs

    def _has_local_hooks(self) -> bool:
        """Return whether at least one enabled hook does not require an LLM."""
        return any(
            hook.get("enabled", True)
            and hook.get("type", "SummarizationHook") != "SummarizationHook"
            for hook in self._collect_hook_configs()
        )

    def _auto_load_hook_tools(self, hook_configs: List[Dict[str, Any]]):
        """
        Automatically load tools required by hooks.

        This method analyzes hook configurations to determine which tools
        are needed and automatically loads them into the ToolUniverse.

        Args:
            hook_configs (List[Dict[str, Any]]): List of hook configurations
        """
        required_tools = set()

        for hook_config in hook_configs:
            hook_type = hook_config.get("type", "SummarizationHook")
            hook_config_section = hook_config.get("hook_config", {})

            # Determine required tools based on hook type
            if hook_type == "SummarizationHook":
                composer_tool = hook_config_section.get(
                    "composer_tool", "OutputSummarizationComposer"
                )
                required_tools.add(composer_tool)
                # Also need the agentic tool for summarization
                required_tools.add("ToolOutputSummarizer")
            elif hook_type == "FilteringHook":
                # Add filtering-related tools if any
                pass
            elif hook_type == "FormattingHook":
                # Add formatting-related tools if any
                pass
            elif hook_type == "ValidationHook":
                # Add validation-related tools if any
                pass
            elif hook_type == "LoggingHook":
                # Add logging-related tools if any
                pass

        # Load required tools
        if required_tools:
            tools_to_load = []
            for tool in required_tools:
                # Map tool names to their categories
                if tool in ["OutputSummarizationComposer", "ToolOutputSummarizer"]:
                    tools_to_load.append("output_summarization")
                # Add more mappings as needed

            if tools_to_load:
                try:
                    # Ensure ComposeTool is available
                    from .compose_tool import ComposeTool
                    from .tool_registry import register_external_tool

                    register_external_tool("ComposeTool", ComposeTool)

                    # A ToolUniverse without tools loads all of them on its first
                    # call; the hook's own tools must not make it look filled
                    if getattr(self.tooluniverse, "all_tools", None):
                        # Load the tools and verify they were loaded.
                        # `tools_to_load` is a list of CATEGORIES, so this used
                        # to bind to `categories=` with no `include_tools`, and
                        # load_tools() then clears the registry by default --
                        # replacing every loaded tool with that one category for
                        # the rest of the session.
                        self.tooluniverse.load_tools(
                            tools_to_load, clear_existing=False
                        )

                        # Verify that the required tools are actually available
                        missing_tools = []
                        for tool in required_tools:
                            if (
                                tool not in self.tooluniverse.callable_functions
                                and tool not in self.tooluniverse.all_tool_dict
                            ):
                                missing_tools.append(tool)

                        if missing_tools:
                            _logger.warning(
                                "Some hook tools could not be loaded: %s", missing_tools
                            )
                            _logger.info("This may cause summarization hooks to fail.")
                        else:
                            _logger.info(
                                "Auto-loaded hook tools: %s",
                                ", ".join(tools_to_load),
                            )
                    else:
                        # Store tools to load later when ToolUniverse is ready
                        self._pending_tools_to_load = tools_to_load
                        _logger.info(
                            "Hook tools queued for loading: %s",
                            ", ".join(tools_to_load),
                        )
                except Exception as e:
                    _logger.warning("Could not auto-load hook tools: %s", e)
                    _logger.info("This will cause summarization hooks to fail.")

    def _ensure_hook_tools_loaded(self):
        """
        Ensure that tools required by hooks are loaded.

        This method is called during HookManager initialization to make sure
        the necessary tools (like output_summarization tools) are available.

        Note: Hook tools (especially AgenticTool types like ToolOutputSummarizer)
        may be filtered out during normal loading if LLM API keys are not
        available. This method force-loads them directly from the JSON config
        to ensure they are always available for discovery, even if they won't
        function without API keys.
        """
        try:
            # Ensure ComposeTool and AgenticTool are available in registry
            from .compose_tool import ComposeTool
            from .agentic_tool import AgenticTool
            from .tool_registry import register_external_tool

            register_external_tool("ComposeTool", ComposeTool)
            register_external_tool("AgenticTool", AgenticTool)

            # Load output_summarization tools if not already loaded
            if (
                not hasattr(self.tooluniverse, "tool_category_dicts")
                or "output_summarization" not in self.tooluniverse.tool_category_dicts
            ):
                _logger.info("Loading output_summarization tools for hooks")
                # additive: this runs while a universe full of tools is already
                # loaded, and the default would replace all of them
                self.tooluniverse.load_tools(
                    ["output_summarization"], clear_existing=False
                )

            # Required hook tools
            required_tools = ["ToolOutputSummarizer", "OutputSummarizationComposer"]

            # Force-load hook tools filtered out (e.g., AgenticTool w/o API keys)
            # This ensures tools are available for discovery even if not executable
            missing_from_dict = [
                t
                for t in required_tools
                if t not in getattr(self.tooluniverse, "all_tool_dict", {})
            ]

            if missing_from_dict:
                _logger.info(
                    "Force-loading hook tools that were filtered out: %s",
                    missing_from_dict,
                )
                self._force_load_hook_tools_from_json(missing_from_dict)

            # Pre-instantiate hook tools to ensure they're available in callable_functions
            for tool_name in required_tools:
                if (
                    tool_name in self.tooluniverse.all_tool_dict
                    and tool_name not in self.tooluniverse.callable_functions
                ):
                    try:
                        self.tooluniverse.init_tool(
                            self.tooluniverse.all_tool_dict[tool_name],
                            add_to_cache=True,
                        )
                        _logger.debug("Pre-loaded hook tool: %s", tool_name)
                    except Exception as e:
                        _logger.warning(
                            "Failed to pre-load hook tool %s: %s", tool_name, e
                        )

            # Verify the tools were loaded
            missing_tools = []
            for tool in required_tools:
                if (
                    hasattr(self.tooluniverse, "callable_functions")
                    and tool not in self.tooluniverse.callable_functions
                    and hasattr(self.tooluniverse, "all_tool_dict")
                    and tool not in self.tooluniverse.all_tool_dict
                ):
                    missing_tools.append(tool)

            if missing_tools:
                _logger.warning(
                    "Some hook tools could not be loaded: %s", missing_tools
                )
                _logger.info("This may cause summarization hooks to fail")
            else:
                _logger.info("Hook tools loaded successfully: %s", required_tools)

        except Exception as e:
            _logger.error("Error loading hook tools: %s", e)
            _logger.info("This will cause summarization hooks to fail")

    def _force_load_hook_tools_from_json(self, tool_names: List[str]):
        """
        Force-load hook tools from JSON, bypassing API key checks.

        This is necessary because AgenticTool types get filtered out during
        normal loading when LLM API keys are not available. Hook tools need
        to be available for discovery even without proper API keys.

        Args:
            tool_names: List of tool names to force-load
        """
        import json
        import os

        # Path to the output_summarization_tools.json file
        current_dir = os.path.dirname(os.path.abspath(__file__))
        json_path = os.path.join(current_dir, "data", "output_summarization_tools.json")

        if not os.path.exists(json_path):
            _logger.warning("Hook tools JSON not found: %s", json_path)
            return

        try:
            with open(json_path, "r", encoding="utf-8") as f:
                tools_data = json.load(f)

            for tool_config in tools_data:
                tool_name = tool_config.get("name")
                if tool_name in tool_names:
                    # Add to all_tool_dict for discovery
                    if hasattr(self.tooluniverse, "all_tool_dict"):
                        self.tooluniverse.all_tool_dict[tool_name] = tool_config
                        _logger.debug(
                            "Force-added hook tool to all_tool_dict: %s", tool_name
                        )

                    # Add to all_tools list if not present
                    if hasattr(self.tooluniverse, "all_tools"):
                        existing_names = [
                            t.get("name")
                            for t in self.tooluniverse.all_tools
                            if isinstance(t, dict)
                        ]
                        if tool_name not in existing_names:
                            self.tooluniverse.all_tools.append(tool_config)
                            _logger.debug(
                                "Force-added hook tool to all_tools: %s", tool_name
                            )

        except Exception as e:
            _logger.warning("Failed to force-load hook tools from JSON: %s", e)

    def _load_pending_tools(self):
        """
        Load any pending tools that were queued during initialization.

        This method is called before the first summary, so that a session without
        long outputs neither loads the summary tools nor asks a model anything.
        """
        if self._pending_tools_to_load and hasattr(self.tooluniverse, "all_tools"):
            try:
                # additive, for the same reason as the call above
                self.tooluniverse.load_tools(
                    self._pending_tools_to_load, clear_existing=False
                )
                _logger.info(
                    "Loaded pending hook tools: %s",
                    ", ".join(self._pending_tools_to_load),
                )
                self._pending_tools_to_load = []  # Clear the pending list
            except Exception as e:
                _logger.warning("Could not load pending hook tools: %s", e)

        self._ensure_hook_tools_loaded()

    def _is_hook_tool(self, tool_name: str, tool_type: Optional[str] = None) -> bool:
        """
        Check if a tool is a hook-related tool that should not be processed by hooks.

        This prevents recursive hook processing where hook tools (like ToolOutputSummarizer)
        produce output that would trigger more hook processing.

        Args:
            tool_name (str): Name of the tool to check
            tool_type (Optional[str]): Its type; exclude_tools may name either

        Returns
            bool: True if the tool is a hook tool and should be excluded from hook processing
        """
        # Cache excluded patterns for performance
        if self._excluded_patterns_cache is None:
            excluded = self.config.get("exclude_tools") or []
            if isinstance(excluded, str):
                excluded = [excluded]
            self._excluded_patterns_cache = [
                "ToolOutputSummarizer",
                "OutputSummarizationComposer",
                *_TOOL_FINDERS,
                *excluded,
            ]

        # Check for exact match or wildcard pattern match
        for pattern in self._excluded_patterns_cache:
            if pattern.endswith("*"):
                if tool_name.startswith(pattern[:-1]):
                    return True
            elif pattern in (tool_name, tool_type):
                return True

        return False

    def _create_hook_instance(
        self, hook_config: Dict[str, Any]
    ) -> Optional[OutputHook]:
        """
        Create a hook instance based on configuration.

        This method creates hook instances and applies hook type-specific defaults
        from the configuration before initializing the hook.

        Args:
            hook_config (Dict[str, Any]): Hook configuration

        Returns
            Optional[OutputHook]: Created hook instance or None if type not supported
        """
        hook_type = hook_config.get("type", "SummarizationHook")

        # Apply hook type-specific defaults
        enhanced_config = self._apply_hook_type_defaults(hook_config)

        if hook_type == "SummarizationHook":
            if not getattr(self, "_llm_hooks_available", True) and not getattr(
                self, "_allow_unavailable_llm_hooks", False
            ):
                _logger.warning(
                    "Skipping summarization hook %s because no LLM API key is available",
                    enhanced_config.get("name", "unnamed_hook"),
                )
                return None
            return SummarizationHook(enhanced_config, self.tooluniverse)
        elif hook_type == "FileSaveHook":
            # Merge hook_config with the main config for FileSaveHook
            file_save_config = enhanced_config.copy()
            file_save_config.update(enhanced_config.get("hook_config", {}))
            return FileSaveHook(file_save_config)
        elif hook_type in {
            "FilteringHook",
            "FormattingHook",
            "ValidationHook",
            "LoggingHook",
        }:
            from .extended_hooks import HOOK_TYPE_REGISTRY

            hook_class = HOOK_TYPE_REGISTRY[hook_type]
            return hook_class(enhanced_config, self.tooluniverse)
        else:
            _logger.error("Unknown hook type: %s", hook_type)
            return None

    def _apply_hook_type_defaults(self, hook_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Apply hook type-specific default values to hook configuration.

        This method merges hook type defaults with individual hook configuration,
        ensuring that each hook type gets its appropriate default values.

        Args:
            hook_config (Dict[str, Any]): Original hook configuration

        Returns
            Dict[str, Any]: Enhanced configuration with defaults applied
        """
        hook_type = hook_config.get("type", "SummarizationHook")

        # Get hook type defaults from configuration
        hook_type_defaults = self.config.get("hook_type_defaults", {}).get(
            hook_type, {}
        )

        # Create enhanced configuration
        enhanced_config = copy.deepcopy(hook_config)

        # Apply defaults to hook_config if not already specified
        if "hook_config" not in enhanced_config:
            enhanced_config["hook_config"] = {}

        hook_config_section = enhanced_config["hook_config"]

        # Apply defaults for each hook type
        if hook_type == "SummarizationHook":
            defaults = {
                "composer_tool": "OutputSummarizationComposer",
                # Default chunk_size is intentionally large; chunk_size controls
                # chunking, not whether summarization is needed.
                "chunk_size": hook_type_defaults.get("default_chunk_size", 30000),
                "focus_areas": hook_type_defaults.get(
                    "default_focus_areas", "key_findings_and_results"
                ),
                "max_summary_length": hook_type_defaults.get(
                    "default_max_summary_length", 3000
                ),
            }
        # Removed unsupported hook types to avoid confusion
        elif hook_type == "FileSaveHook":
            defaults = {
                "temp_dir": hook_type_defaults.get("default_temp_dir", None),
                "file_prefix": hook_type_defaults.get(
                    "default_file_prefix", "tool_output"
                ),
                "include_metadata": hook_type_defaults.get(
                    "default_include_metadata", True
                ),
                "auto_cleanup": hook_type_defaults.get("default_auto_cleanup"),
                "cleanup_age_hours": hook_type_defaults.get(
                    "default_cleanup_age_hours", 168
                ),
            }
        else:
            defaults = {}

        # Apply defaults only if not already specified
        for key, default_value in defaults.items():
            if key not in hook_config_section:
                hook_config_section[key] = default_value

        return enhanced_config

    def _is_hook_applicable(
        self, hook: OutputHook, tool_name: str, context: Dict[str, Any]
    ) -> bool:
        """
        Check if a hook is applicable to the current tool.

        Args:
            hook (OutputHook): Hook instance to check
            tool_name (str): Name of the current tool
            context (Dict[str, Any]): Execution context

        Returns
            bool: True if hook is applicable, False otherwise
        """
        # Check tool-specific hooks
        if "tool_name" in hook.config:
            return hook.config["tool_name"] == tool_name

        # Check category-specific hooks
        if "category" in hook.config:
            return hook.config["category"] == context.get("category")

        # Global hooks apply to all tools
        return True


class FileSaveHook(OutputHook):
    """
    Hook that saves tool outputs to temporary files and returns file information.

    This hook saves the tool output to a temporary file and returns information
    about the file path, data format, and data structure instead of the original output.
    This is useful for handling large outputs or when you need to process outputs
    as files rather than in-memory data.

    Configuration options:
    - temp_dir: Directory to save temporary files (default: system temp). One that
      another user made in a folder like /tmp, in which everybody can replace files,
      or that cannot be written to is replaced by a new private directory, with a
      warning.
    - file_prefix: Prefix for generated filenames (default: 'tool_output')
    - include_metadata: Whether to include metadata in the response (default: True)
    - auto_cleanup: Whether to remove this hook's old files. Default (None): yes in
      the system temp directory, no in a temp_dir of your own. False: never.
    - cleanup_age_hours: Hours to keep a file for (default: 168, a week). The file's
      name carries them, so another process never removes it earlier. Zero or less:
      files are kept.
    """

    def __init__(self, config: Dict[str, Any]):
        """
        Initialize the FileSaveHook.

        Args:
            config (Dict[str, Any]): Hook configuration including:
                - name: Hook name
                - temp_dir: Directory for temporary files
                - file_prefix: Prefix for filenames
                - include_metadata: Include metadata flag
                - auto_cleanup: Auto cleanup flag
                - cleanup_age_hours: Cleanup age in hours
        """
        super().__init__(config)

        # Set default configuration
        self.temp_dir = config.get("temp_dir", None)
        self.file_prefix = config.get("file_prefix", "tool_output")
        self.include_metadata = config.get("include_metadata", True)
        self.auto_cleanup = config.get("auto_cleanup")
        if self.auto_cleanup is None:
            # Nobody else tidies up the system temp directory of a running
            # server; a directory the user chose is theirs to manage.
            self.auto_cleanup = not self.temp_dir
        self.cleanup_age_hours = config.get("cleanup_age_hours", 168)
        try:
            age = float(self.cleanup_age_hours)
        except (TypeError, ValueError):
            age = 0.0
        if 0.001 <= age < 1_000_000:
            self.cleanup_age_hours = age
        else:  # no usable age: keep the files
            self.auto_cleanup = False
        self._next_cleanup = 0.0  # time.monotonic() of the next look at old files

        # Import required modules
        import tempfile
        import os
        from datetime import datetime, timedelta, timezone

        self.tempfile = tempfile
        self.os = os
        self.datetime = datetime
        self.timedelta = timedelta
        self.timezone = timezone

        # Create temp directory if specified
        if self.temp_dir:
            self.temp_dir = self._usable_folder(self.temp_dir)

    def _usable_folder(self, folder: str) -> str:
        """``folder``, made if needed, or a new private one if it cannot be used.

        Raises if it cannot be made, which is a fault of the config, except in the
        home folder: a process can be without one, or with a read-only one.
        """
        in_home = str(folder).startswith("~")
        folder = self.os.path.expanduser(folder)
        try:
            self.os.makedirs(folder, mode=0o700, exist_ok=True)
            if taken := taken_by_another_user(folder):
                problem = f"{taken} belongs to another user, who could change the files"
            elif open_to_everybody(folder):
                problem = f"everybody can replace files in {open_to_everybody(folder)}"
            elif not self.os.access(folder, self.os.W_OK | self.os.X_OK):
                problem = "it cannot be written to"
            else:
                return folder
        except OSError as e:
            if not in_home:
                raise
            problem = str(e)
        private = self.tempfile.mkdtemp(prefix="tooluniverse-outputs-")
        _logger.warning(
            "Outputs are not saved in %s (%s) but in %s. Set temp_dir to a folder "
            "of your own.",
            folder,
            problem,
            private,
        )
        return private

    def process(
        self,
        result: Any,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Process the tool output by saving it to a temporary file.

        Args:
            result (Any): The tool output to process
            tool_name (str): Name of the tool that produced the output
            arguments (Dict[str, Any]): Arguments passed to the tool
            context (Dict[str, Any]): Execution context

        Returns
            Dict[str, Any]: Dictionary containing file information:
                - file_path: Path to the saved file
                - data_format: Format of the data (json, text, binary, etc.)
                - data_structure: Structure information about the data
                - file_size: Size of the file in bytes
                - created_at: Timestamp when file was created
                - file_kept_until: When the file may be removed (only if it will be)
                - metadata: Additional metadata (if include_metadata is True)
        """
        try:
            # Determine data format and structure
            data_format, data_structure = self._analyze_data(result)

            # Generate filename
            timestamp = self.datetime.now().strftime("%Y%m%d_%H%M%S")
            # The name tells every process that cleans up how long to keep the file
            kept = ""
            if self.auto_cleanup:
                hours = f"{self.cleanup_age_hours:.3f}".rstrip("0").rstrip(".")
                kept = f"_kept_{hours}h"
            # Two answers of one tool within a second must not share a file
            unique = uuid.uuid4().hex[:8]
            filename = f"{self.file_prefix}_{tool_name}_{unique}_{timestamp}{kept}.{data_format}"

            # A new file for its owner only: never an output of the same second, nor
            # a link that somebody put there
            if self.temp_dir:
                file_path = self.os.path.join(self.temp_dir, filename)
                file = self.os.open(
                    file_path,
                    self.os.O_CREAT | self.os.O_EXCL | self.os.O_WRONLY,
                    0o600,
                )
            else:
                # Use system temp directory
                file, file_path = self.tempfile.mkstemp(
                    suffix=f"_{filename}", prefix=self.file_prefix
                )

            # Write data to file
            self._write_data_to_file(result, file, data_format)

            # Get file size
            file_size = self.os.path.getsize(file_path)

            # Prepare response
            response = {
                "file_path": file_path,
                "data_format": data_format,
                "data_structure": data_structure,
                "file_size": file_size,
                "created_at": self.datetime.now().isoformat(),
                "tool_name": tool_name,
                "original_arguments": arguments,
            }

            if self.auto_cleanup:
                ends = self.datetime.now(self.timezone.utc) + self.timedelta(
                    hours=self.cleanup_age_hours
                )
                response["file_kept_until"] = ends.astimezone().isoformat(
                    timespec="minutes"
                )

            # Add metadata if requested
            if self.include_metadata:
                response["metadata"] = {
                    "hook_name": self.name,
                    "hook_type": "FileSaveHook",
                    "processing_time": self.datetime.now().isoformat(),
                    "context": context,
                }

            # Perform auto cleanup if enabled
            if self.auto_cleanup:
                self._cleanup_old_files()

            return response

        except Exception as e:
            # Return error information instead of failing
            return {
                "status": "error",
                "error": f"Failed to save output to file: {str(e)}",
                "original_output": str(result),
                "tool_name": tool_name,
                "hook_name": self.name,
            }

    def _analyze_data(self, data: Any) -> tuple[str, str]:
        """
        Analyze the data to determine its format and structure.

        Args:
            data (Any): The data to analyze

        Returns
            tuple[str, str]: (data_format, data_structure)
        """
        if isinstance(data, dict):
            return "json", f"dict with {len(data)} keys"
        elif isinstance(data, list):
            return "json", f"list with {len(data)} items"
        elif isinstance(data, str):
            if data.strip().startswith("{") or data.strip().startswith("["):
                return "json", "JSON string"
            else:
                return "txt", f"text with {len(data)} characters"
        elif isinstance(data, (int, float)):
            return "json", "numeric value"
        elif isinstance(data, bool):
            return "json", "boolean value"
        else:
            return "bin", f"binary data of type {type(data).__name__}"

    def _write_data_to_file(self, data: Any, file: int, data_format: str) -> None:
        """
        Write data to file in the appropriate format.

        Args:
            data (Any): The data to write
            file (int): Descriptor of the open file; it is closed
            data_format (str): Format of the data
        """
        if data_format == "json":
            with open(file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        elif data_format == "txt":
            with open(file, "w", encoding="utf-8") as f:
                f.write(str(data))
        else:
            # For binary or other formats, write as string
            with open(file, "w", encoding="utf-8") as f:
                f.write(str(data))

    def _cleanup_old_files(self) -> None:
        """
        Remove files of this hook that have reached the age in their own name.

        Files without an age in their name are kept, whoever wrote them. Links are
        neither removed nor followed. The directory is listed at most once an hour
        (more often when cleanup_age_hours is short), so nearly every call returns
        at once.
        """
        now = time.monotonic()
        if now < self._next_cleanup:
            return
        self._next_cleanup = now + min(3600.0, self.cleanup_age_hours * 360)

        try:
            name_with_age = re.compile(
                re.escape(self.file_prefix)
                + r".+_[0-9]{8}_[0-9]{6}_kept_([0-9]+(?:\.[0-9]+)?)h\.(?:json|txt|bin)"
            )
            # The system temp directory may hold files of other users' servers,
            # which root would be able to remove
            only_uid = (
                None if self.temp_dir else getattr(self.os, "geteuid", lambda: None)()
            )

            with self.os.scandir(self.temp_dir or self.tempfile.gettempdir()) as files:
                for entry in files:
                    match = name_with_age.fullmatch(entry.name)
                    if not match:
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if only_uid is not None and info.st_uid != only_uid:
                            continue
                        ends = info.st_mtime + float(match[1]) * 3600
                        if stat.S_ISREG(info.st_mode) and ends < time.time():
                            self.os.remove(entry.path)
                    except OSError as e:
                        # Already gone, or another user's file in a shared directory
                        _logger.debug("Could not remove %s: %s", entry.path, e)

        except Exception as e:
            # Log error but don't fail the hook
            _logger.warning("Failed to clean up old output files: %s", e)
