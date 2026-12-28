.. This file contains reusable MCP configuration snippets.
   Include these snippets in documentation to maintain consistency.
   
   Usage:
   .. include:: ../_templates/mcp_config_snippets.rst
      :start-after: .. _mcp-basic-config:
      :end-before: .. _mcp-custom-port:

.. _mcp-basic-config:

**Basic MCP Configuration (Default)**

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "command": "tooluniverse-smcp-stdio",
         "args": ["--compact-mode"],
         "timeout": 600
       }
     }
   }

.. _mcp-custom-port:

**Custom Port Configuration (HTTP Server)**

Start the server yourself:

.. code-block:: bash

   tooluniverse-smcp --port 8001 --compact-mode

Then give the client its address:

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "url": "http://127.0.0.1:8001/mcp"
       }
     }
   }

.. _mcp-stdio-config:

**STDIO Configuration (Claude Desktop)**

For Claude Desktop, use STDIO transport:

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "command": "tooluniverse-smcp-stdio",
         "args": ["--compact-mode"]
       }
     }
   }

**Configuration file location**:

- **macOS**: ``~/Library/Application Support/Claude/claude_desktop_config.json``
- **Windows**: ``%APPDATA%\Claude\claude_desktop_config.json``
- **Linux**: ``~/.config/Claude/claude_desktop_config.json``

.. _mcp-multiple-instances:

**Multiple Server Instances**

Run multiple ToolUniverse instances with different configurations:

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse-default": {
         "command": "tooluniverse-smcp-stdio",
         "args": ["--compact-mode"],
         "timeout": 600
       },
       "tooluniverse-proteomics": {
         "command": "tooluniverse-smcp-stdio",
         "args": [
           "--categories", "uniprot", "alphafold", "interpro",
           "--compact-mode"
         ],
         "timeout": 600
       }
     }
   }

.. _mcp-with-hooks:

**Configuration with Hooks**

Enable output processing hooks:

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "command": "tooluniverse-smcp-stdio",
         "args": [
           "--compact-mode",
           "--hook-type", "SummarizationHook"
         ]
       }
     }
   }

.. _mcp-workspace-config:

**Profile Configuration**

Load a profile, from a file, a URL or a Hugging Face repository (``hf:user/repo``):

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "command": "tooluniverse-smcp-stdio",
         "args": [
           "--compact-mode",
           "--load", "/path/to/my-profile.yaml"
         ]
       }
     }
   }

.. _mcp-category-filter:

**Category Filtering**

Load only specific tool categories:

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "command": "tooluniverse-smcp-stdio",
         "args": [
           "--compact-mode",
           "--categories", "uniprot", "ChEMBL", "opentarget"
         ]
       }
     }
   }

.. _mcp-fast-startup:

**Fast Startup Configuration**

Optimize for faster startup (300s timeout, minimal loading):

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "command": "tooluniverse-smcp-stdio",
         "args": ["--compact-mode"],
         "timeout": 300
       }
     }
   }

.. _mcp-debug-mode:

**Debug Mode**

Enable debug logging:

.. code-block:: bash

   # Set environment variable before starting
   export TOOLUNIVERSE_LOG_LEVEL=DEBUG
   tooluniverse-smcp-stdio --compact-mode

Or in configuration:

.. code-block:: json

   {
     "mcpServers": {
       "tooluniverse": {
         "command": "tooluniverse-smcp-stdio",
         "args": ["--compact-mode"],
         "env": {
           "TOOLUNIVERSE_LOG_LEVEL": "DEBUG"
         }
       }
     }
   }

.. _mcp-standard-settings:

**Standard Settings Reference**

Common MCP server configuration options:

.. list-table::
   :header-rows: 1
   :widths: 25 15 60

   * - Setting
     - Default
     - Description
   * - ``command``
     - (required)
     - CLI command that the client starts: ``tooluniverse-smcp-stdio``, or ``uvx`` with ``["tooluniverse"]``
   * - ``args``
     - ``[]``
     - Command-line arguments array
   * - ``timeout``
     - 600
     - Timeout in seconds (600s = 10 minutes)
   * - ``--compact-mode``
     - false
     - Enable compact tool names (recommended)
   * - ``--port``
     - 7000
     - Port number (``tooluniverse-smcp`` only)
   * - ``--host``
     - 127.0.0.1
     - Host address (``tooluniverse-smcp`` only)
   * - ``--categories``
     - all
     - Tool categories to load, separated by spaces
   * - ``--load``
     - (none)
     - Load a profile
   * - ``--hooks``
     - false
     - Enable output processing hooks

.. _mcp-troubleshooting:

**Common Issues**

**Server won't start**:
- Check if port is already in use: ``lsof -i :7000``
- Try a different port: ``--port 8001``
- Verify ToolUniverse is installed: ``pip show tooluniverse``

**Timeout errors**:
- Increase timeout value: ``"timeout": 900``
- Use category filtering to load fewer tools
- Enable fast startup mode

**Tools not loading**:
- Run health check: ``tooluniverse-doctor``
- Check for missing dependencies
- Review server logs for errors

See :doc:`../help/troubleshooting` for more solutions.
