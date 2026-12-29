"""Unit tests for MetaCycTool."""

import pytest
from unittest.mock import patch, MagicMock

from tooluniverse.metacyc_tool import MetaCycTool


class TestMetaCycTool:
    """Test suite for MetaCycTool."""

    @pytest.fixture
    def tool(self):
        """A tool past the BioCyc login.

        A BioCyc account is optional -- its web services answer anonymous
        requests -- but the login still runs before argument checks when
        credentials are configured, so the argument tests bypass it here.
        """
        tool = MetaCycTool({"timeout": 10})
        with patch.object(tool, "_ensure_login", return_value=None):
            yield tool

    def test_without_credentials_the_arguments_are_still_checked(self, monkeypatch):
        """No account is no reason to stop: BioCyc answers anonymously."""
        monkeypatch.delenv("BIOCYC_EMAIL", raising=False)
        monkeypatch.delenv("BIOCYC_PASSWORD", raising=False)
        result = MetaCycTool({"timeout": 10}).run({"operation": "search_pathways"})
        assert result["status"] == "error"
        assert "query" in result["error"]
        assert "BIOCYC_EMAIL" not in result["error"]

    def test_missing_query(self, tool):
        """Test error when query is missing for search."""
        result = tool.run({"operation": "search_pathways"})
        assert result["status"] == "error"
        assert "query" in result["error"]

    def test_missing_pathway_id(self, tool):
        """Test error when pathway_id is missing."""
        result = tool.run({"operation": "get_pathway"})
        assert result["status"] == "error"
        assert "pathway_id" in result["error"]

    def test_missing_compound_id(self, tool):
        """Test error when compound_id is missing."""
        result = tool.run({"operation": "get_compound"})
        assert result["status"] == "error"
        assert "compound_id" in result["error"]

    def test_missing_reaction_id(self, tool):
        """Test error when reaction_id is missing."""
        result = tool.run({"operation": "get_reaction"})
        assert result["status"] == "error"
        assert "reaction_id" in result["error"]

    def test_unknown_operation(self, tool):
        """Test error for unknown operation."""
        result = tool.run({"operation": "invalid_op"})
        assert result["status"] == "error"
        assert "Unknown operation" in result["error"]

    def test_get_pathway_success(self, tool):
        """Test successful pathway retrieval."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.url = "https://websvc.biocyc.org/getxml?id=META:GLYCOLYSIS"
        mock_response.text = (
            '<?xml version="1.0"?><ptools-xml><Pathway frameid="GLYCOLYSIS">'
            "<common-name>glycolysis I</common-name></Pathway></ptools-xml>"
        )

        # Requests go through the logged-in session, not requests.get.
        with patch.object(tool.session, "get", return_value=mock_response):
            result = tool.run({"operation": "get_pathway", "pathway_id": "GLYCOLYSIS"})

        assert result["status"] == "success"
        assert result["data"]["pathway_id"] == "GLYCOLYSIS"
        assert "url" in result["data"]


class TestMetaCycToolInterface:
    """Test MetaCycTool through ToolUniverse interface."""

    def test_tool_registered(self, monkeypatch):
        """Test that MetaCycTool is properly registered."""
        from tooluniverse import ToolUniverse

        # The BioCyc credentials are optional, so these tools load without
        # them; they are set here only to cover the authenticated path too.
        monkeypatch.setenv("BIOCYC_EMAIL", "test@example.org")
        monkeypatch.setenv("BIOCYC_PASSWORD", "x")
        tu = ToolUniverse()
        tu.load_tools()

        assert hasattr(tu.tools, "MetaCyc_search_pathways")
        assert hasattr(tu.tools, "MetaCyc_get_pathway")
        assert hasattr(tu.tools, "MetaCyc_get_compound")
        assert hasattr(tu.tools, "MetaCyc_get_reaction")
