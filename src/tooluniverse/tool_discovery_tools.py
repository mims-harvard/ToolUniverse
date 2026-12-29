"""
Tool Discovery Tools - Standard ToolUniverse tools for discovering and
exploring available tools.

These tools provide efficient ways to discover, list, and explore tools
while minimizing context window usage through progressive disclosure.

Key Features:

- Progressive disclosure: Start with minimal info (names), get details
  when needed
- Agent-friendly: Simple text search (no regex required), natural
  language task discovery
- Workflow-oriented: Tools guide agent through discovery process
- Reduced tool calls: Combined search+detail tools minimize overhead

Tool Categories:

1. Listing Tools: ``list_tools`` (unified tool with multiple modes)

   - Use for initial exploration and overview
   - Modes: names, basic, categories, by_category, summary, custom

2. Search Tools: ``grep_tools``, ``find_tools``

   - Use for finding relevant tools

3. Definition Tools: ``get_tool_info``

   - Use for getting detailed information about specific tools
   - Supports description or full definition, single or batch

Recommended Workflow:

1. Use ``find_tools`` (natural language); its reply holds each tool's inputs
2. Execute a tool directly using ``execute_tool``

Use ``get_tool_info`` only for a name that came from ``list_tools`` or
``grep_tools``, or when the shape of the answer is needed.
"""

import json
import re
from .answer_status import with_success_status
from .base_tool import BaseTool, null_result_error, undeclared_arguments
from .tool_record import is_filled, peek
from .tool_registry import register_tool


def _pagination_fault(limit, offset):
    """Refuse a negative ``limit`` or ``offset``, which read as "give me more".

    The page is cut with ``rows[offset : offset + limit]``, so ``limit=-5``
    asked Python for everything *except* the last five: ``grep_tools`` answered
    a request for five rows with 284, and ``list_tools`` answered one for three
    with 2943. A negative ``offset`` walks backwards from the end and reports a
    negative ``next_offset`` that cannot be paged with. Neither is a page, so
    neither is silently reinterpreted: the schemas declare ``minimum: 0`` and
    the three entry points refuse the same value.
    """
    for name, value in (("limit", limit), ("offset", offset)):
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if value < 0:
            return {
                "status": "error",
                "error": (
                    f"{name} must be 0 or greater, got {value}. A negative "
                    f"{name} is not a smaller page: it would return every row "
                    f"but the last {abs(value)}."
                ),
            }
    return None


def _unknown_categories(categories, tooluniverse):
    """The requested category names no loaded tool carries, with a suggestion.

    A filter on a name that does not exist answered `{"total_matches": 0,
    "status": "success"}` and said nothing else, which reads as "no such tool"
    rather than "no such category": `categories=["UniProt"]` found nothing
    where `["uniprot"]` finds 40, and the caller had no way to see the
    difference. The names are case-sensitive and `list_tools(mode="categories")`
    is the only place they are written down.
    """
    if not categories or not isinstance(categories, (list, tuple, set)):
        return [], {}
    known = set(getattr(tooluniverse, "tool_category_dicts", None) or {})
    for name, tool in (getattr(tooluniverse, "all_tool_dict", None) or {}).items():
        category = tool.get("category") if isinstance(tool, dict) else None
        if category:
            known.add(category)
    folded = {name.casefold(): name for name in known}
    unknown = [
        name for name in categories if isinstance(name, str) and name not in known
    ]
    hints = {
        name: folded[name.casefold()] for name in unknown if name.casefold() in folded
    }
    return unknown, hints


def _category_note(categories, tooluniverse):
    """A sentence naming the categories that do not exist, or None."""
    unknown, hints = _unknown_categories(categories, tooluniverse)
    if not unknown:
        return None
    note = (
        f"No loaded tool is in the categor{'y' if len(unknown) == 1 else 'ies'} "
        f"{', '.join(repr(name) for name in unknown)}"
        + (
            ", so that filter removed everything"
            if len(unknown) == len(categories)
            else ", so part of that filter matched nothing"
        )
        + ". Category names are case-sensitive; "
        "list_tools(mode='categories') lists them."
    )
    if hints:
        note += (
            " Did you mean "
            + ", ".join(f"{wrong!r} -> {right!r}" for wrong, right in hints.items())
            + "?"
        )
    return note


def _get_tool_category(tool, tool_name, tooluniverse):
    """
    Get the category for a tool, looking it up from tool_category_dicts if not in tool config.

    Args:
        tool: Tool configuration dict
        tool_name: Name of the tool
        tooluniverse: ToolUniverse instance with tool_category_dicts

    Returns:
        str: Category name, or "unknown" if not found
    """
    # First check if category is in tool config
    if isinstance(tool, dict) and "category" in tool:
        category = tool.get("category")
        if category and category != "unknown":
            return category

    # If not found, look up in tool_category_dicts
    if tooluniverse and hasattr(tooluniverse, "tool_category_dicts"):
        for cat_name, tools_in_cat in tooluniverse.tool_category_dicts.items():
            # tools_in_cat can be a list of tool dicts or tool names
            if isinstance(tools_in_cat, list):
                for item in tools_in_cat:
                    if isinstance(item, dict):
                        if item.get("name") == tool_name:
                            return cat_name
                    elif isinstance(item, str):
                        if item == tool_name:
                            return cat_name

    return "unknown"


@register_tool("GrepTools")
class GrepToolsTool(BaseTool):
    """Native grep-like pattern search for tools (simple regex, independent
    from Tool_Finder_Keyword)."""

    def __init__(self, tool_config, tooluniverse=None):
        super().__init__(tool_config)
        self.tooluniverse = tooluniverse

    def run(self, arguments):
        """
        Search tools using simple text matching or regex pattern matching.

        Args:
            arguments (dict): Dictionary containing:

                - pattern (str): Search pattern (text or regex)
                - field (str, optional): Field to search in: "name",
                  "description", "type", "category" (default: "name")
                - search_mode (str, optional): "text" for simple text
                  matching or "regex" for regex (default: "text")
                - categories (list, optional): Optional category filter

        Returns:
            dict: Dictionary with matching tools (name + description)
        """
        if not self.tooluniverse or not hasattr(self.tooluniverse, "all_tool_dict"):
            return {"status": "error", "error": "ToolUniverse not available"}

        pattern = arguments.get("pattern", "")
        field = arguments.get("field", "name")
        # 'text' or 'regex'
        search_mode = arguments.get("search_mode", "text")
        limit = arguments.get("limit", 100)
        offset = arguments.get("offset", 0)
        categories = arguments.get("categories")

        if not pattern:
            return {"status": "error", "error": "pattern parameter is required"}

        fault = _pagination_fault(limit, offset)
        if fault:
            return fault

        category_note = _category_note(categories, self.tooluniverse)

        matching_tools = []
        for tool_name, tool in self.tooluniverse.all_tool_dict.items():
            # Filter by categories if provided
            if categories:
                tool_category = _get_tool_category(tool, tool_name, self.tooluniverse)
                if tool_category not in categories:
                    continue

            # Search in specified field
            search_text = ""
            if field == "name":
                # 96 of the shipped tools have a registered name longer than
                # MAX_TOOL_NAME_LENGTH and are keyed here by an abbreviated
                # form with the middle segments clipped. Their documented name
                # is the full one, so searching only ``name`` returned nothing
                # for the spelling users actually have in front of them, while
                # ``execute_tool`` accepted it. Search both spellings.
                search_text = tool.get("name", "")
                original = tool.get("original_name", "")
                if original and original != search_text:
                    search_text = f"{search_text} {original}"
            elif field == "description":
                search_text = tool.get("description", "")
            elif field == "type":
                search_text = tool.get("type", "")
            elif field == "category":
                search_text = _get_tool_category(tool, tool_name, self.tooluniverse)

            # Perform search based on mode
            if search_text:
                matched = False
                if search_mode == "text":
                    # Simple case-insensitive text matching
                    matched = pattern.lower() in search_text.lower()
                elif search_mode == "regex":
                    # Regex pattern matching — case-sensitive by default
                    try:
                        regex = re.compile(pattern)
                        matched = regex.search(search_text)
                    except re.error as e:
                        return {
                            "status": "error",
                            "error": f"Invalid regex pattern: {str(e)}",
                        }
                else:
                    return {
                        "status": "error",
                        "error": (
                            f"Invalid search_mode: {search_mode}. "
                            "Must be 'text' or 'regex'"
                        ),
                    }

                if matched:
                    # tool_name is already shortened (primary identifier)
                    matching_tools.append(
                        {
                            "name": tool_name,
                            "category": _get_tool_category(
                                tool, tool_name, self.tooluniverse
                            ),
                            "type": tool.get("type", "Unknown"),
                            "description": tool.get("description", ""),
                        }
                    )

        # Apply pagination
        total_matches = len(matching_tools)
        if offset > 0 or limit is not None:
            matching_tools = (
                matching_tools[offset : offset + limit]
                if limit is not None
                else matching_tools[offset:]
            )

        has_more = (
            total_matches > 0
            if limit == 0
            else (limit is not None and (offset + len(matching_tools)) < total_matches)
        )
        result = {
            "total_matches": total_matches,
            "limit": limit,
            "offset": offset,
            # Feature-R18A-10: limit=0 is a count-probe; has_more should reflect whether
            # there ARE more results (consistent with find_tools behavior).
            # has_more: true at limit=0 correctly signals "there is data if you raise limit".
            "has_more": has_more,
            # Feature-R19A-02: include next_offset so pipelines don't have to recompute
            # offset+len(tools). Feature-23A-02: when limit=0 (count probe) and has_more=True,
            # set next_offset=0 so callers can pass it directly as --offset.
            "next_offset": (offset + len(matching_tools))
            if (has_more and limit != 0)
            else (0 if has_more else None),
            "pattern": pattern,
            "field": field,
            "search_mode": search_mode,
            "tools": matching_tools,
        }
        # Fix-R13D-1: a tool with unmet required_api_keys is dropped from
        # all_tool_dict entirely, so e.g. `tu grep uspto` returned 0 matches
        # with no hint that USPTO tools exist but are gated -- confirmed
        # live this makes a real tool look nonexistent to the documented
        # "grep -> info -> run" discovery workflow. Only attempt this
        # name-substring fallback (matches what a plain-text `field=name`
        # search would have found) when the normal search truly found
        # nothing, to keep the common case unaffected.
        if total_matches == 0 and field == "name" and search_mode == "text":
            excluded = getattr(self.tooluniverse, "_excluded_api_key_tools", {})
            gated_matches = sorted(
                name for name in excluded if pattern.lower() in name.lower()
            )
            if gated_matches:
                result["gated_matches"] = [
                    {"name": name, "missing_api_keys": excluded[name]}
                    for name in gated_matches
                ]
        if category_note:
            result["categories_not_found"] = category_note
        return with_success_status(result)


@register_tool("ListTools")
class ListToolsTool(BaseTool):
    """Unified tool listing with multiple modes.

    Note: Defaults to mode='names' to avoid huge outputs when many tools are loaded.
    For getting tool descriptions or detailed information, use the 'get_tool_info' tool instead
    (supports single or batch queries), as modes like 'basic'/'summary' can return
    very large payloads.
    """

    def __init__(self, tool_config, tooluniverse=None):
        super().__init__(tool_config)
        self.tooluniverse = tooluniverse

    def run(self, arguments):
        """Every mode's listing, with the ``status`` a caller reads.

        Nine of the eleven returns below build a listing and none carried one,
        while the same method's refusals all did. A category the catalogue does
        not hold is named here for the same reason: every mode cut everything
        away and said only "0".
        """
        listing = with_success_status(self._list(arguments))
        if isinstance(listing, dict) and listing.get("status") != "error":
            note = _category_note(arguments.get("categories"), self.tooluniverse)
            if note:
                listing["categories_not_found"] = note
        return listing

    def _list(self, arguments):
        """
        List tools with configurable output format via mode parameter.

        Args:
            arguments (dict): Dictionary containing:

                - mode (str, optional, default="names"): Output mode
                  - "names": Return only tool names (default, recommended for large tool sets)
                  - "basic": Return name + description (warning: can return very large payloads)
                  - "categories": Return category statistics
                  - "by_category": Return tools grouped by category
                  - "summary": Return name + description + type + has_parameters
                    (warning: can return very large payloads)
                  - "custom": Return user-specified fields
                Note: For getting tool descriptions, use 'get_tool_info' tool instead of
                'basic'/'summary' modes to avoid large payloads.
                - categories (list, optional): Filter by categories
                - fields (list, required for mode="custom"): Fields to include
                - group_by_category (bool, optional): Group by category
                  (mode="names"|"basic"|"summary")
                - brief (bool, optional): Truncate description
                  (mode="basic"|"summary")

        Returns:
            dict: Dictionary with tools in requested format
        """
        if not self.tooluniverse or not hasattr(self.tooluniverse, "all_tool_dict"):
            return {"status": "error", "error": "ToolUniverse not available"}

        mode = arguments.get("mode")
        if not mode:
            mode = "names"

        valid_modes = [
            "names",
            "basic",
            "categories",
            "by_category",
            "summary",
            "custom",
        ]
        if mode not in valid_modes:
            return {
                "status": "error",
                "error": (
                    f"Invalid mode: {mode}. Must be one of: {', '.join(valid_modes)}"
                ),
            }

        categories = arguments.get("categories")
        group_by_category = arguments.get("group_by_category", False)
        brief = arguments.get("brief", False)
        limit = arguments.get("limit")
        offset = arguments.get("offset", 0)

        fault = _pagination_fault(limit, offset)
        if fault:
            return fault

        # Get all tools and filter by categories if provided
        tools = list(self.tooluniverse.all_tool_dict.items())  # Get (name, tool) pairs
        if categories:
            tools = [
                (tool_name, tool)
                for tool_name, tool in tools
                if _get_tool_category(tool, tool_name, self.tooluniverse) in categories
            ]

        try:
            if mode == "names":
                # Return only tool names (use shortened/exposed names for MCP compatibility)
                tool_names = []
                for tool_name, tool in tools:
                    if tool_name:
                        # tool_name is already shortened (primary identifier)
                        tool_names.append(tool_name)

                if group_by_category:
                    # Group by category
                    tools_by_category = {}
                    for tool_name, tool in tools:
                        if tool_name:
                            # tool_name is already shortened (primary identifier)
                            category = _get_tool_category(
                                tool, tool_name, self.tooluniverse
                            )
                            if category not in tools_by_category:
                                tools_by_category[category] = []
                            tools_by_category[category].append(tool_name)

                    # Feature-R10A-02: capture true total BEFORE per-category pagination
                    true_total = sum(len(names) for names in tools_by_category.values())
                    # Feature-22A-07: has_more is True when limit truncates at least one category.
                    _by_cat_has_more = limit is not None and any(
                        len(names) > offset + limit
                        for names in tools_by_category.values()
                    )

                    # Apply pagination to each category if needed
                    if limit is not None or offset > 0:
                        paginated_by_category = {}
                        for cat, names in tools_by_category.items():
                            if offset > 0 or limit is not None:
                                paginated_by_category[cat] = (
                                    names[offset : offset + limit]
                                    if limit is not None
                                    else names[offset:]
                                )
                            else:
                                paginated_by_category[cat] = names
                        tools_by_category = paginated_by_category

                    return {
                        "tools_by_category": tools_by_category,
                        "total_tools": true_total,
                        "limit": limit,
                        "offset": offset,
                        "has_more": _by_cat_has_more,
                    }
                else:
                    # Apply pagination
                    total_count = len(tool_names)
                    if offset > 0 or limit is not None:
                        tool_names = (
                            tool_names[offset : offset + limit]
                            if limit is not None
                            else tool_names[offset:]
                        )

                    # Simple list of names
                    _has_more_names = (
                        total_count > offset
                        if limit == 0
                        else (
                            limit is not None
                            and (offset + len(tool_names)) < total_count
                        )
                    )
                    return {
                        "total_tools": total_count,
                        "limit": limit,
                        "offset": offset,
                        # Feature-R19B-05: limit=0 is a count-probe; has_more should reflect
                        # whether data exists (consistent with grep/find behavior).
                        "has_more": _has_more_names,
                        # Feature-R19A-02: include next_offset for pipeline convenience.
                        # Feature-23A-02: when limit=0 (count probe) and has_more=True,
                        # set next_offset=0 so callers can pass it as --offset.
                        "next_offset": (offset + len(tool_names))
                        if (_has_more_names and limit != 0)
                        else (0 if _has_more_names else None),
                        "tools": tool_names,
                    }

            elif mode == "basic":
                # Return name + description
                tools_info = []
                for tool_name, tool in tools:
                    if tool_name:
                        # Use exposed name from tool config (already shortened during loading)
                        # tool_name is already shortened (primary identifier)
                        description = tool.get("description", "")
                        if brief and len(description) > 100:
                            # Truncate to first sentence or 100 chars
                            sentence_end = description.find(". ")
                            if sentence_end > 0 and sentence_end <= 100:
                                description = description[: sentence_end + 1]
                            else:
                                description = description[:100] + "..."

                        tool_info = {"name": tool_name, "description": description}
                        tools_info.append(tool_info)

                if group_by_category:
                    # Group by category
                    tools_by_category = {}
                    for tool_info in tools_info:
                        tool_name = tool_info["name"]
                        tool = self.tooluniverse.all_tool_dict.get(tool_name)
                        if tool:
                            category = _get_tool_category(
                                tool, tool_name, self.tooluniverse
                            )
                            if category not in tools_by_category:
                                tools_by_category[category] = []
                            tools_by_category[category].append(tool_info)

                    # Feature-R10A-02: capture true total BEFORE per-category pagination
                    true_total = sum(len(infos) for infos in tools_by_category.values())
                    # Feature-22A-07: reflect per-category truncation in has_more.
                    _by_cat_has_more = limit is not None and any(
                        len(infos) > offset + limit
                        for infos in tools_by_category.values()
                    )

                    # Apply pagination to each category if needed
                    if limit is not None or offset > 0:
                        paginated_by_category = {}
                        for cat, infos in tools_by_category.items():
                            if offset > 0 or limit is not None:
                                paginated_by_category[cat] = (
                                    infos[offset : offset + limit]
                                    if limit is not None
                                    else infos[offset:]
                                )
                            else:
                                paginated_by_category[cat] = infos
                        tools_by_category = paginated_by_category

                    return {
                        "tools_by_category": tools_by_category,
                        "total_tools": true_total,
                        "limit": limit,
                        "offset": offset,
                        "has_more": _by_cat_has_more,
                    }
                else:
                    # Apply pagination
                    total_count = len(tools_info)
                    if offset > 0 or limit is not None:
                        tools_info = (
                            tools_info[offset : offset + limit]
                            if limit is not None
                            else tools_info[offset:]
                        )

                    _has_more_basic = (
                        total_count > offset
                        if limit == 0
                        else (
                            limit is not None
                            and (offset + len(tools_info)) < total_count
                        )
                    )
                    return {
                        "total_tools": total_count,
                        "limit": limit,
                        "offset": offset,
                        "has_more": _has_more_basic,
                        # R21A-03: next_offset for pipeline convenience (None at limit=0)
                        "next_offset": (offset + len(tools_info))
                        if (_has_more_basic and limit != 0)
                        else None,
                        "tools": tools_info,
                    }

            elif mode == "categories":
                # Return category statistics
                category_counts = {}
                for tool_name, tool in tools:
                    category = _get_tool_category(tool, tool_name, self.tooluniverse)
                    category_counts[category] = category_counts.get(category, 0) + 1
                # Feature-R12A-09/R12B-04: include summary metadata for machine consumers
                return {
                    "total_categories": len(category_counts),
                    "total_tools": sum(category_counts.values()),
                    "categories": category_counts,
                }

            elif mode == "by_category":
                # Return tools grouped by category (names only)
                tools_by_category = {}
                for tool_name, tool in tools:
                    if tool_name:
                        category = _get_tool_category(
                            tool, tool_name, self.tooluniverse
                        )
                        if category not in tools_by_category:
                            tools_by_category[category] = []
                        tools_by_category[category].append(tool_name)

                # Feature-R10A-02: capture true total BEFORE per-category pagination
                true_total = sum(len(names) for names in tools_by_category.values())
                # Feature-22A-07: has_more is True when limit truncates at least one category.
                _by_cat_has_more = limit is not None and any(
                    len(names) > offset + limit for names in tools_by_category.values()
                )

                # Apply pagination to each category if needed
                if limit is not None or offset > 0:
                    paginated_by_category = {}
                    for cat, names in tools_by_category.items():
                        if offset > 0 or limit is not None:
                            paginated_by_category[cat] = (
                                names[offset : offset + limit]
                                if limit is not None
                                else names[offset:]
                            )
                        else:
                            paginated_by_category[cat] = names
                    tools_by_category = paginated_by_category

                return {
                    "tools_by_category": tools_by_category,
                    "total_tools": true_total,
                    # Feature-R12A-02: clarify that limit/offset apply per-category
                    "per_category_limit": limit,
                    "per_category_offset": offset,
                    "limit": limit,
                    "offset": offset,
                    "has_more": _by_cat_has_more,
                }

            elif mode == "summary":
                # Return name + description + type + has_parameters
                tools_info = []
                for tool_name, tool in tools:
                    if tool_name:
                        # tool_name is already shortened (primary identifier)
                        description = tool.get("description", "")
                        if brief and len(description) > 100:
                            sentence_end = description.find(". ")
                            if sentence_end > 0 and sentence_end <= 100:
                                description = description[: sentence_end + 1]
                            else:
                                description = description[:100] + "..."

                        tool_info = {
                            "name": tool_name,
                            "description": description,
                            "type": tool.get("type", "Unknown"),
                            "has_parameters": is_filled(tool, "parameter"),
                        }
                        tools_info.append(tool_info)

                if group_by_category:
                    # Group by category
                    tools_by_category = {}
                    for tool_info in tools_info:
                        tool_name = tool_info["name"]
                        tool = self.tooluniverse.all_tool_dict.get(tool_name)
                        if tool:
                            category = _get_tool_category(
                                tool, tool_name, self.tooluniverse
                            )
                            if category not in tools_by_category:
                                tools_by_category[category] = []
                            tools_by_category[category].append(tool_info)

                    # Feature-R10A-02: capture true total BEFORE per-category pagination
                    true_total = sum(len(infos) for infos in tools_by_category.values())
                    # Feature-22A-07: reflect per-category truncation in has_more.
                    _by_cat_has_more = limit is not None and any(
                        len(infos) > offset + limit
                        for infos in tools_by_category.values()
                    )

                    # Apply pagination to each category if needed
                    if limit is not None or offset > 0:
                        paginated_by_category = {}
                        for cat, infos in tools_by_category.items():
                            if offset > 0 or limit is not None:
                                paginated_by_category[cat] = (
                                    infos[offset : offset + limit]
                                    if limit is not None
                                    else infos[offset:]
                                )
                            else:
                                paginated_by_category[cat] = infos
                        tools_by_category = paginated_by_category

                    return {
                        "tools_by_category": tools_by_category,
                        "total_tools": true_total,
                        "limit": limit,
                        "offset": offset,
                        "has_more": _by_cat_has_more,
                    }
                else:
                    # Apply pagination
                    total_count = len(tools_info)
                    if offset > 0 or limit is not None:
                        tools_info = (
                            tools_info[offset : offset + limit]
                            if limit is not None
                            else tools_info[offset:]
                        )

                    _has_more_summary = (
                        total_count > offset
                        if limit == 0
                        else (
                            limit is not None
                            and (offset + len(tools_info)) < total_count
                        )
                    )
                    return {
                        "total_tools": total_count,
                        "limit": limit,
                        "offset": offset,
                        "has_more": _has_more_summary,
                        # R21A-03: next_offset for pipeline convenience (None at limit=0)
                        "next_offset": (offset + len(tools_info))
                        if (_has_more_summary and limit != 0)
                        else None,
                        "tools": tools_info,
                    }

            elif mode == "custom":
                # Return user-specified fields
                fields = arguments.get("fields", [])
                # Feature-R12A-01: normalize comma-separated strings like "name,type" → ["name", "type"]
                if isinstance(fields, str):
                    fields = [f.strip() for f in fields.split(",") if f.strip()]
                elif isinstance(fields, list):
                    normalized = []
                    for f in fields:
                        if isinstance(f, str) and "," in f:
                            normalized.extend(
                                p.strip() for p in f.split(",") if p.strip()
                            )
                        elif isinstance(f, str) and f.strip():
                            normalized.append(f.strip())
                    fields = normalized
                if not fields:
                    return {
                        "status": "error",
                        "error": ("fields parameter is required for mode='custom'"),
                    }

                tools = [(name, tool) for name, tool in tools if name]
                # Feature-22A-09: fields that no tool has are unknown
                _unknown_fields = [
                    field
                    for field in dict.fromkeys(fields)
                    if field != "category"
                    and not any(field in tool for _, tool in tools)
                ]

                # Apply pagination
                total_count = len(tools)
                if offset > 0 or limit is not None:
                    tools = (
                        tools[offset : offset + limit]
                        if limit is not None
                        else tools[offset:]
                    )

                tools_info = []
                for tool_name, tool in tools:
                    tool_info = {}
                    for field in fields:
                        if field == "category":
                            # Special handling for category field
                            tool_info[field] = _get_tool_category(
                                tool, tool_name, self.tooluniverse
                            )
                        elif field in tool:
                            tool_info[field] = peek(tool, field)
                    tools_info.append(tool_info)

                _has_more_custom = (
                    total_count > offset
                    if limit == 0
                    else (
                        limit is not None and (offset + len(tools_info)) < total_count
                    )
                )
                return {
                    "total_tools": total_count,
                    "limit": limit,
                    "offset": offset,
                    "has_more": _has_more_custom,
                    # R21A-03: next_offset for pipeline convenience (None at limit=0)
                    "next_offset": (offset + len(tools_info))
                    if (_has_more_custom and limit != 0)
                    else None,
                    "tools": tools_info,
                    # Feature-22A-09: fields that matched no tool attribute at all
                    "unknown_fields": _unknown_fields if _unknown_fields else None,
                }

        except Exception as e:
            error_msg = f"Error listing tools: {str(e)}"
            self.logger.error(error_msg, exc_info=True)
            return {
                "status": "error",
                "error": error_msg,
                "error_type": type(e).__name__,
            }


def _without_server_details(tool):
    """Copy a tool definition without what a caller cannot use.

    ``source_file`` is the absolute path of a file on this server and can hold a user's name.
    ``original_name`` is kept where it says something: for the tools with a shortened name.
    """
    return {
        key: value
        for key, value in tool.items()
        if key != "source_file"
        and not (key == "original_name" and value == tool.get("name"))
    }


@register_tool("GetToolInfo")
class GetToolInfoTool(BaseTool):
    """Get tool information with configurable detail level. Supports single or batch tool queries."""

    def __init__(self, tool_config, tooluniverse=None):
        super().__init__(tool_config)
        self.tooluniverse = tooluniverse

    def _registered_name(self, name: str) -> str:
        """Return the key a tool is registered under, for either spelling.

        96 shipped tools have a registered name longer than
        ``MAX_TOOL_NAME_LENGTH``. The MCP layer keys those by an abbreviated
        form, with the middle segments clipped, while their documentation, the
        website and the Python SDK all use the full name. ``execute_tool``
        resolves both spellings, so this tool reporting "not found" for a name
        the runner accepts was a contradiction users hit by pasting a
        documented name. Falls back to the input when nothing resolves, so a
        genuinely unknown name still reports not found.
        """
        tu = self.tooluniverse
        if not tu or name in getattr(tu, "all_tool_dict", {}):
            return name
        resolver = getattr(tu, "_resolve_tool_name", None)
        if resolver is None:
            return name
        try:
            resolved = resolver(name)
        except Exception:  # noqa: BLE001 - resolution is best effort
            return name
        return resolved if resolved in tu.all_tool_dict else name

    def _not_found_error(self, tool_name: str) -> str:
        """Fix-R13D-1: a tool with unmet required_api_keys is dropped from
        all_tool_dict entirely during loading, so this previously reported a
        flat "not found" -- indistinguishable from a genuinely nonexistent
        tool name and misleading the "grep/info -> run" discovery workflow,
        since `tu run` on the exact same tool already gives an actionable
        "requires API key(s) not set" message via _excluded_api_key_tools
        (confirmed live: this contradicted `tu run`'s own error for the same
        tool name). Mirror that message here instead of a bare "not found".
        """
        missing_keys = getattr(self.tooluniverse, "_excluded_api_key_tools", {}).get(
            tool_name
        )
        if missing_keys:
            return (
                f"requires API key(s) not set: {', '.join(missing_keys)}. "
                "Set them as environment variables and retry."
            )
        return "not found"

    def run(self, arguments):
        """
        Get tool information with configurable detail level.

        Args:
            arguments (dict): Dictionary containing:

                - tool_names (str | list): Single tool name (string) or list of tool names
                - detail_level (str, optional): "description" or "full". Default: "full"
                  - "description": Returns only the description field (complete, not truncated)
                  - "full": Returns complete tool definition including parameter schema

        Returns:
            dict: Dictionary with tool information
            - Single tool: Direct tool info object
            - Batch tools: {"tools": [...], "total_requested": N, "total_found": M}
        """
        import time

        start_time = time.time()

        if not self.tooluniverse:
            return {"status": "error", "error": "ToolUniverse not available"}

        tool_names = arguments.get("tool_names")
        if not tool_names:
            return {"status": "error", "error": "tool_names parameter is required"}

        detail_level = arguments.get("detail_level", "full")
        if detail_level not in ["description", "full"]:
            return {
                "status": "error",
                "error": (
                    f"Invalid detail_level: {detail_level}. "
                    "Must be 'description' or 'full'"
                ),
            }

        # Normalize tool_names to list
        if isinstance(tool_names, str):
            tool_names = [tool_names]
            is_single = True
        elif isinstance(tool_names, list):
            is_single = False
        else:
            return {"status": "error", "error": "tool_names must be a string or list"}

        # Accept either spelling of a shortened tool's name (see
        # ``_registered_name``) before any lookup runs.
        tool_names = [self._registered_name(name) for name in tool_names]

        try:
            if detail_level == "description":
                # Return only description for each tool
                results = []
                for tool_name in tool_names:
                    tool_config = self.tooluniverse.all_tool_dict.get(tool_name)
                    if not tool_config:
                        # tool_name is already shortened (primary identifier)
                        results.append(
                            {
                                "name": tool_name,
                                "error": self._not_found_error(tool_name),
                            }
                        )
                    else:
                        # tool_name is already shortened (primary identifier)
                        results.append(
                            {
                                "name": tool_name,
                                "category": _get_tool_category(
                                    tool_config, tool_name, self.tooluniverse
                                ),
                                "description": tool_config.get("description", ""),
                            }
                        )

                # Return single tool directly, or batch format
                if is_single:
                    return with_success_status(results[0])
                else:
                    found_count = sum(1 for r in results if "error" not in r)
                    return with_success_status(
                        {
                            "total_requested": len(tool_names),
                            "total_found": found_count,
                            "tools": results,
                        }
                    )

            else:  # detail_level == "full"
                # Use existing methods for full definitions
                if is_single:
                    # Single tool: use tool_specification
                    tool_config = self.tooluniverse.tool_specification(
                        tool_names[0], return_prompt=False
                    )
                    if not tool_config:
                        error = self._not_found_error(tool_names[0])
                        # Fix-R13D-1: this dict has no "name" key (unlike the
                        # per-tool entries elsewhere), so a bare "not found"
                        # would drop the tool name from the message entirely.
                        # Restore the original name-embedded wording for the
                        # genuine-not-found case; the gated-tool message
                        # already names the tool.
                        if error == "not found":
                            error = f"Tool '{tool_names[0]}' not found"
                        return {
                            "status": "error",
                            "error": error,
                        }
                    return with_success_status(_without_server_details(tool_config))
                else:
                    # Batch: use get_tool_specification_by_names
                    tools_definitions = (
                        self.tooluniverse.get_tool_specification_by_names(tool_names)
                    )

                    # Handle tools not found
                    found_names = {
                        tool.get("name") for tool in tools_definitions if tool
                    }
                    missing_tools = [
                        {"name": name, "error": self._not_found_error(name)}
                        for name in tool_names
                        if name not in found_names
                    ]

                    # Combine found and missing tools
                    all_tools = [
                        _without_server_details(tool) for tool in tools_definitions
                    ] + missing_tools

                    return with_success_status(
                        {
                            "total_requested": len(tool_names),
                            "total_found": len(tools_definitions),
                            "tools": all_tools,
                        }
                    )

        except Exception as e:
            elapsed = time.time() - start_time
            error_msg = f"Error getting tool info: {str(e)}"
            self.logger.error(f"{error_msg} (elapsed: {elapsed:.2f}s)", exc_info=True)
            return {
                "status": "error",
                "error": error_msg,
                "error_type": type(e).__name__,
                "elapsed_seconds": round(elapsed, 2),
            }
        except KeyboardInterrupt:
            # Handle interruption gracefully
            elapsed = time.time() - start_time
            error_msg = "Tool info retrieval was interrupted"
            self.logger.warning(f"{error_msg} (elapsed: {elapsed:.2f}s)")
            return {
                "status": "error",
                "error": error_msg,
                "error_type": "InterruptedError",
                "elapsed_seconds": round(elapsed, 2),
            }


@register_tool("ExecuteTool")
class ExecuteToolTool(BaseTool):
    """Execute a ToolUniverse tool directly with custom arguments."""

    def __init__(self, tool_config, tooluniverse=None):
        super().__init__(tool_config)
        self.tooluniverse = tooluniverse

    def run(self, arguments):
        """
        Execute a ToolUniverse tool directly with custom arguments.

        Args:
            arguments (dict): Dictionary containing:

                - tool_name (str): Name of the tool to execute
                - arguments (dict|str): Arguments to pass to the tool.
                  Accepts:

                  1) JSON object/dict: {"param1": "value1", "param2": 5}
                  2) JSON string that parses to object:
                     "{\"param1\": \"value1\", \"param2\": 5}"

        Returns:
            dict or str: Tool execution result. If result is already a dict,
                        return as-is. If it's a string (JSON), parse and
                        return as dict.
        """
        if not self.tooluniverse:
            return {"status": "error", "error": "ToolUniverse not available"}

        tool_name = arguments.get("tool_name")
        tool_arguments = arguments.get("arguments")

        # Validate tool_name
        if not tool_name or (isinstance(tool_name, str) and not tool_name.strip()):
            error_msg = "tool_name parameter is required and cannot be empty"
            if hasattr(self, "logger"):
                self.logger.error(f"execute_tool: {error_msg}")
            return {
                "status": "error",
                "error": error_msg,
                "error_type": "ValidationError",
            }

        # Normalize arguments
        if tool_arguments is None:
            parsed_args = {}
        elif isinstance(tool_arguments, dict):
            parsed_args = tool_arguments
        elif isinstance(tool_arguments, str):
            try:
                parsed_args = json.loads(tool_arguments)
            except (json.JSONDecodeError, ValueError):
                error_msg = (
                    "arguments string must be valid JSON that parses to an object. "
                    f"Received: {repr(tool_arguments)[:100]}. "
                    'Example: "{\\"param1\\": \\"value1\\", \\"param2\\": 5}".'
                )
                if hasattr(self, "logger"):
                    self.logger.error(f"{tool_name}: {error_msg}")
                return {
                    "status": "error",
                    "error": error_msg,
                    "error_type": "ValidationError",
                }

            if not isinstance(parsed_args, dict):
                error_msg = (
                    "arguments JSON string must decode to an object (dictionary), "
                    f"got {type(parsed_args).__name__}. "
                    'Example: "{\\"param1\\": \\"value1\\", \\"param2\\": 5}".'
                )
                if hasattr(self, "logger"):
                    self.logger.error(f"{tool_name}: {error_msg}")
                return {
                    "status": "error",
                    "error": error_msg,
                    "error_type": "ValidationError",
                }
        else:
            # Provide helpful error message with examples
            received_type = type(tool_arguments).__name__
            error_msg = (
                f"arguments must be a JSON object (dictionary) or JSON object string, not a {received_type}. "
                f"Received: {repr(tool_arguments)[:100]}. "
                f'Example of correct format: {{"param1": "value1", "param2": 5}}. '
                'JSON string also accepted: "{\\"param1\\": \\"value1\\", \\"param2\\": 5}".'
            )
            if hasattr(self, "logger"):
                self.logger.error(f"{tool_name}: {error_msg}")
            return {
                "status": "error",
                "error": error_msg,
                "error_type": "ValidationError",
            }

        # Directly use tooluniverse.run_one_function - it handles everything
        function_call = {"name": tool_name, "arguments": parsed_args}
        result = self.tooluniverse.run_one_function(function_call)

        # Fix-47-4: this is the wrapper `execute_tool` actually dispatches
        # through (data/compact_mode_tools.json declares type "ExecuteTool"),
        # and it is what the CLI and MCP callers reach. A `None` fell through
        # to the generic `{"result": result}` envelope on the last line and
        # was printed as `{"result": null}` with exit status 0 -- see
        # null_result_error for why that is a failure reported as an answer.
        if result is None:
            return null_result_error(tool_name)

        # Convert result to dict if it's a JSON string
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except (json.JSONDecodeError, ValueError):
                # If it's not valid JSON, return as string wrapped in dict
                result = {"result": result}

        # Return as dict (FastMCP will serialize if needed)
        result = result if isinstance(result, dict) else {"result": result}
        return self._warn_about_undeclared(tool_name, parsed_args, result)

    def _warn_about_undeclared(self, tool_name, arguments, result):
        """Say which inputs the tool does not declare, on an answer that succeeded.

        USGS_query_earthquakes was refused for an unknown "region" by its
        service, but most tools ran without the input: a mistyped filter gave
        unfiltered data marked as a success. A warning and not a refusal,
        because some tools do read inputs that their schema leaves out.
        """
        if result.get("status") == "error" or (
            "status" not in result and result.get("error")
        ):
            return result
        resolve = getattr(self.tooluniverse, "_resolve_tool_name", None)
        name = resolve(tool_name) if callable(resolve) else tool_name
        config = (getattr(self.tooluniverse, "all_tool_dict", None) or {}).get(name)
        unknown = undeclared_arguments(config, arguments)
        if not unknown:
            return result
        accepted = ", ".join(config["parameter"].get("properties") or {})
        warning = (
            f"{tool_name} does not declare the input(s) {', '.join(unknown)}, so they "
            "were probably not applied and the answer may be broader than asked. "
            f"It takes: {accepted}."
        )
        earlier = result.get("warnings")
        if earlier is not None and not isinstance(earlier, list):
            earlier = [earlier]
        # First, so that it survives a cut-off answer.
        return {
            "warnings": [warning, *(earlier or [])],
            **{key: value for key, value in result.items() if key != "warnings"},
        }
