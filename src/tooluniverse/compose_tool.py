"""
ComposeTool - A tool that composes other tools using custom code logic.
Supports intelligent dependency management with automatic tool loading.
"""

import json
import copy
import traceback
import os
import importlib.util
import re
from datetime import datetime
from typing import Set
from .answer_status import with_success_status
from .base_tool import BaseTool, null_result_error
from .tool_registry import register_tool


@register_tool("ComposeTool")
class ComposeTool(BaseTool):
    """
    A flexible tool that can compose other tools using custom code logic.
    Supports both inline composition_code and external Python files.
    Features intelligent dependency management with automatic tool loading.
    """

    def __init__(self, tool_config, tooluniverse=None):
        """
        Initialize the ComposeTool.

        Args:
            tool_config (dict): Tool configuration containing composition code or file reference
            tooluniverse (ToolUniverse): Reference to the ToolUniverse instance
        """
        super().__init__(tool_config)
        self.tool_config = tool_config
        self.name = tool_config.get("name", "unnamed_compose_tool")
        self.tooluniverse = tooluniverse

        # Configuration for dependency handling
        self.auto_load_dependencies = tool_config.get("auto_load_dependencies", True)
        self.required_tools = tool_config.get(
            "required_tools", []
        )  # Explicitly specified dependencies
        self.fail_on_missing_tools = tool_config.get("fail_on_missing_tools", False)

        # Tools that could not be loaded during the current run(). Reset per run.
        self._missing_during_run = set()

        # Check if using external file or inline code
        self.composition_file = tool_config.get("composition_file")
        self.composition_function = tool_config.get("composition_function", "compose")

        if self.composition_file:
            # Load code from external file
            self.composition_code = self._load_code_from_file()
        else:
            # Use inline code (existing behavior)
            composition_code_raw = tool_config.get("composition_code", "")
            if isinstance(composition_code_raw, list):
                self.composition_code = "\n".join(composition_code_raw)
            else:
                self.composition_code = composition_code_raw

        # Extract tool dependencies from code
        self.discovered_dependencies = self._discover_tool_dependencies()

    def _discover_tool_dependencies(self):
        """
        Automatically discover tool dependencies from composition code.

        Returns
            set: Set of tool names that this composition calls
        """
        dependencies = set()

        if not self.composition_code:
            return dependencies

        # Look for call_tool patterns: call_tool('ToolName', ...)
        call_tool_pattern = r"call_tool\s*\(\s*['\"]([^'\"]+)['\"]"
        matches = re.findall(call_tool_pattern, self.composition_code)
        dependencies.update(matches)

        # Look for tooluniverse.run_one_function patterns
        run_function_pattern = r"tooluniverse\.run_one_function\s*\(\s*\{\s*['\"]name['\"]:\s*['\"]([^'\"]+)['\"]"
        matches = re.findall(run_function_pattern, self.composition_code)
        dependencies.update(matches)

        return dependencies

    def _is_available(self, tool_name):
        """
        Whether ``tool_name`` is registered, under its own name or the name it is
        registered under.

        With name shortening on (the MCP server enables it), a tool whose name is
        longer than MAX_TOOL_NAME_LENGTH is registered under its shortened form, so
        a composition that names the original would never find it in
        ``all_tool_dict`` -- and every miss triggers an auto-load.
        """
        universe = self.tooluniverse
        if (
            tool_name in universe.callable_functions
            or tool_name in universe.all_tool_dict
        ):
            return True
        resolve = getattr(universe, "_resolve_tool_name", None)
        if resolve is None:
            return False
        resolved = resolve(tool_name)
        return (
            resolved in universe.callable_functions
            or resolved in universe.all_tool_dict
        )

    def _get_tool_category_mapping(self):
        """
        Create a mapping from tool names to their categories.

        Returns
            dict: Mapping of tool names to category names
        """
        tool_to_category = {}

        if not self.tooluniverse:
            return tool_to_category

        # Check all tool files to build mapping
        for category, file_path in self.tooluniverse.tool_files.items():
            try:
                from .execute_function import read_json_list

                tools_in_category = read_json_list(file_path)
                for tool in tools_in_category:
                    tool_name = tool.get("name")
                    if tool_name:
                        tool_to_category[tool_name] = category
            except Exception as e:
                print(f"Warning: Could not read tool file {file_path}: {e}")

        return tool_to_category

    def _load_missing_dependencies(self, missing_tools: Set[str]):
        """
        Automatically load missing tool dependencies.

        Args:
            missing_tools (set): Set of missing tool names

        Returns
            tuple: (successfully_loaded, failed_to_load)
        """
        if not self.tooluniverse or not self.auto_load_dependencies:
            return set(), missing_tools

        tool_to_category = self._get_tool_category_mapping()
        categories_to_load = set()
        successfully_loaded = set()
        failed_to_load = set()

        # Determine which categories need to be loaded
        for tool_name in missing_tools:
            category = tool_to_category.get(tool_name)
            if category:
                categories_to_load.add(category)
            else:
                failed_to_load.add(tool_name)

        # Load the required categories
        for category in categories_to_load:
            try:
                print(
                    f"🔄 Auto-loading category '{category}' for ComposeTool '{self.name}'"
                )
                # load_tools() clears the registry by default when given no
                # include_tools, which would drop every tool already loaded --
                # including the MCP server's own execute_tool -- for the rest of
                # the session.
                self.tooluniverse.load_tools(tool_type=[category], clear_existing=False)

                # Check which tools from this category are now available
                for tool_name in missing_tools:
                    if self._is_available(tool_name):
                        successfully_loaded.add(tool_name)

            except Exception as e:
                print(f"❌ Failed to auto-load category '{category}': {e}")

        failed_to_load = missing_tools - successfully_loaded

        if successfully_loaded:
            print(
                f"✅ Successfully auto-loaded tools: {', '.join(successfully_loaded)}"
            )
        if failed_to_load:
            print(f"❌ Failed to load tools: {', '.join(failed_to_load)}")

        return successfully_loaded, failed_to_load

    def _load_code_from_file(self):
        """
        Load composition code from external Python file.

        Returns
            str: The composition code as a string
        """
        if not self.composition_file:
            return ""

        # Resolve file path relative to the tool configuration file
        current_dir = os.path.dirname(os.path.abspath(__file__))
        file_path = os.path.join(current_dir, "compose_scripts", self.composition_file)

        try:
            # Load the Python file as a module
            spec = importlib.util.spec_from_file_location("compose_module", file_path)
            compose_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(compose_module)

            # Get the composition function
            if hasattr(compose_module, self.composition_function):
                compose_func = getattr(compose_module, self.composition_function)
                # Extract the function code
                import inspect

                return inspect.getsource(compose_func)
            else:
                raise AttributeError(
                    f"Function '{self.composition_function}' not found in {self.composition_file}"
                )

        except Exception as e:
            print(f"Error loading composition file {self.composition_file}: {e}")
            return f"# Error loading file: {e}\nresult = {{'error': 'Failed to load composition code'}}"

    def run(self, arguments, stream_callback=None):
        """
        Execute the composed tool with custom code logic.

        Args:
            arguments (dict): Input arguments for the composition
            stream_callback (callable, optional): Callback function for streaming output

        Returns
            Any: Result from the composition execution
        """
        if not self.tooluniverse:
            return {
                "status": "error",
                "error": "ToolUniverse reference is required for ComposeTool",
            }

        if not self.composition_code:
            return {"status": "error", "error": "No composition code provided"}

        # Tools that could not be made available, so the degradation is visible in the
        # returned payload rather than only on stdout. Collected from the pre-flight
        # check below and, in _call_tool, from calls that actually missed -- dependency
        # discovery is a regex over literal names, so a tool invoked through a variable
        # is only ever seen at call time.
        self._missing_during_run = set()

        # Check for missing dependencies
        all_dependencies = self.discovered_dependencies.union(set(self.required_tools))
        missing_tools = set()

        for tool_name in all_dependencies:
            if not self._is_available(tool_name):
                missing_tools.add(tool_name)

        # Handle missing dependencies
        if missing_tools:
            if self.auto_load_dependencies:
                print(
                    f"🔍 ComposeTool '{self.name}' detected missing dependencies: {', '.join(missing_tools)}"
                )
                successfully_loaded, still_missing = self._load_missing_dependencies(
                    missing_tools
                )

                if still_missing:
                    if self.fail_on_missing_tools:
                        return {
                            "status": "error",
                            "error": f"Required tools not available: {', '.join(still_missing)}",
                            "missing_tools": list(still_missing),
                            "auto_loaded": list(successfully_loaded),
                        }
                    else:
                        self._missing_during_run.update(still_missing)
                        print(
                            f"⚠️  Continuing execution despite missing tools: {', '.join(still_missing)}"
                        )
            else:
                if self.fail_on_missing_tools:
                    return {
                        "status": "error",
                        "error": f"Required tools not available: {', '.join(missing_tools)}",
                        "missing_tools": list(missing_tools),
                        "auto_load_disabled": True,
                    }
                else:
                    self._missing_during_run.update(missing_tools)
                    print(
                        f"⚠️  ComposeTool '{self.name}' has missing dependencies but continuing: {', '.join(missing_tools)}"
                    )

        try:
            if self.composition_file:
                # Execute function from external file
                result = self._execute_from_file(arguments, stream_callback)
            else:
                # Execute inline code (existing behavior)
                result = self._execute_inline_code(arguments, stream_callback)

            return with_success_status(
                self._annotate_missing_tools(result, self._missing_during_run)
            )

        except Exception as e:
            error_msg = f"Error in ComposeTool '{self.name}': {str(e)}"
            traceback.print_exc()  # Print full stack trace
            print(f"\033[91m{error_msg}\033[0m")

            # A composition often raises *because* a dependency was unavailable, so
            # the recorded misses are most useful on this path.
            return self._annotate_missing_tools(
                {
                    "status": "error",
                    "error": error_msg,
                    "traceback": traceback.format_exc(),
                },
                self._missing_during_run,
            )

    @staticmethod
    def _annotate_missing_tools(result, missing_tools):
        """
        Record tools that could not be loaded onto the result payload.

        When ``fail_on_missing_tools`` is false the composition still runs, but the
        caller has no machine-readable way to tell a fully-sourced answer from a
        degraded one -- the warning only ever reached stdout. Uses the same
        ``missing_tools`` key the error payloads above already carry, so callers
        check one field on both paths.

        A non-dict result is wrapped rather than dropped: ``_call_tool`` returns a
        bare string exactly when a tool was unavailable, which is precisely the case
        this annotation exists to report.
        """
        if not missing_tools:
            return result
        if not isinstance(result, dict):
            result = {"result": result}
        result.setdefault("missing_tools", sorted(missing_tools))
        return result

    def _emit_stream_chunk(self, chunk, stream_callback):
        """
        Emit a stream chunk if callback is provided.

        Args:
            chunk (str): The chunk to emit
            stream_callback (callable, optional): Callback function for streaming output
        """
        if stream_callback and chunk:
            try:
                stream_callback(chunk)
            except Exception as e:
                print(f"Error in stream callback: {e}")

    def _create_event_emitter(self, stream_callback):
        """
        Create an event emitter function for the compose script.

        Args:
            stream_callback (callable, optional): Callback function for streaming output

        Returns
            callable: Event emitter function
        """

        def emit_event(event_type, data=None):
            """Emit an event via stream callback"""
            if stream_callback:
                event = {
                    "type": event_type,
                    "timestamp": datetime.now().isoformat(),
                    "data": data or {},
                }
                self._emit_stream_chunk(json.dumps(event), stream_callback)

        return emit_event

    def _execute_from_file(self, arguments, stream_callback=None):
        """
        Execute composition code from external file.

        Args:
            arguments (dict): Input arguments
            stream_callback (callable, optional): Callback function for streaming output

        Returns
            Any: Result from the composition execution
        """
        # Resolve file path
        current_dir = os.path.dirname(os.path.abspath(__file__))
        file_path = os.path.join(current_dir, "compose_scripts", self.composition_file)

        # Load the Python file as a module
        spec = importlib.util.spec_from_file_location("compose_module", file_path)
        compose_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(compose_module)

        # Get the composition function
        compose_func = getattr(compose_module, self.composition_function)

        # Import memory manager
        from .memory_manager import memory_manager

        # Execute the function with backward-compatible parameters
        import inspect

        sig = inspect.signature(compose_func)
        params = list(sig.parameters.keys())

        # Build arguments based on function signature
        call_args = {
            "arguments": arguments,
            "tooluniverse": self.tooluniverse,
            "call_tool": self._call_tool,
        }

        # Add optional parameters if the function accepts them
        if "stream_callback" in params:
            call_args["stream_callback"] = stream_callback
        if "emit_event" in params:
            call_args["emit_event"] = self._create_event_emitter(stream_callback)
        if "memory_manager" in params:
            call_args["memory_manager"] = memory_manager

        # Call with only the parameters the function expects
        return compose_func(**{k: v for k, v in call_args.items() if k in params})

    def _execute_inline_code(self, arguments, stream_callback=None):
        """
        Execute inline composition code (existing behavior).

        Args:
            arguments (dict): Input arguments
            stream_callback (callable, optional): Callback function for streaming output

        Returns
            Any: Result from the composition execution
        """
        # Initialize execution context
        context = {
            "arguments": arguments,
            "tooluniverse": self.tooluniverse,
            "call_tool": self._call_tool,
            "json": json,
            "copy": copy,
            "result": None,  # The code should set this variable
        }

        # Execute the composition code
        exec_globals = {"__builtins__": __builtins__, **context}

        exec(self.composition_code, exec_globals)

        # Return the result variable set by the code
        return exec_globals.get(
            "result", {"error": "No result variable set in composition code"}
        )

    def _call_tool(self, tool_name, arguments):
        """
        Helper function to call other tools from within composition code.

        Args:
            tool_name (str): Name of the tool to call
            arguments (dict): Arguments to pass to the tool

        Returns
            Any: Result from the tool execution
        """
        if not self._is_available(tool_name):
            if self.auto_load_dependencies:
                # A name this run already failed to load fails again: looking for
                # it reads every tool file and reloads its category, which a
                # composition that calls it in a loop would repeat each time.
                # _is_available() came first, so a tool that has been loaded
                # since then is still used.
                if tool_name in self._missing_during_run:
                    print(f"❌ Failed to load tools: {tool_name}")
                    return f"Invalid function call: Function name {tool_name} not found in loaded tools."

                # Try to load the tool
                missing_tools = {tool_name}
                successfully_loaded, still_missing = self._load_missing_dependencies(
                    missing_tools
                )

                if (
                    tool_name in still_missing
                    and tool_name not in self.tooluniverse.all_tool_dict
                ):
                    self._missing_during_run.add(tool_name)
                    return f"Invalid function call: Function name {tool_name} not found in loaded tools."
            else:
                self._missing_during_run.add(tool_name)
                return f"Invalid function call: Function name {tool_name} not found in loaded tools."

        function_call = {"name": tool_name, "arguments": arguments}

        result = self.tooluniverse.run_one_function(function_call)

        # Fix-47-4: composition scripts reach tools through here rather than
        # through ExecuteToolTool, so this is a second, independent way for a
        # `None` to reach a caller as `{"result": None}`. Same invariant, same
        # wording -- see null_result_error.
        if result is None:
            return null_result_error(tool_name)

        # Ensure consistent result format for backward compatibility
        if isinstance(result, str):
            # If result is a string, it might be an error message or JSON string
            try:
                import json

                parsed_result = json.loads(result)
                if isinstance(parsed_result, dict):
                    return parsed_result
                else:
                    return {"result": parsed_result}
            except (json.JSONDecodeError, TypeError):
                # If it's not JSON, treat as normal string result
                return {"result": result}
        elif isinstance(result, dict):
            return result
        else:
            # For other types, wrap in a standard format
            return {"result": result}
