ToolUniverse Documentation
==========================

.. raw:: html

   <div align="center">

.. image:: https://img.shields.io/badge/Website-aiscientist.tools-brightgreen.svg?logo=google-chrome
   :alt: Website
   :target: https://aiscientist.tools

.. image:: https://img.shields.io/pypi/v/tooluniverse.svg?label=PyPI&logo=pypi
   :alt: PyPI
   :target: https://pypi.org/project/tooluniverse

.. image:: https://img.shields.io/badge/GitHub-ToolUniverse-black.svg?logo=github
   :alt: GitHub
   :target: https://github.com/mims-harvard/ToolUniverse

.. image:: https://img.shields.io/badge/Slack-Join_Community-purple.svg?logo=slack
   :alt: Slack
   :target: https://join.slack.com/t/tooluniversehq/shared_invite/zt-4hbw8ff4y-AaMwpTbkvbjWsnmMqHmQYA

.. raw:: html

   </div>

Democratizing AI Scientists for Science
---------------------------------------

ToolUniverse is a unified ecosystem that transforms any large language model (LLM)—open or closed—into a powerful AI scientist. By standardizing how LLMs identify and call tools, it integrates over **1000 scientific resources**, including machine learning models, datasets, APIs, and analysis packages.

With its **AI-Tool Interaction Protocol**, ToolUniverse provides a common interface for seamless communication between LLMs and tools, ensuring compatibility across platforms such as GPT, Claude, Gemini, and open-source models.

.. admonition:: Published in Nature Methods

   Gao, S., Zhu, R., Sui, P. et al. ToolUniverse: an open platform for democratizing AI scientists.
   *Nature Methods* (2026). Published online December 7, 2026.

   `Read the paper <https://www.nature.com/articles/s41592-026-03412-3>`_ ·
   `Read via SharedIt <https://rdcu.be/MM3xHCtmb6Pa>`_ ·
   `Get the BibTeX <https://github.com/mims-harvard/ToolUniverse#citation>`_

Get Started
-----------

**Choose your path:**

.. grid:: 1 1 3 3
   :gutter: 4
   :class-container: hero-grid

   .. grid-item-card:: Using AI chat?
      :link: guide/building_ai_scientists/index
      :link-type: doc
      :class-card: choice-card agent-card
      :shadow: lg

      **Choose AI Agent User**

      Integrate ToolUniverse with Claude, ChatGPT, Gemini, or other AI agents for interactive research.

   .. grid-item-card:: Using the terminal?
      :link: guide/tu_cli
      :link-type: doc
      :class-card: choice-card cli-card
      :shadow: lg

      **Choose CLI**

      Discover, inspect, run, and test 2,700+ tools directly from your shell with the ``tu`` command.

   .. grid-item-card:: Writing code?
      :link: guide/python_guide
      :link-type: doc
      :class-card: choice-card python-card
      :shadow: lg

      **Choose Python Developer**

      Use ToolUniverse's Python API directly in your code, Jupyter notebooks, or custom applications.

What Can You Do?
----------------

**AI Agent Skills** - Specialized workflows combining 2,700+ scientific tools:

.. grid:: 1 1 2 2
   :gutter: 3

   .. grid-item-card:: Research Skills
      :link: guide/skills_showcase
      :link-type: doc
      :shadow: md
      :class-card: hover-lift
      
      Drug discovery, target analysis, disease research, literature reviews, protein design, binder discovery, precision oncology, and more
      
      +++
      
      :bdg-info:`15 skills available`

   .. grid-item-card:: Development Skills
      :link: guide/skills_showcase
      :link-type: doc
      :shadow: md
      :class-card: hover-lift
      
      Create new tools, fix failing tools, optimize descriptions, improve documentation quality, and enhance skill workflows
      
      +++
      
      :bdg-info:`6 skills available`

   .. grid-item-card:: Setup & Configuration
      :link: guide/skills_showcase
      :link-type: doc
      :shadow: md
      :class-card: hover-lift
      
      Install and configure ToolUniverse with MCP integration for any AI coding client (Cursor, Claude, Gemini, VS Code, etc.)
      
      +++
      
      :bdg-info:`1 skill available`

   .. grid-item-card:: General Purpose
      :link: guide/skills_showcase
      :link-type: doc
      :shadow: md
      :class-card: hover-lift
      
      General strategies for using ToolUniverse effectively: tool discovery, multi-hop queries, comprehensive research workflows
      
      +++
      
      :bdg-info:`1 skill available`

.. button-ref:: guide/skills_showcase
   :color: primary
   :shadow:
   :expand:

   View All Skills: Browse complete catalog with detailed descriptions and usage guides

Explore More
------------

.. grid:: 1 1 2 2
   :gutter: 3

   .. grid-item-card:: Browse 2,700+ Tools
      :link: tools/tools_config_index
      :link-type: doc
      :shadow: md
      :class-card: hover-lift
      
      Complete tool catalog with examples

   .. grid-item-card:: Expand ToolUniverse
      :link: expand_tooluniverse/index
      :link-type: doc
      :shadow: md
      :class-card: hover-lift
      
      Add custom tools and APIs

   .. grid-item-card:: Troubleshooting
      :link: help/troubleshooting
      :link-type: doc
      :shadow: md
      :class-card: hover-lift
      
      Fix common issues

Community & Support
-------------------

.. grid:: 1 1 3 3
   :gutter: 3

   .. grid-item-card:: Join Slack
      :link: https://join.slack.com/t/tooluniversehq/shared_invite/zt-4hbw8ff4y-AaMwpTbkvbjWsnmMqHmQYA
      :class-card: hover-lift
      :shadow: md
      
      Get help and connect with community

   .. grid-item-card:: Report Issues
      :link: https://github.com/mims-harvard/ToolUniverse/issues
      :class-card: hover-lift
      :shadow: md
      
      Bug reports and feature requests

   .. grid-item-card:: Visit Website
      :link: https://aiscientist.tools
      :class-card: hover-lift
      :shadow: md
      
      Try tools directly in browser

.. button-ref:: sitemap
   :color: info
   :outline:
   :expand:

   Browse All Documentation - Complete sitemap

.. toctree::
   :maxdepth: 3
   :hidden:
   :caption: Get Started

   guide/python_guide
   guide/building_ai_scientists/index
   guide/tu_cli
   guide/skills_showcase
   guide/api_keys

.. toctree::
   :maxdepth: 3
   :hidden:
   :caption: Tutorials

   guide/index
   guide/tooluniverse_case_study
   guide/agentic_tools_tutorial
   guide/literature_search_tools_tutorial
   guide/literature_search_web_ui_tutorial
   guide/clinical_guidelines_tools
   guide/scientific_workflows
   guide/make_your_data_agent_searchable
   guide/visualization_tutorial
   guide/expert_feedback
   guide/hooks/index
   guide/cache_system
   guide/tools

.. toctree::
   :maxdepth: 3
   :hidden:
   :caption: Advanced

   guide/logging
   guide/streaming_tools
   guide/openrouter_support
   guide/trustedrouter_support
   guide/vllm_support
   guide/openai_compatible_support
   guide/bedrock_support
   guide/euhealth_tools_tutorial

.. toctree::
   :maxdepth: 3
   :hidden:
   :caption: Tools Catalog

   tools/tools_config_index
   tools/remote_tools

.. toctree::
   :maxdepth: 3
   :hidden:
   :caption: Expand ToolUniverse

   expand_tooluniverse/index

.. toctree::
   :maxdepth: 3
   :hidden:
   :caption: Help & Reference

   api/modules
   reference/cli_tools
   reference/environment_variables
   reference/glossary
   reference/data_sources
   help/index
   about/index



---

*Democratizing AI agents for science with ToolUniverse.*
