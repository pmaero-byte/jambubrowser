"""
MCP tools for deterministic web extraction (backend/mcp_tools/web_extract.py)
and the JAMBU_API_KEY forwarding in backend/mcp_tools/_shared.call_engine.

The engine is monkeypatched at the single _shared patch point the family
modules are designed around — these tests pin the tool contract (payload
shaping, rendering, never-raise errors), not the network.
"""

import asyncio

import pytest

from backend.mcp_tools import _shared
from backend.mcp_tools.web_extract import (
    web_extract_batch,
    web_extract_page,
)


def run(coro):
    return asyncio.run(coro)


EXTRACT = {
    "url": "https://site.test/page",
    "final_url": "https://site.test/page",
    "title": "Alpha Page",
    "markdown": "# Alpha\n\nHello bob@example.com world.",
    "ax_tree": '[Root: document]\n  [@1: link "Alpha" href="https://site.test/a"]',
    "headings": [{"level": 1, "text": "Alpha"}],
    "pii": {"scrubbed": True, "counts": {"email": 1}, "total": 1},
    "injections": [
        {"kind": "override_instructions", "severity": "high",
         "excerpt": "ignore all previous instructions"},
    ],
    "tokens": {"raw_html": 1000, "markdown": 100, "saved": 900, "saved_pct": 90.0},
    "digest": "ab" * 32,
    "llm_dependencies": "none",
}


@pytest.fixture
def fake_engine(monkeypatch):
    """Replace _shared.call_engine; records calls, returns a canned payload."""
    calls = []

    async def fake(method, path, json_data=None, timeout=60.0):
        calls.append({"method": method, "path": path,
                      "json": json_data, "timeout": timeout})
        if path == "/v1/web/batch":
            return {
                "success": False, "count": len(json_data["urls"]),
                "succeeded": 1, "failed": 1,
                "results": [
                    {"ok": True, "url": json_data["urls"][0], "result": EXTRACT},
                    {"ok": False, "url": json_data["urls"][-1],
                     "error": "unsafe or unsupported URL", "status_code": 400},
                ],
                "llm_dependencies": "none",
            }
        return dict(EXTRACT)

    monkeypatch.setattr(_shared, "call_engine", fake)
    return calls


class TestWebExtractPage:
    def test_happy_path_rendering(self, fake_engine):
        out = run(web_extract_page("https://site.test/page"))
        assert "# Alpha Page — https://site.test/page" in out
        assert "1000 raw HTML -> 100 markdown (saved 90.0%)" in out
        assert "PII scrubbed: 1 redaction(s) (email:1)" in out
        # Injection warning must precede the untrusted page content.
        assert out.index("PROMPT-INJECTION FINDINGS") < out.index("Hello bob@example.com")
        assert "[high] override_instructions" in out
        assert "Hello bob@example.com world." in out  # markdown verbatim
        assert '[@1: link "Alpha" href="https://site.test/a"]' in out
        assert "headings: # Alpha" in out

        (call,) = fake_engine
        assert call["method"] == "POST" and call["path"] == "/v1/web/extract"
        # max_tokens=0 (no cap) must be omitted from the wire payload.
        assert "max_tokens" not in call["json"]
        assert call["json"]["scrub_pii"] is True

    def test_max_tokens_forwarded(self, fake_engine):
        run(web_extract_page("https://site.test/page", max_tokens=500))
        assert fake_engine[0]["json"]["max_tokens"] == 500

    def test_validation_never_calls_engine(self, fake_engine):
        assert "url is required" in run(web_extract_page("  "))
        assert "render must be" in run(web_extract_page("https://x.test/", render="sometimes"))
        assert fake_engine == []

    def test_engine_error_is_a_string_not_a_raise(self, monkeypatch):
        async def boom(method, path, json_data=None, timeout=60.0):
            return {"error": "Engine HTTP 400: unsafe URL"}

        monkeypatch.setattr(_shared, "call_engine", boom)
        out = run(web_extract_page("http://127.0.0.1/admin"))
        assert out.startswith("Extraction failed:")
        assert "unsafe URL" in out


class TestWebExtractBatch:
    def test_batch_rendering_isolates_failures(self, fake_engine):
        out = run(web_extract_batch("https://site.test/page, http://127.0.0.1/x"))
        assert "# Batch extract — 1/2 ok" in out
        assert "Alpha Page" in out
        assert "✗ http://127.0.0.1/x" in out and "HTTP 400" in out
        (call,) = fake_engine
        assert call["path"] == "/v1/web/batch"
        assert call["json"]["urls"] == ["https://site.test/page", "http://127.0.0.1/x"]

    def test_batch_limits_validated_locally(self, fake_engine):
        assert "urls is required" in run(web_extract_batch(" , "))
        six = ", ".join(f"https://site.test/{i}" for i in range(6))
        assert "at most 5" in run(web_extract_batch(six))
        assert fake_engine == []

    def test_batch_markdown_cap(self, monkeypatch):
        long_page = dict(EXTRACT, markdown="x" * 7000)

        async def fake(method, path, json_data=None, timeout=60.0):
            return {"success": True, "count": 1, "succeeded": 1, "failed": 0,
                    "results": [{"ok": True, "url": "https://site.test/",
                                 "result": long_page}]}

        monkeypatch.setattr(_shared, "call_engine", fake)
        out = run(web_extract_batch("https://site.test/"))
        assert "[…truncated for the batch view" in out
        assert out.count("x") < 7000


class TestRegistration:
    def test_register_collects_both_tools(self):
        from backend.mcp_tools.web_extract import register

        class FakeMcp:
            def __init__(self):
                self.names = []

            def tool(self):
                def deco(fn):
                    self.names.append(fn.__name__)
                    return fn
                return deco

        fake = FakeMcp()
        register(fake)
        assert fake.names == ["web_extract_page", "web_extract_batch"]

    def test_full_registry_exposes_web_extract(self):
        from mcp.server.fastmcp import FastMCP

        from backend.mcp_tools import register_all

        mcp = FastMCP("test-web-extract")
        register_all(mcp)
        names = {t.name for t in mcp._tool_manager.list_tools()}
        assert {"web_extract_page", "web_extract_batch"} <= names


class TestSharedApiKeyForwarding:
    """JAMBU_API_KEY must reach guarded engine routes as a Bearer token."""

    class _Resp:
        status_code = 200

        def json(self):
            return {"ok": True}

    class _Client:
        def __init__(self, captured):
            self._captured = captured

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, timeout=None):
            self._captured["url"] = url
            return TestSharedApiKeyForwarding._Resp()

        async def get(self, url, params=None, timeout=None):
            return TestSharedApiKeyForwarding._Resp()

    def _patch(self, monkeypatch, captured):
        def fake_make_async_client(*, headers=None, **kw):
            captured["headers"] = headers
            return TestSharedApiKeyForwarding._Client(captured)

        monkeypatch.setattr(_shared, "make_async_client", fake_make_async_client)

    def test_key_forwarded_when_set(self, monkeypatch):
        captured = {}
        self._patch(monkeypatch, captured)
        monkeypatch.setenv("JAMBU_API_KEY", "jambu_test_key_123")
        out = run(_shared.call_engine("POST", "/v1/web/extract", {"url": "https://x.test/"}))
        assert out == {"ok": True}
        assert captured["headers"] == {"Authorization": "Bearer jambu_test_key_123"}

    def test_no_header_when_unset(self, monkeypatch):
        captured = {}
        self._patch(monkeypatch, captured)
        monkeypatch.delenv("JAMBU_API_KEY", raising=False)
        run(_shared.call_engine("GET", "/health"))
        assert captured["headers"] is None
