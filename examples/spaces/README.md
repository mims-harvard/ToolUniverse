# ToolUniverse Profile Configurations

A profile is a YAML file that says which tools to load and, if you want, sets the language model and output hooks. This directory has one ready-made profile and explains how to write your own.

## Quick Start

```python
from tooluniverse import ToolUniverse

tu = ToolUniverse()

# Load from a local file
config = tu.load_profile("./examples/spaces/life-science.yaml")

# Or load from GitHub
config = tu.load_profile(
    "https://raw.githubusercontent.com/mims-harvard/ToolUniverse/main/examples/spaces/life-science.yaml"
)

print(f"Loaded {len(tu.all_tools)} tools from {config.get('name')}")
```

With the MCP server:

```bash
tooluniverse-smcp-stdio --load "./examples/spaces/life-science.yaml"
tooluniverse-smcp-stdio --load "https://raw.githubusercontent.com/mims-harvard/ToolUniverse/main/examples/spaces/life-science.yaml"
```

## Available Profile

- `life-science.yaml`: all life science and general-purpose tools in ToolUniverse, grouped by category with comments. For a smaller profile, copy it and keep only the categories you need.

`example_usage.py` loads it and prints some of its tools.

## Write a Profile for Your Field

Save this as `drug-discovery.yaml` and load it the same way:

```yaml
name: "Drug Discovery"
version: "1.0.0"
tools:
  categories:
    - "ChEMBL"
    - "opentarget"
    - "clinical_trials"
    - "fda_drug_label"
    - "pubchem"
```

`tooluniverse-smcp-stdio --list-categories` prints every category.

## Tool Configuration

### Recommended: Explicit Tool List (include_tools)
List specific tools for clarity and transparency:

```yaml
tools:
  include_tools:
    - "ChEMBL_search_molecule"
    - "ClinicalTrials_search_studies"
```

**Benefits**:
- Users know exactly what tools are loaded
- No surprises or hidden tools
- Easy to share and reproduce

### Alternative: Category Loading (categories)
Load all tools from categories (convenience method):

```yaml
tools:
  categories:
    - "ChEMBL"
    - "clinical_trials"
```

**Use when**:
- Exploring available tools
- Want all tools from a category
- Less control needed

### Optional: Exclusions (exclude_tools)
Remove specific tools:

```yaml
tools:
  categories: ["ChEMBL"]
  exclude_tools:
    - "ChEMBL_search_molecule"
```

**Rarely needed**, only when excluding problematic tools.

## LLM Configuration

**Note**: LLM configuration is only needed for tools and hooks that ask a language model.

### Default Mode (Recommended)
Profile LLM config provides defaults for AgenticTools:

```yaml
llm_config:
  mode: "default"  # Profile config as default
  # Direct AgenticTool api_type values
  # Supported values: CHATGPT, GEMINI, OPENROUTER, VLLM
  default_provider: "CHATGPT"
  models:
    default: "gpt-4o"           # Used by all AgenticTools
  temperature: 0.3              # 0.0-2.0 range
```

**Priority**: Profile config > Built-in default

**Use case**: You want to standardize LLM settings across all tools.

**Note for vLLM**: When using `default_provider: "VLLM"`, you must also set the `VLLM_SERVER_URL` environment variable:
```bash
export VLLM_SERVER_URL=http://your-vllm-server:8000
```
See the `docs/guide/vllm_support.rst` guide for complete vLLM setup instructions.

### Fallback Mode
Profile LLM config as backup when tool's API fails:

```yaml
llm_config:
  mode: "fallback"  # Profile config as fallback
  default_provider: "CHATGPT"
  models:
    default: "gpt-4o"           # Used by all AgenticTools
  temperature: 0.3
```

**Priority**: Built-in default, then fallback to Profile if API unavailable

**Use case**: Tools have specific LLM preferences, but you want a reliable fallback.

### Environment Override Mode
Environment variables have highest priority, overriding both tool configs and Profile configs:

```yaml
llm_config:
  mode: "env_override"  # Environment variables override everything
  default_provider: "CHATGPT"  # Used only if env vars not set
  models:
    default: "gpt-4o"  # Used only if env vars not set
  temperature: 0.3
```

**Priority**: Environment variables > Tool config > Profile config > Built-in default

**Use case**: You want to override all LLM settings via environment variables (e.g., for different deployments, testing, or when using vLLM with custom models).

**Example with vLLM**:
```bash
# Set environment variables to override all configs with vLLM
export TOOLUNIVERSE_LLM_CONFIG_MODE=env_override
export TOOLUNIVERSE_LLM_DEFAULT_PROVIDER=VLLM
export TOOLUNIVERSE_LLM_MODEL_DEFAULT=meta-llama/Llama-3.1-8B-Instruct
export VLLM_SERVER_URL=http://localhost:8000
export TOOLUNIVERSE_LLM_TEMPERATURE=0.7
```

**Example with other providers**:
```bash
# Override with OpenRouter
export TOOLUNIVERSE_LLM_CONFIG_MODE=env_override
export TOOLUNIVERSE_LLM_DEFAULT_PROVIDER=OPENROUTER
export TOOLUNIVERSE_LLM_MODEL_DEFAULT=openai/gpt-5
export OPENROUTER_API_KEY=your-key-here
```

## Configuration Structure

### Basic Preset
```yaml
name: "Preset Name"
version: "1.0.0"
description: "Description"
tools:
  # Recommended: explicit tool list
  include_tools:
    - "ChEMBL_search_molecule"
    - "ClinicalTrials_search_studies"
  # Optional: exclude problematic tools
  exclude_tools:
    - "problematic_tool"
```

### Full Workspace
```yaml
name: "Complete Research Workspace"
version: "1.0.0"
description: "Complete research environment with tools, LLM configuration, hooks, and workflow templates"
tags: ["research", "comprehensive", "workspace", "ai-powered", "multi-domain"]

tools:
  # Use categories for comprehensive coverage
  categories:
    - "agents"                    # AI agents and analysis tools
    - "drug_discovery_agents"     # Drug discovery AI agents
    - "fda_drug_label"           # FDA drug information
    - "opentarget"               # OpenTargets drug-target-disease data
    # ... 28 more categories

llm_config:
  mode: "default"
  default_provider: "CHATGPT"
  models:
    default: "gpt-4o"
  temperature: 0.3

hooks:
  - type: "SummarizationHook"
    enabled: true
    config:
      max_summary_length: 500
      focus_areas: "key_findings_and_results"
  - type: "FileSaveHook"
    enabled: true
    config:
      temp_dir: "./outputs"
      file_prefix: "analysis"
```

## Contributing

To contribute new Profile configurations:

1. Create a new YAML file in `examples/spaces/`
2. Follow the existing Profile configuration format
3. Use explicit tool lists (`include_tools`) for clarity
4. Add a GitHub link comment at the top
5. Update this README.md file

## Support

For questions or issues:
- GitHub Issues: https://github.com/mims-harvard/ToolUniverse/issues
- Documentation: https://zitniklab.hms.harvard.edu/ToolUniverse/
- Website: https://aiscientist.tools
