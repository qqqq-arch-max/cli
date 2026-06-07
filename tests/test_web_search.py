"""Tests for built-in web_search and web_fetch tools."""

import json
import pytest
from unittest.mock import patch, MagicMock
from mcp.builtin_tools import (
    execute_builtin_tool, _ddg_fallback, _fetch_page,
    BUILTIN_TOOL_DEFS,
)


class TestToolDefinitions:
    def test_two_tools_defined(self):
        assert len(BUILTIN_TOOL_DEFS) == 2

    def test_web_search_has_required_fields(self):
        tool = BUILTIN_TOOL_DEFS[0]
        assert tool["type"] == "function"
        fn = tool["function"]
        assert fn["name"] == "mcp_builtin__web_search"
        assert "query" in fn["parameters"]["required"]

    def test_web_fetch_has_required_fields(self):
        tool = BUILTIN_TOOL_DEFS[1]
        fn = tool["function"]
        assert fn["name"] == "mcp_builtin__web_fetch"
        assert "url" in fn["parameters"]["required"]


class TestWebSearch:
    def test_no_query_returns_error(self):
        result = execute_builtin_tool("web_search", {})
        data = json.loads(result)
        assert "error" in data

    @patch("mcp.builtin_tools._ddg_search")
    def test_with_query_returns_results(self, mock_search):
        mock_search.return_value = [
            {"title": "Test", "snippet": "A result", "url": "https://x.com"},
        ]
        result = execute_builtin_tool("web_search", {"query": "test"})
        data = json.loads(result)
        assert data["query"] == "test"
        assert len(data["results"]) == 1
        assert data["results"][0]["title"] == "Test"

    @patch("mcp.builtin_tools._ddg_search")
    def test_results_is_valid_json(self, mock_search):
        mock_search.return_value = []
        result = execute_builtin_tool("web_search", {"query": "xyz"})
        try:
            json.loads(result)
        except json.JSONDecodeError:
            pytest.fail("web_search output is not valid JSON")

    def test_ddg_fallback_returns_list(self):
        results = _ddg_fallback("hello world", max_results=3)
        assert isinstance(results, list)


class TestWebFetch:
    def test_no_url_returns_error(self):
        result = execute_builtin_tool("web_fetch", {})
        data = json.loads(result)
        assert "error" in data

    @patch("mcp.builtin_tools.httpx.Client")
    def test_fetch_page_extracts_text(self, mock_client_cls):
        mock_client = MagicMock()
        mock_resp = MagicMock()
        mock_resp.text = (
            "<html><head><title>Test</title></head>"
            "<body><p>Hello world</p></body></html>"
        )
        mock_resp.raise_for_status = MagicMock()
        mock_client.get.return_value = mock_resp
        mock_client_cls.return_value.__enter__.return_value = mock_client

        result = _fetch_page("https://example.com", max_length=2000)
        assert result["title"] == "Test"
        assert "Hello world" in result["text"]

    @patch("mcp.builtin_tools.httpx.Client")
    def test_fetch_page_truncates(self, mock_client_cls):
        mock_client = MagicMock()
        mock_resp = MagicMock()
        mock_resp.text = "<html><body><p>" + ("x" * 5000) + "</p></body></html>"
        mock_resp.raise_for_status = MagicMock()
        mock_client.get.return_value = mock_resp
        mock_client_cls.return_value.__enter__.return_value = mock_client

        result = _fetch_page("https://example.com", max_length=100)
        assert len(result["text"]) <= 100 + 50  # some slack for truncation note

    @patch("mcp.builtin_tools.httpx.Client")
    def test_fetch_page_http_error(self, mock_client_cls):
        mock_client = MagicMock()
        import httpx
        mock_client.get.side_effect = httpx.HTTPError("Connection refused")
        mock_client_cls.return_value.__enter__.return_value = mock_client

        result = _fetch_page("https://invalid.example.com")
        assert "Failed to fetch" in result["text"]


class TestDispatcher:
    def test_unknown_tool(self):
        result = execute_builtin_tool("nonexistent", {})
        data = json.loads(result)
        assert "error" in data
        assert "Unknown" in data["error"]
