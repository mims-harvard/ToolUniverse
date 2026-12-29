TrustedRouter Support
=====================

`TrustedRouter <https://trustedrouter.com/>`_ is an open source, OpenAI-compatible model gateway. Requests are encrypted to a gateway that runs in attested hardware, so you can `check the exact build <https://trust.trustedrouter.com/>`_ that handles them.

Configuration
-------------

.. code-block:: bash

    # Required
    export TRUSTEDROUTER_API_KEY="your_trustedrouter_api_key_here"

Select it in an AgenticTool or ToolFinderLLM configuration. Model ids use the same ``vendor/model`` form as OpenRouter:

.. code-block:: python

    "configs": {
        "api_type": "TRUSTEDROUTER",
        "model_id": "z-ai/glm-5.3",
        "temperature": 0.7,
        "return_json": False
    }

Or use it for every agentic tool, including the built-in ones that name another provider:

.. code-block:: bash

    export TOOLUNIVERSE_LLM_CONFIG_MODE=env_override
    export TOOLUNIVERSE_LLM_DEFAULT_PROVIDER=TRUSTEDROUTER
    export TOOLUNIVERSE_LLM_MODEL_DEFAULT=z-ai/glm-5.3

Unpublished or sensitive data
-----------------------------

Set ``model_id`` to ``trustedrouter/confidential`` to use only routes with attested provider compute, provider-side encryption and zero data retention. Other models follow the data policy of the provider that serves them.

By default a tool that cannot start with its own provider moves on to the other providers in the fallback chain. To keep prompts on TrustedRouter only, also set ``"use_global_fallback": False`` in ``configs``.

Fallback and limits
-------------------

TrustedRouter is the last entry in the default fallback chain, so setting only ``TRUSTEDROUTER_API_KEY`` is enough for the agentic tools to run.

``TRUSTEDROUTER_DEFAULT_MODEL_LIMITS`` and ``TRUSTEDROUTER_MAX_TOKENS_BY_MODEL`` work like their OpenRouter counterparts in :doc:`openrouter_support`. Requests are labelled ``ToolUniverse``; set ``TRUSTEDROUTER_SITE_NAME`` to use another name.
