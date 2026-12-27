#!/usr/bin/env python3
"""
Detailed test to understand the actual response structures
"""

from tooluniverse import ToolUniverse
import json


def fail_on_tool_error(tu):
    """Make a tool error a failure instead of a passing answer.

    A ToolUniverse tool reports an error as a value, so a check like
    ``result is not None`` or ``"data" in result`` counts a failed call as a
    pass. This wraps the one method every call path goes through and turns an
    error answer into an exception, which this script already reports.
    """
    inner = tu.run_one_function

    def checked(function_call, *args, **kwargs):
        result = inner(function_call, *args, **kwargs)
        name = (
            function_call.get("name", "tool")
            if isinstance(function_call, dict)
            else "tool"
        )
        if isinstance(result, dict) and result.get("status") == "error":
            raise AssertionError(f"{name} returned an error: {result.get('error')}")
        return result

    tu.run_one_function = checked
    return tu



tu = ToolUniverse()
tu.load_tools()
fail_on_tool_error(tu)

# Test 1: HMDB_search detailed
print("="*80)
print("TEST 1: HMDB_search response structure")
print("="*80)
result = tu.tools.HMDB_search(operation="search", query="glucose")
print(json.dumps(result, indent=2))

print("\n" + "="*80)
print("TEST 2: metabolights_get_study response structure")
print("="*80)
result = tu.tools.metabolights_get_study(study_id="MTBLS1")
print(json.dumps(result, indent=2)[:2000])

print("\n" + "="*80)
print("TEST 3: PubChem correct parameter")
print("="*80)
# Check tool config
# all_tool_dict holds the configuration dicts, not tool objects.
tool = tu.all_tool_dict['PubChem_get_CID_by_compound_name']
print(f"Tool parameters: {sorted(tool['parameter']['properties'])}")
