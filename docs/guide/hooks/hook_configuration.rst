Hook Configuration
==================

**Advanced configuration and customization for hooks**

Configuration Approaches
------------------------

**Simple Configuration (Recommended)**

Use `hook_type` for easy selection:

.. code-block:: python

   from tooluniverse import ToolUniverse

   # Enable default SummarizationHook
   tu = ToolUniverse(hooks_enabled=True)

   # Choose specific hook type
   tu = ToolUniverse(hooks_enabled=True, hook_type='FileSaveHook')

   # Use multiple hooks
   tu = ToolUniverse(hooks_enabled=True, hook_type=['SummarizationHook', 'FileSaveHook'])

**Advanced Configuration**

Use `hook_config` for detailed control:

.. code-block:: python

   hook_config = {
       "hooks": [{
           "name": "my_hook",
           "type": "SummarizationHook",
           "enabled": True,
           "conditions": {"output_length": {"operator": ">", "threshold": 5000}},
           "hook_config": {
               "chunk_size": 30000,
               "focus_areas": "key_findings_and_results"
           }
       }]
   }

   tu = ToolUniverse(hooks_enabled=True, hook_config=hook_config)

**Configuration Precedence**

When both `hook_type` and `hook_config` are provided, `hook_config` takes precedence.

**Configuration File**

`config_path` names a JSON file with a configuration. Settings given next to it win over those in the file:

.. code-block:: python

   tu = ToolUniverse(hooks_enabled=True, hook_config={"config_path": "my_hooks.json"})

   # Read the file again after a change, or another file
   tu.hook_manager.reload_config()
   tu.hook_manager.reload_config("other_hooks.json")

A file that cannot be used raises an error, and a reload then leaves the hooks as they were.

Excluding Tools from Hook Processing
-------------------------------------

**exclude_tools Configuration**

Use `exclude_tools` to prevent specific tools from being processed by hooks. An entry is the name of a tool, the type of a tool (its class, which covers every tool of that type), or a name pattern ending in `*`.

**Tools That Are Always Excluded**

No hook touches these tools, whatever `exclude_tools` says:

- The tool finders: `Tool_RAG`, `Tool_Finder`, `Tool_Finder_LLM`, `Tool_Finder_Keyword`, `Tool_Finder_Jev`. A summary of their answer would lose some of the tools they found.
- The hook tools: `ToolOutputSummarizer`, `OutputSummarizationComposer`

**Custom Exclude Tools**

Your list adds to them. A configuration without any hooks of its own, such as this one, keeps the default hooks:

.. code-block:: json

   {
     "exclude_tools": [
       "MyCustomTool",
       "SpecialTool_*"
     ]
   }

**Wildcard Patterns**

A pattern ending in `*` excludes every tool whose name starts with the rest. This excludes the tools starting with `PubTator3_` and those starting with `CustomTool_`:

.. code-block:: json

   {
     "exclude_tools": [
       "PubTator3_*",
       "CustomTool_*"
     ]
   }

**Python Configuration**

.. code-block:: python

   hook_config = {
       "exclude_tools": [
           "MyCustomTool",
           "CustomTool_*"  # Wildcard pattern
       ],
       "hooks": [{
           "name": "summarization_hook",
           "type": "SummarizationHook",
           "enabled": True
       }]
   }

   tu = ToolUniverse(hooks_enabled=True, hook_config=hook_config)

**Why Exclude Tools?**

- **Prevent Recursive Processing**: Hook tools themselves are excluded to avoid infinite loops
- **Performance**: Skip unnecessary processing for tool discovery tools
- **Correctness**: Some tools produce outputs that shouldn't be summarized (e.g., tool lists)

Configuration Structure
-----------------------

**Hook Type Defaults**

Used for the settings that a hook of this type leaves out:

.. code-block:: json

   {
     "hook_type_defaults": {
       "SummarizationHook": {
         "default_chunk_size": 30000,
         "default_focus_areas": "key_findings_and_results",
         "default_max_summary_length": 3000
       },
       "FileSaveHook": {
         "default_temp_dir": null,
         "default_file_prefix": "tool_output",
         "default_include_metadata": true,
         "default_auto_cleanup": null,
         "default_cleanup_age_hours": 168
       }
     }
   }

**Individual Hook Configuration**

.. code-block:: json

   {
     "hooks": [
       {
         "name": "summarization_hook",
         "type": "SummarizationHook",
         "enabled": true,
         "priority": 1,
         "conditions": {
           "output_length": {
             "operator": ">",
             "threshold": 5000
           }
         },
         "hook_config": {
           "chunk_size": 32000,
           "focus_areas": "key_findings_and_results",
           "max_summary_length": 3000
         }
       }
     ]
   }

Hooks run in the order of their `priority`, the lowest number first (default: 1), and each one gets the output of the one before. Give the hook for one tool a lower number than a hook for all tools, so that it runs first. An output is summarized at most once and saved to a file at most once, and the notice about a saved file is never summarized.

Configuration Levels
--------------------

**Global Hooks**

Apply to all tools:

.. code-block:: json

   {
     "hooks": [
       {
         "name": "global_summarization",
         "type": "SummarizationHook",
         "enabled": true,
         "conditions": {
           "output_length": {"operator": ">", "threshold": 10000}
         }
       }
     ]
   }

**Tool-Specific Hooks**

Apply to specific tools:

.. code-block:: json

   {
     "tool_specific_hooks": {
       "UniProt_get_entry_by_accession": {
         "enabled": true,
         "hooks": [
           {
             "name": "protein_summarization",
             "type": "SummarizationHook",
             "enabled": true,
             "conditions": {
               "output_length": {"operator": ">", "threshold": 8000}
             },
             "hook_config": {
               "focus_areas": "protein_function_and_structure",
               "max_summary_length": 3500
             }
           }
         ]
       }
     }
   }

**Category-Specific Hooks**

Apply to all tools of a category. The names are those that `load_tools` takes, such as `uniprot` or `ChEMBL`:

.. code-block:: json

   {
     "category_hooks": {
       "uniprot": {
         "enabled": true,
         "hooks": [
           {
             "name": "protein_file_save",
             "type": "FileSaveHook",
             "enabled": true,
             "conditions": {
               "output_length": {"operator": ">", "threshold": 5000}
             },
             "hook_config": {
               "file_prefix": "protein_data",
               "auto_cleanup": true
             }
           }
         ]
       }
     }
   }

Condition Types
---------------

**Output Length Conditions**

.. code-block:: json

   {
     "conditions": {
       "output_length": {
         "operator": ">",
         "threshold": 5000
       }
     }
   }

**Available Operators:**
- `>`: Greater than
- `>=`: Greater than or equal
- `<`: Less than
- `<=`: Less than or equal
- `==`: Equal to
- `!=`: Not equal to

**Tool Name Conditions**

`tool_name` and `tool_type` take a name, or an object with the operator `==` or `!=`:

.. code-block:: json

   {
     "conditions": {
       "tool_name": {
         "operator": "==",
         "value": "UniProt_get_entry_by_accession"
       }
     }
   }

**Content Type Conditions**

`json` is met by objects, lists and text that holds either; `text` is met by any text:

.. code-block:: json

   {
     "conditions": {
       "content_type": "json"
     }
   }

**Multiple Conditions**

A hook runs when all of its conditions are met. A condition that cannot be checked, such as one with an unknown operator, is left out, and a warning in the log names it. An empty value (`null`) for a condition is refused when the hooks start, because it would turn into "every output".

.. code-block:: json

   {
     "conditions": {
       "output_length": {
         "operator": ">",
         "threshold": 5000
       },
       "tool_name": {
         "operator": "!=",
         "value": "ToolOutputSummarizer"
       }
     }
   }

Performance Optimization
------------------------

**Tool-Specific Configuration**

Use tool-specific hooks for better performance:

.. code-block:: json

   {
     "tool_specific_hooks": {
       "UniProt_get_entry_by_accession": {
         "enabled": true,
         "hooks": [
           {
             "name": "protein_hook",
             "type": "SummarizationHook",
             "enabled": true,
             "conditions": {
               "output_length": {"operator": ">", "threshold": 8000}
             }
           }
         ]
       }
     }
   }

**Appropriate Thresholds**

Set thresholds to avoid unnecessary processing:

.. code-block:: json

   {
     "conditions": {
       "output_length": {
         "operator": ">",
         "threshold": 10000
       }
     }
   }

**Excluding Tools**

Exclude tools whose output you always need in full:

.. code-block:: json

   {
     "exclude_tools": [
       "UniProt_get_sequence_by_accession"
     ]
   }

**Auto-Cleanup**

Enable auto-cleanup for file-based hooks:

.. code-block:: json

   {
     "hook_config": {
       "auto_cleanup": true,
       "cleanup_age_hours": 12
     }
   }

Best Practices
---------------

**Configuration Management**

1. **Start Simple**: Use `hook_type` for basic needs
2. **Gradual Complexity**: Add `hook_config` for specific requirements
3. **Test Incrementally**: Test each configuration change
4. **Document Settings**: Keep track of custom configurations

**Performance Tips**

1. **Use Tool-Specific Hooks**: More efficient than global hooks
2. **Set Appropriate Thresholds**: Avoid unnecessary processing
3. **Monitor Resource Usage**: Track memory and disk usage
4. **Exclude Unnecessary Tools**: Use `exclude_tools` for tools whose output you need in full

**Error Handling**

1. **Validate Configurations**: Check JSON syntax and structure
2. **Handle Missing Tools**: Ensure required tools are available
3. **Graceful Degradation**: Provide fallback options
4. **Logging**: Enable detailed logging for debugging

**Security Considerations**

1. **File Permissions**: Ensure proper file access controls
2. **Temporary Files**: Use secure temporary directories
3. **Data Privacy**: Consider sensitive data handling
4. **Cleanup**: Regular cleanup of temporary files

Troubleshooting
---------------

**Configuration Validation**

.. code-block:: python

   # Validate hook configuration
   import json
   from tooluniverse.utils import validate_hook_config

   try:
       with open('hook_config.json', 'r') as f:
           config = json.load(f)
       print("Usable" if validate_hook_config(config) else "Not a hook configuration")
   except (FileNotFoundError, json.JSONDecodeError) as e:
       print(f"Error: {e}")

**Debug Configuration**

.. code-block:: python

   # Check hook configuration
   hook_manager = tu.hook_manager
   for hook in hook_manager.hooks:
       print(f"Hook: {hook.name}")
       print(f"Enabled: {hook.enabled}")
       print(f"Type: {hook.config.get('type')}")
       print(f"Conditions: {hook.config.get('conditions')}")

**Common Issues**

**Hook Not Triggering**
- Check threshold settings
- Verify hook is enabled
- Confirm tool name matching
- Review condition parameters
- Check if tool is in `exclude_tools` list (excluded tools won't trigger hooks)

**Performance Problems**
- Use tool-specific hooks
- Set appropriate thresholds
- Monitor resource usage

**File Permission Errors**
- Check directory permissions
- Use absolute paths
- Verify file access rights

Next Steps
----------

.. seealso::

   - :doc:`summarization_hook` - AI-powered output summarization
   - :doc:`file_save_hook` - File-based output processing
   - :doc:`index` - Complete hooks system overview
   - :doc:`../tool_composition` - Chain tools into workflows
