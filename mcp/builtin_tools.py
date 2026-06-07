"""
Built-in MCP tools: web_search, web_fetch.

Always available — no external MCP server needed.
Registered into the global MCP tools cache by connect_mcp_servers().
"""

from __future__ import annotations

import json, re
from typing import Any

import httpx

# ── OpenAI function calling tool definitions ──

BUILTIN_TOOL_DEFS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "mcp_builtin__web_search",
            "description": (
                "Search the web for current information. "
                "Returns titles, snippets, and URLs. "
                "Use when you need up-to-date facts beyond your knowledge cutoff."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The search query. Be specific.",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Max results (default 5, max 10).",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mcp_builtin__web_fetch",
            "description": (
                "Fetch and extract the main text from a web page URL. "
                "Use after web_search to read a page in detail."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Full URL of the page to fetch.",
                    },
                    "max_length": {
                        "type": "integer",
                        "description": "Max chars (default 4000, max 8000).",
                        "default": 4000,
                    },
                },
                "required": ["url"],
            },
        },
    },
]

# ── DuckDuckGo search ──

def _ddg_search(query: str, max_results: int = 5) -> list[dict[str, str]]:
    """Search DuckDuckGo. Uses library if available, falls back to HTML parse."""
    try:
        from duckduckgo_search import DDGS
        results = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                results.append({
                    "title": r.get("title", ""),
                    "snippet": r.get("body", ""),
                    "url": r.get("href", ""),
                })
        return results
    except Exception:
        return _ddg_fallback(query, max_results)


def _ddg_fallback(query: str, max_results: int = 5) -> list[dict[str, str]]:
    """Fallback: parse DuckDuckGo Lite HTML directly."""
    results: list[dict[str, str]] = []
    try:
        with httpx.Client(timeout=httpx.Timeout(15.0)) as client:
            r = client.get(
                "https://lite.duckduckgo.com/lite/",
                params={"q": query},
                headers={"User-Agent": "chatgpt-cli/1.0"},
            )
            r.raise_for_status()
            html = r.text

        from html.parser import HTMLParser

        class DDGParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.results: list[dict[str, str]] = []
                self._in_link = False
                self._in_snippet = False
                self._current: dict[str, str] = {}
                self._href = ""

            def handle_starttag(self, tag, attrs):
                d = dict(attrs)
                if tag == "a" and "result-link" in d.get("class", ""):
                    self._in_link = True
                    self._current = {"title": "", "snippet": "", "url": ""}
                    self._href = d.get("href", "")
                elif tag == "td" and "result-snippet" in d.get("class", ""):
                    self._in_snippet = True

            def handle_data(self, data):
                if self._in_link:
                    self._current["title"] += data
                elif self._in_snippet:
                    self._current["snippet"] += data

            def handle_endtag(self, tag):
                if tag == "a" and self._in_link:
                    self._in_link = False
                elif tag == "td" and self._in_snippet:
                    self._in_snippet = False
                    self._current["url"] = self._href
                    if self._current.get("title", "").strip():
                        self.results.append(dict(self._current))
                    self._current = {}

        parser = DDGParser()
        parser.feed(html)
        results = parser.results[:max_results]
    except Exception:
        pass
    return results


# ── Web page fetching ──

def _fetch_page(url: str, max_length: int = 4000) -> dict[str, str]:
    """Fetch URL, extract and clean main text content."""
    try:
        with httpx.Client(timeout=httpx.Timeout(20.0)) as client:
            r = client.get(
                url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/125.0.0.0 Safari/537.36"
                    ),
                },
                follow_redirects=True,
            )
            r.raise_for_status()
            html = r.text
    except httpx.HTTPError as e:
        return {"title": "", "text": f"Failed to fetch: {e}", "url": url}

    # Extract title
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if m:
        title = m.group(1).strip()
        title = re.sub(r"&#(\d+);", lambda x: chr(int(x.group(1))), title)
        title = re.sub(r"&(amp|lt|gt|quot|apos|nbsp);",
                       lambda x: {"amp":"&","lt":"<","gt":">","quot":'"',"apos":"'","nbsp":" "}[x.group(1)], title)

    # Extract text
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "lxml")
        for tag in soup(["script","style","nav","header","footer","aside","noscript","iframe","form"]):
            tag.decompose()
        main = soup.find("main") or soup.find("article") or soup.find("div", class_=re.compile(r"content|article|post|body", re.I))
        text = (main or soup.body).get_text(separator="\n", strip=True) if (main or soup.body) else ""
    except Exception:
        text = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.S | re.I)
        text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()

    # Clean & truncate
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    text = "\n".join(lines)
    if len(text) > max_length:
        text = text[:max_length] + f"\n\n... [{len(text) - max_length} more chars]"

    return {"title": title, "text": text, "url": url}


# ── Dispatcher ──

def execute_builtin_tool(tool_name: str, arguments: dict[str, Any]) -> str:
    """Execute a built-in tool. Returns JSON string result."""
    if tool_name == "web_search":
        query = arguments.get("query", "")
        max_results = min(int(arguments.get("max_results", 5)), 10)
        if not query:
            return json.dumps({"error": "query is required"})
        results = _ddg_search(query, max_results)
        return json.dumps({"query": query, "results": results},
                          ensure_ascii=False, indent=2)

    if tool_name == "web_fetch":
        url = arguments.get("url", "")
        max_length = min(int(arguments.get("max_length", 4000)), 8000)
        if not url:
            return json.dumps({"error": "url is required"})
        page = _fetch_page(url, max_length)
        return json.dumps(page, ensure_ascii=False, indent=2)

    return json.dumps({"error": f"Unknown builtin tool: {tool_name}"})
