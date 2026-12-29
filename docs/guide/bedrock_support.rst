AWS Bedrock Support
===================

ToolUniverse agentic tools can use Amazon Bedrock models through the
Bedrock Runtime Converse API.

Configuration
-------------

Install the optional AWS SDK dependency:

.. code-block:: bash

   pip install "tooluniverse[bedrock]"

Set AWS credentials using any boto3-supported method, such as environment
variables, an AWS profile, or an instance/task role. Bedrock has no API key of
its own: boto3 resolves the credentials.

Then set the region:

.. code-block:: bash

   export BEDROCK_REGION=us-east-1

``BEDROCK_REGION`` is also what tells ToolUniverse that Bedrock is available.
Agentic tools are held back when no LLM provider is configured, and
``BEDROCK_REGION`` is the variable that releases them for Bedrock.
``AWS_REGION`` does not: it is set on practically every AWS host and by anyone
whose code talks to S3, so reading it that way would offer the agentic tools to
people with no Bedrock access at all. Once a tool is configured with
``api_type: "BEDROCK"``, the client will still take its region from
``AWS_REGION``, ``AWS_DEFAULT_REGION`` or the AWS profile.

Use ``api_type: "BEDROCK"`` and a Bedrock model ID or inference profile ID:

.. code-block:: json

   {
     "name": "bedrock_reasoning_tool",
     "type": "AgenticTool",
     "prompt": "Answer this question: {question}",
     "input_arguments": ["question"],
     "api_type": "BEDROCK",
     "model_id": "anthropic.claude-3-5-sonnet-20240620-v1:0",
     "parameter": {
       "type": "object",
       "properties": {
         "question": {"type": "string"}
       },
       "required": ["question"]
     }
   }

Supported Environment Variables
-------------------------------

``BEDROCK_REGION``
   The Bedrock region, and the variable that makes the agentic tools available
   for Bedrock. Takes precedence over the AWS region variables.

``AWS_REGION`` or ``AWS_DEFAULT_REGION``
   Region used when ``BEDROCK_REGION`` is not set.

``AWS_PROFILE``
   Optional named AWS profile, read by boto3. Its configured region is used when
   no region environment variable is set.

``BEDROCK_MAX_TOKENS_BY_MODEL``
   Optional JSON mapping of model ID or model prefix to default max output
   tokens. Example: ``{"anthropic.claude": 4096}``. A cross-region inference
   profile ID such as ``us.anthropic.claude-3-5-sonnet-20240620-v1:0``, and an
   application inference profile ARN, match an entry written for either the
   profile ID or the plain model ID behind it; the profile spelling is tried
   first.

``BEDROCK_DEFAULT_MODEL_LIMITS``
   Optional JSON mapping that extends or overrides ToolUniverse's built-in
   model-family defaults.

Notes
-----

Bedrock authentication is delegated to boto3, so static access keys are not
required when the runtime already has an IAM role or AWS profile. The selected
AWS identity must have permission for ``bedrock:InvokeModel`` and
``bedrock:InvokeModelWithResponseStream`` on the requested model or inference
profile, and model access must be enabled for the model in the Bedrock console.

The Converse API has no structured-output mode. A tool with
``"return_json": true`` asks the model for JSON in the system prompt, so the
result is the model's best effort rather than a format the service enforces.

``"response_format"`` (the per-call custom format other providers accept) is
ignored for Bedrock, and a warning is logged when one is passed.

When a Bedrock call fails -- no credentials, model access not enabled, a
throttle -- the tool returns an error naming the cause rather than raising.
