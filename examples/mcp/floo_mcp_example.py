#!/usr/bin/env python3
"""
Example: use the Floo MCP server from ToolUniverse

Floo (https://getfloo.com) lets an agent build and run production web apps:
hosting, Postgres, auth, scheduled jobs and storage, managed through MCP.
Its remote MCP server (Streamable HTTP) exposes about 40 tools for creating
and deploying apps, provisioning managed Postgres, running isolated
code-execution sandboxes, and managing secrets, scheduled jobs and files.

This example registers that server with ToolUniverse through the built-in
``mcp_auto_loader_floo`` MCPAutoLoaderTool config, discovers the tools it
offers, and (optionally) calls one of them. Tool names are prefixed with
``floo_`` in ToolUniverse.

Setup:
    export FLOO_KEY="your Floo API key"   # https://getfloo.com/docs/guides/mcp

Usage:
    python examples/mcp/floo_mcp_example.py
"""

import json
import os

from tooluniverse import ToolUniverse


def main():
    if not os.environ.get("FLOO_KEY"):
        print("Set FLOO_KEY to your Floo API key first:")
        print('  export FLOO_KEY="your Floo API key"')
        print("See https://getfloo.com/docs/guides/mcp for how to get a key.")
        return

    # Step 1: Initialize ToolUniverse and load only the Floo MCP loader.
    print("Initializing ToolUniverse...")
    tooluni = ToolUniverse()
    tooluni.load_tools(include_tools=["mcp_auto_loader_floo"])
    print("Loaded the Floo MCP auto-loader (mcp_auto_loader_floo).")

    # Step 2: Discover the tools the Floo MCP server offers.
    print("\nDiscovering Floo tools...")
    discovery = tooluni.run(
        {"name": "mcp_auto_loader_floo", "arguments": {"operation": "discover"}}
    )
    print(json.dumps(discovery, indent=2)[:2000])

    # Step 3: Call a discovered tool (edit tool_name/arguments after discovery).
    # result = tooluni.run(
    #     {
    #         "name": "mcp_auto_loader_floo",
    #         "arguments": {
    #             "operation": "call_tool",
    #             "tool_name": "<tool name reported by discover>",
    #             "tool_arguments": {},
    #         },
    #     }
    # )
    # print(result)

    print("\nFloo MCP example completed!")


if __name__ == "__main__":
    main()
