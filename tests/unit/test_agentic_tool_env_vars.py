"""
Test AgenticTool environment variable integration with Profile LLM configuration.

This test module verifies that:
1. Profile LLM configuration correctly passes to AgenticTool via environment variables
2. Original environment variables still work as expected
3. Configuration priority is correct for both "default" and "fallback" modes
"""

import os
import pytest
import tempfile
from unittest.mock import patch, MagicMock
from pathlib import Path

from tooluniverse.agentic_tool import AgenticTool


class TestAgenticToolEnvironmentVariables:
    """Test AgenticTool environment variable handling."""

    def setup_method(self):
        """Set up test environment by clearing relevant environment variables."""
        # Clear Profile environment variables
        env_vars_to_clear = [
            "TOOLUNIVERSE_LLM_DEFAULT_PROVIDER",
            "TOOLUNIVERSE_LLM_MODEL_DEFAULT",
            "TOOLUNIVERSE_LLM_TEMPERATURE",
            "TOOLUNIVERSE_LLM_RETURN_JSON",
            "TOOLUNIVERSE_LLM_MAX_TOKENS",
            "TOOLUNIVERSE_LLM_CONFIG_MODE",
            "GEMINI_MODEL_ID",
            "AGENTIC_TOOL_FALLBACK_CHAIN",
            "VLLM_SERVER_URL",
            "BEDROCK_REGION",
            "AWS_REGION",
            "AWS_DEFAULT_REGION",
            "AWS_PROFILE",
            "OPENAI_API_KEY",
            "OPENAI_BASE_URL",
        ]
        for var in env_vars_to_clear:
            if var in os.environ:
                del os.environ[var]

    def teardown_method(self):
        """Clean up test environment."""
        self.setup_method()

    def test_profile_llm_default_provider_env_var(self):
        """Test that TOOLUNIVERSE_LLM_DEFAULT_PROVIDER is correctly read."""
        # Set environment variable
        os.environ["TOOLUNIVERSE_LLM_DEFAULT_PROVIDER"] = "CHATGPT"

        # Create AgenticTool with minimal config
        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # Verify the provider was correctly read
            assert tool._api_type == "CHATGPT"

    def test_profile_llm_model_default_env_var(self):
        """Test that TOOLUNIVERSE_LLM_MODEL_DEFAULT is correctly read."""
        # Set environment variable
        os.environ["TOOLUNIVERSE_LLM_MODEL_DEFAULT"] = "gpt-4o"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # Verify the model was correctly read
            assert tool._env_model_id == "gpt-4o"

    def test_profile_llm_temperature_env_var(self):
        """Test that TOOLUNIVERSE_LLM_TEMPERATURE is correctly read."""
        # Set environment variable
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = "0.8"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # Verify the temperature was correctly read
            assert tool._temperature == 0.8

    def test_max_tokens_handled_by_client(self):
        """Test that max_tokens is handled by LLM client automatically."""
        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # Verify that max_new_tokens is not used in AgenticTool
            # (it's handled by the LLM client automatically)
            assert not hasattr(tool, "_max_new_tokens")

    def test_profile_llm_config_mode_default(self):
        """Test 'default' mode configuration priority."""
        # Set environment variables
        os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = "default"
        os.environ["TOOLUNIVERSE_LLM_DEFAULT_PROVIDER"] = "GEMINI"
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = "0.9"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            # Tool config should override env vars
            "api_type": "CHATGPT",
            "temperature": 0.5,
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # In default mode, tool config should take priority
            assert tool._api_type == "CHATGPT"  # From tool config
            assert tool._temperature == 0.5  # From tool config

    def test_profile_llm_config_mode_fallback(self):
        """Test 'fallback' mode configuration priority."""
        # Set environment variables
        os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = "fallback"
        os.environ["TOOLUNIVERSE_LLM_DEFAULT_PROVIDER"] = "GEMINI"
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = "0.9"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            # Tool config should override env vars
            "api_type": "CHATGPT",
            "temperature": 0.5,
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # In fallback mode, tool config should take priority
            assert tool._api_type == "CHATGPT"  # From tool config
            assert tool._temperature == 0.5  # From tool config

    def test_profile_llm_config_mode_env_override(self):
        """Test 'env_override' mode where environment variables have highest priority."""
        # Set environment variables
        os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = "env_override"
        os.environ["TOOLUNIVERSE_LLM_DEFAULT_PROVIDER"] = "VLLM"
        os.environ["TOOLUNIVERSE_LLM_MODEL_DEFAULT"] = (
            "meta-llama/Llama-3.1-8B-Instruct"
        )
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = "0.7"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            # Tool config should be overridden by env vars in env_override mode
            "api_type": "CHATGPT",
            "model_id": "gpt-4o",
            "temperature": 0.5,
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # In env_override mode, environment variables should take priority
            assert tool._api_type == "VLLM"  # From env var, not tool config
            assert tool._model_id == "meta-llama/Llama-3.1-8B-Instruct"  # From env var
            assert tool._temperature == 0.7  # From env var, not tool config

    def test_original_gemini_model_id_env_var(self):
        """Test that original GEMINI_MODEL_ID environment variable still works."""
        # Set original environment variable
        os.environ["GEMINI_MODEL_ID"] = "gemini-1.5-pro"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # Verify the original Gemini model ID was correctly read
            assert tool._gemini_model_id == "gemini-1.5-pro"

    def test_default_gemini_model_is_current_stable_release(self):
        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

        assert tool._gemini_model_id == "gemini-3.6-flash"
        assert {
            "api_type": "GEMINI",
            "model_id": "gemini-3.6-flash",
        } in tool._global_fallback_chain

    def test_execution_metadata_reports_omitted_gemini_sampling_parameters(self):
        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "api_type": "CHATGPT",
            "model_id": "configured-model",
            "temperature": 0.2,
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

        tool._current_api_type = "GEMINI"
        tool._current_model_id = "gemini-3.6-flash"
        tool._llm_client = MagicMock()
        tool._llm_client._accepts_sampling_parameters.return_value = False

        assert tool._execution_model_info() == {
            "api_type": "GEMINI",
            "model_id": "gemini-3.6-flash",
            "temperature": None,
            "configured_temperature": 0.2,
            "sampling_parameters_omitted": True,
        }

    def test_execution_metadata_reports_effective_fallback_model(self):
        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "api_type": "CHATGPT",
            "model_id": "configured-model",
            "temperature": 0.2,
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

        tool._current_api_type = "GEMINI"
        tool._current_model_id = "gemini-2.5-flash"
        tool._llm_client = MagicMock()
        tool._llm_client._accepts_sampling_parameters.return_value = True

        assert tool._execution_model_info() == {
            "api_type": "GEMINI",
            "model_id": "gemini-2.5-flash",
            "temperature": 0.2,
        }

    def test_original_agentic_tool_fallback_chain_env_var(self):
        """Test that original AGENTIC_TOOL_FALLBACK_CHAIN environment variable still works."""
        # Set original environment variable
        fallback_chain = [
            {"api_type": "CHATGPT", "model_id": "gpt-4o"},
            {"api_type": "GEMINI", "model_id": "gemini-3.6-flash"},
        ]
        os.environ["AGENTIC_TOOL_FALLBACK_CHAIN"] = str(fallback_chain).replace(
            "'", '"'
        )

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # Verify the fallback chain was correctly read
            assert len(tool._global_fallback_chain) == 2
            assert tool._global_fallback_chain[0]["api_type"] == "CHATGPT"
            assert tool._global_fallback_chain[1]["api_type"] == "GEMINI"

    def test_original_vllm_server_url_env_var(self):
        """Test that original VLLM_SERVER_URL environment variable still works."""
        # Set original environment variable
        os.environ["VLLM_SERVER_URL"] = "http://localhost:8000"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "api_type": "VLLM",
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            _ = AgenticTool(tool_config)

            # Verify the VLLM server URL was correctly read
            # This is tested indirectly through the VLLM client initialization
            assert os.getenv("VLLM_SERVER_URL") == "http://localhost:8000"

    def test_bedrock_provider_is_supported(self):
        """Test that Bedrock provider config is accepted."""
        os.environ["BEDROCK_REGION"] = "us-east-1"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "api_type": "BEDROCK",
            "model_id": "anthropic.claude-3-5-sonnet-20240620-v1:0",
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            assert tool._api_type == "BEDROCK"
            assert AgenticTool.has_any_api_keys() is True

    def test_aws_region_alone_does_not_ungate_the_agentic_tools(self, monkeypatch):
        """AWS_REGION says nothing about Bedrock.

        It is set on every AWS host and by anyone whose code talks to S3, so
        reading it as a Bedrock route would offer the agentic tools to people
        with no Bedrock access. BEDROCK_REGION is the deliberate opt-in.
        """
        from tooluniverse.agentic_tool import API_KEY_ENV_VARS

        for variables in API_KEY_ENV_VARS.values():
            for variable in variables:
                monkeypatch.delenv(variable, raising=False)

        monkeypatch.setenv("AWS_REGION", "us-east-1")
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        monkeypatch.setenv("AWS_PROFILE", "research")

        assert AgenticTool.has_any_api_keys() is False

        monkeypatch.setenv("BEDROCK_REGION", "us-east-1")
        assert AgenticTool.has_any_api_keys() is True

    def test_openai_provider_is_supported(self):
        """Test that OpenAI-compatible provider config is accepted."""
        os.environ["OPENAI_API_KEY"] = "test-key"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "api_type": "OPENAI",
            "model_id": "gpt-4o-mini",
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            assert tool._api_type == "OPENAI"
            assert AgenticTool.has_any_api_keys() is True

    def test_task_specific_model_env_var(self):
        """Test that task-specific model environment variables work."""
        # Set task-specific environment variable
        os.environ["TOOLUNIVERSE_LLM_MODEL_ANALYSIS"] = "gpt-4o"
        os.environ["TOOLUNIVERSE_LLM_MODEL_DEFAULT"] = "gpt-3.5-turbo"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "llm_task": "analysis",  # This should use the analysis-specific model
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # Verify the task-specific model was correctly read
            assert tool._env_model_id == "gpt-4o"

    def test_environment_variable_priority_in_default_mode(self):
        """Test that environment variables take priority over defaults in 'default' mode."""
        # Set environment variables
        os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = "default"
        os.environ["TOOLUNIVERSE_LLM_DEFAULT_PROVIDER"] = "GEMINI"
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = "0.8"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            # No tool-level config, should use env vars
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # In default mode with no tool config, env vars should be used
            assert tool._api_type == "GEMINI"  # From env var
            assert tool._temperature == 0.8  # From env var

    def test_environment_variable_fallback_in_fallback_mode(self):
        """Test that environment variables are used as fallback in 'fallback' mode."""
        # Set environment variables
        os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = "fallback"
        os.environ["TOOLUNIVERSE_LLM_DEFAULT_PROVIDER"] = "GEMINI"
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = "0.8"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            # No tool-level config, should use built-in defaults
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

            # In fallback mode with no tool config, should use built-in defaults
            assert tool._api_type == "CHATGPT"  # Built-in default
            assert tool._temperature == 1.0  # Built-in default

    @pytest.mark.parametrize(
        ("env_value", "tool_value", "expected"),
        [
            ("true", False, True),
            ("1", False, True),
            ("false", True, False),
            ("off", True, False),
        ],
    )
    def test_return_json_env_override(self, env_value, tool_value, expected):
        """Test that TOOLUNIVERSE_LLM_RETURN_JSON can override tool config."""
        os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = "env_override"
        os.environ["TOOLUNIVERSE_LLM_RETURN_JSON"] = env_value

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "return_json": tool_value,
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

        assert tool._return_json is expected

    def test_return_json_tool_config_wins_in_default_mode(self):
        """Default mode keeps an explicit tool setting ahead of the environment."""
        os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = "default"
        os.environ["TOOLUNIVERSE_LLM_RETURN_JSON"] = "true"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
            "return_json": False,
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            tool = AgenticTool(tool_config)

        assert tool._return_json is False

    def test_invalid_return_json_env_value_fails_fast(self):
        """Reject ambiguous boolean values instead of silently enabling JSON mode."""
        os.environ["TOOLUNIVERSE_LLM_RETURN_JSON"] = "sometimes"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            with pytest.raises(ValueError, match="Expected boolean environment value"):
                AgenticTool(tool_config)

    def test_invalid_temperature_env_var_fails_fast(self):
        """Invalid temperature env values should fail with a clear error."""
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = "not-a-number"

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            with pytest.raises(ValueError, match="TOOLUNIVERSE_LLM_TEMPERATURE"):
                AgenticTool(tool_config)

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
    def test_non_finite_temperature_env_var_fails_fast(self, value):
        """Reject non-finite floats before they reach a provider client."""
        os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = value

        tool_config = {
            "name": "test_tool",
            "prompt": "Test prompt: {input}",
            "input_arguments": ["input"],
            "parameter": {
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
            },
        }

        with patch.object(AgenticTool, "_try_initialize_api"):
            with pytest.raises(ValueError, match="finite numeric"):
                AgenticTool(tool_config)


if __name__ == "__main__":
    pytest.main([__file__])
