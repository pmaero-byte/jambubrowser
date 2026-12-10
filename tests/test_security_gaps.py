"""Tests for the deterministic security-gap scanner."""

from __future__ import annotations

import asyncio

from backend.modules.security_gaps import Gap, Report, scan


def run(coro):
    return asyncio.run(coro)


class FakePage:
    def __init__(self, dom):
        self.dom = dom
        self.calls = 0

    async def evaluate(self, script, arg=None):
        self.calls += 1
        return self.dom


class FakeHeaders:
    def __init__(self, headers):
        self.headers = headers


class FakeSession:
    def __init__(self, *, url="http://127.0.0.1:3000/app", headers=None,
                 dom=None, probes=None, mode="offline"):
        self.last_url = url
        self.page = FakePage(dom or {})
        self._headers = headers or {}
        self._probes = probes or {}
        self._mode = mode
        self.requests: list[str] = []

    def info(self):
        return {"network_policy": {"network_mode": self._mode}}

    async def _call_optional(self, name, *args, **kwargs):
        if name != "http_request":
            raise RuntimeError(name)
        url = args[1] if len(args) > 1 else kwargs.get("url", "")
        self.requests.append(url)
        if url.rstrip("/") == self.last_url.rstrip("/"):
            return {"status": 200, "headers": self._headers, "text": "<html></html>"}
        probe = self._probes.get(url)
        if probe is None:
            return {"status": 404, "headers": {}, "text": "not found"}
        return probe


DOM = {
    "url": "http://127.0.0.1:3000/app",
    "title": "App",
    "forms": [{
        "action": "http://127.0.0.1:3000/login",
        "method": "post",
        "hasPassword": True,
        "hasCsrf": False,
        "passwordAutocomplete": ["current-password"],
    }],
    "mixed": [],
    "inlineHandlers": 2,
    "jsHrefs": 1,
    "blankNoOpener": 1,
    "unsandboxedIframes": 1,
    "storage": ["localStorage:auth_token"],
    "passwordInputs": 1,
    "cookieLength": 12,
}


class TestPassiveScan:
    def test_missing_headers_and_dom_gaps_are_reported(self):
        session = FakeSession(dom=DOM)
        report = run(scan(session, probe=False))
        ids = {g["id"] for g in report["gaps"]}
        assert "csp.missing" in ids
        assert "csp.unsafe" not in ids
        assert "form.0.csrf" in ids
        assert "dom.inline_handlers" in ids
        assert "dom.iframe_sandbox" in ids
        assert "storage.token" in ids
        assert report["counts"]["high"] >= 1
        assert report["counts"]["critical"] >= 1  # password form posts over http

    def test_clean_headers_reduce_the_report(self):
        headers = {
            "content-security-policy": "default-src 'self'; frame-ancestors 'none'",
            "strict-transport-security": "max-age=31536000",
            "x-content-type-options": "nosniff",
            "referrer-policy": "strict-origin-when-cross-origin",
            "permissions-policy": "camera=()",
        }
        session = FakeSession(
            url="https://app.example.com/",
            headers=headers,
            dom={**DOM, "url": "https://app.example.com/", "forms": [],
                 "inlineHandlers": 0, "jsHrefs": 0, "blankNoOpener": 0,
                 "unsandboxedIframes": 0, "storage": [], "passwordInputs": 0},
            mode="online",
        )
        report = run(scan(session, probe=False))
        ids = {g["id"] for g in report["gaps"]}
        assert "csp.missing" not in ids
        assert "hsts.missing" not in ids
        assert report["grade"] in ("A", "B")

    def test_password_over_http_is_high(self):
        session = FakeSession(dom={**DOM, "url": "http://127.0.0.1:3000/app"})
        report = run(scan(session, probe=False))
        assert any(g["id"] == "page.password_http" and g["severity"] == "high"
                   for g in report["gaps"])

    def test_mixed_content_is_high(self):
        session = FakeSession(dom={**DOM, "mixed": ["http://cdn.example.com/app.js"]})
        report = run(scan(session, probe=False))
        assert any(g["id"] == "mixed_content" and g["severity"] == "high"
                   for g in report["gaps"])


class TestActiveProbes:
    def test_exposed_env_is_critical_and_listed_as_an_opening(self):
        session = FakeSession(dom=DOM, probes={
            "http://127.0.0.1:3000/.env": {
                "status": 200, "headers": {}, "text": "SECRET_KEY=abc\nDB_PASSWORD=x",
            },
        })
        report = run(scan(session, probe=True))
        assert any(g["id"] == "exposed.env" and g["severity"] == "critical"
                   for g in report["gaps"])
        assert any(o["path"] == "/.env" for o in report["openings"])
        assert len(session.requests) > 2

    def test_probe_false_sends_no_extra_requests(self):
        session = FakeSession(dom=DOM, probes={})
        run(scan(session, probe=False))
        # One document request; no probe paths.
        assert len(session.requests) == 1

    def test_probe_defaults_on_for_local_modes(self):
        session = FakeSession(dom=DOM, mode="offline", probes={})
        report = run(scan(session))
        assert report["probe"] is True

    def test_probe_defaults_off_for_online(self):
        session = FakeSession(dom=DOM, mode="online", probes={})
        report = run(scan(session))
        assert report["probe"] is False


class TestReport:
    def test_score_and_grade_are_deterministic(self):
        report = Report(url="http://x/")
        report.add(Gap("a", "critical", "A", "e", "r"))
        report.add(Gap("b", "high", "B", "e", "r"))
        out = report.to_dict()
        assert out["score"] == 55
        assert out["grade"] == "F"
        assert out["counts"]["critical"] == 1
        assert out["counts"]["high"] == 1

    def test_duplicate_ids_are_ignored(self):
        report = Report()
        report.add(Gap("same", "low", "A", "e", "r"))
        report.add(Gap("same", "critical", "B", "e", "r"))
        assert len(report.gaps) == 1
        assert report.gaps[0].severity == "low"
