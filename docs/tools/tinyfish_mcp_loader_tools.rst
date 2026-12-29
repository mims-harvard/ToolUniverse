TinyFish MCP Loader Tools
=========================

**Configuration File**: ``mcp_auto_loader_tinyfish.json``
**Tool Type**: Remote (Opt-in MCP Auto Loader)
**Tools Count**: 1 loader (discovers 2 read-only tools: ``tinyfish_search`` and ``tinyfish_fetch_content``)

This page documents the opt-in `TinyFish <https://tinyfish.ai>`_ MCP auto-loader added in ``mcp_auto_loader_tinyfish.json``. It connects to TinyFish's official hosted MCP server (``https://agent.tinyfish.ai/mcp``) and exposes two reviewed, read-only web retrieval tools:

- ``tinyfish_search``: Live web search returning ranked titles, URLs, and snippets with optional recency, date, domain, country, language, and domain-type (``web``, ``news``, ``research_paper``) filters.
- ``tinyfish_fetch_content``: Page fetch returning clean Markdown for up to 10 URLs per call with optional CSS selector scoping and per-URL timeouts.

Prerequisites
-------------

Set the required environment variables (see `.env.template`):

.. code-block:: bash

   export TINYFISH_API_KEY="your-tinyfish-api-key"
   export TINYFISH_MCP_URL="https://agent.tinyfish.ai/mcp"

Create an API key at `agent.tinyfish.ai/api-keys <https://agent.tinyfish.ai/api-keys>`_. See the `TinyFish MCP Integration Docs <https://docs.tinyfish.ai/mcp-integration>`_ for additional details.

Available Tools
---------------

**mcp_auto_loader_tinyfish** (Type: MCPAutoLoaderTool)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Opt-in connection to TinyFish's official MCP server (``https://agent.tinyfish.ai/mcp``).

.. dropdown:: mcp_auto_loader_tinyfish tool specification

   **Tool Information:**

   * **Name**: ``mcp_auto_loader_tinyfish``
   * **Type**: ``MCPAutoLoaderTool``
   * **Tool Prefix**: ``tinyfish_``
   * **Transport**: Streamable HTTP (``http``)
   * **Selected Tools**: ``search``, ``fetch_content``
   * **Required Environment Variables**: ``TINYFISH_API_KEY``, ``TINYFISH_MCP_URL``

   **Example Usage:**

   .. code-block:: python

      from tooluniverse import ToolUniverse

      tu = ToolUniverse()
      tu.load_tools(include_tools=["mcp_auto_loader_tinyfish"])

      # Search the web with TinyFish
      search_result = tu.run({
          "name": "tinyfish_search",
          "arguments": {
              "query": "Model Context Protocol specification",
              "domain_type": "web",
          },
      })

      # Fetch clean Markdown from up to 10 URLs
      page_result = tu.run({
          "name": "tinyfish_fetch_content",
          "arguments": {
              "urls": ["https://docs.tinyfish.ai/mcp-integration"],
          },
      })

Navigation
----------

* :doc:`tools_config_index` - Back to Tools Overview
* :doc:`../expand_tooluniverse/remote_tools/mcp_integration` - MCP Integration Guide
