"""Tabs/popup registry, storage_state export/import and encrypted named profiles."""

from __future__ import annotations

import asyncio
import importlib.util
import json

import pytest

from backend.modules.browser_agent import BrowserAgentSession
from backend.modules.browser_agent_errors import SessionRefused


def run(coro):
    return asyncio.run(coro)


class TabFakeAdapter:
    def __init__(self):
        self.url = "https://example.com/"
        self.calls: list[tuple] = []
        self._tabs = [{"id": "tab1", "url": self.url, "title": "One"}]
        self._active = "tab1"
        self._counter = 1
        self.export = {
            "cookies": [
                {"name": "ok", "value": "secret-cookie", "domain": "example.com",
                 "path": "/"},
                {"name": "foreign", "value": "nope", "domain": "evil.test",
                 "path": "/"},
            ],
            "origins": [
                {"origin": "https://example.com",
                 "localStorage": [{"name": "token", "value": "secret-local"}]},
                {"origin": "https://evil.test",
                 "localStorage": [{"name": "x", "value": "y"}]},
            ],
        }
        self.imported: list[dict] = []

    async def goto(self, url):
        self.url = url

    async def current_url(self):
        return self._tabs_by_id()[self._active]["url"]

    def _tabs_by_id(self):
        return {t["id"]: t for t in self._tabs}

    async def snapshot(self):
        return {"url": self.url, "title": "Page", "text": "body",
                "elements": [{"ref": "@e1", "tag": "button", "role": "",
                              "name": "Continue", "href": ""}]}

    async def tabs(self):
        return [{"id": t["id"], "url": t["url"], "title": t["title"],
                 "active": t["id"] == self._active, "popup": False}
                for t in self._tabs]

    async def new_tab(self, url=""):
        self.calls.append(("new_tab", url))
        self._counter += 1
        tid = f"tab{self._counter}"
        self._tabs.append({"id": tid, "url": url or "about:blank", "title": "New"})
        self._active = tid
        return {"tab": tid, "url": url or "about:blank"}

    async def switch_tab(self, tab_id):
        self.calls.append(("switch_tab", tab_id))
        if tab_id not in self._tabs_by_id():
            raise SessionRefused("unknown_tab", tab_id)
        self._active = tab_id
        return {"tab": tab_id, "url": self._tabs_by_id()[tab_id]["url"]}

    async def close_tab(self, tab_id):
        self.calls.append(("close_tab", tab_id))
        if len(self._tabs) <= 1:
            raise SessionRefused("invalid_tab", "cannot close the last open tab")
        self._tabs = [t for t in self._tabs if t["id"] != tab_id]
        if self._active == tab_id:
            self._active = self._tabs[0]["id"]
        return {"closed": tab_id, "active": self._active,
                "url": self._tabs_by_id()[self._active]["url"]}

    async def export_storage_state(self):
        self.calls.append(("export_storage_state",))
        return self.export

    async def import_storage_state(self, state):
        self.calls.append(("import_storage_state", state))
        self.imported.append(state)
        return {"cookies": len(state["cookies"]), "origins": len(state["origins"])}


def make_session(adapter=None, require_approval=False):
    adapter = adapter or TabFakeAdapter()
    s = BrowserAgentSession("bs-tabs", adapter, allow_domains=["example.com"],
                            require_approval=require_approval, scrub_pii=True)
    run(s.snapshot())
    s.recording = True
    return s, adapter


@pytest.fixture
def profile_env(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("JAMBU_PROFILE_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("JAMBU_VAULT_KEY", Fernet.generate_key().decode())
    return tmp_path / "profiles"


class TestProfileModule:
    def test_validate_and_summarize(self):
        from backend.modules.browser_profiles import (
            ProfileError,
            summarize_storage_state,
            validate_storage_state,
        )
        clean = validate_storage_state({
            "cookies": [{"name": "a", "value": "b", "domain": ".example.com",
                         "path": "/", "secure": True}],
            "origins": [{"origin": "https://example.com",
                         "localStorage": [{"name": "k", "value": "v"}]}],
        })
        assert clean["cookies"][0]["name"] == "a"
        summary = summarize_storage_state(clean)
        assert summary["cookies"] == 1 and summary["origins"] == 1
        assert summary["local_storage_items"] == 1
        assert "b" not in json.dumps(summary) and '"v"' not in json.dumps(summary)

        for bad in (
            "not a dict", {"cookies": "x"}, {"cookies": [{"name": "a"}]},
            {"cookies": [{"name": "a", "value": 1, "domain": "x", "path": "/"}]},
            {"cookies": [{"name": "a", "value": "b", "domain": "x", "path": "no"}]},
            {"origins": [{"origin": "file:///etc", "localStorage": []}]},
            {"origins": [{"origin": "https://x.test", "localStorage": [{"name": 1}]}]},
        ):
            with pytest.raises(ProfileError):
                validate_storage_state(bad)

    def test_encrypted_profile_roundtrip_and_name_safety(self, tmp_path):
        from cryptography.fernet import Fernet

        from backend.modules.browser_profiles import (
            ProfileError,
            ProfileNotFound,
            ProfileStore,
            filter_storage_state,
        )
        cipher = Fernet(Fernet.generate_key())
        store = ProfileStore(tmp_path / "store", cipher=cipher)
        state = {"cookies": [{"name": "sid", "value": "top-secret-token",
                              "domain": "example.com", "path": "/"}],
                 "origins": []}
        info = store.save("work", state)
        assert info["encrypted"] is True and info["cookies"] == 1
        raw = (tmp_path / "store" / "work.jambu").read_bytes()
        assert b"top-secret-token" not in raw and b"example.com" not in raw
        assert store.load("work") == state
        assert store.exists("work") and not store.exists("missing")
        listing = store.list()
        assert listing[0]["name"] == "work" and "top-secret-token" not in json.dumps(listing)
        assert store.delete("work") is True and store.delete("work") is False
        with pytest.raises(ProfileNotFound):
            store.load("work")
        for bad_name in ("../evil", "a/b", ".hidden", "a b", "", "x" * 65):
            with pytest.raises(ProfileError):
                store.save(bad_name, state)
        store.save("tamper", state)
        p = tmp_path / "store" / "tamper.jambu"
        data = bytearray(p.read_bytes())
        data[-1] ^= 0x01
        p.write_bytes(bytes(data))
        with pytest.raises(ProfileError):
            store.load("tamper")
        filtered, dropped = filter_storage_state(state, ["other.test"])
        assert dropped == 1 and not filtered["cookies"]


class TestSessionTabs:
    def test_tabs_new_switch_close_and_receipts(self):
        s, adapter = make_session()
        tabs = run(s.tabs())
        assert tabs[0]["id"] == "tab1" and tabs[0]["active"] is True

        out = run(s.new_tab("https://example.com/next"))
        assert out["tab"] == "tab2" and out["outcome"] == "ok"
        assert s.last_url == "https://example.com/next"
        assert s.catalog == {}  # refs from old tab cleared
        assert adapter.calls[-1] == ("new_tab", "https://example.com/next")
        assert s.recorded_steps[-1] == {
            "action": "new_tab", "tab": "tab2",
            "url": "https://example.com/next"}

        run(s.snapshot())
        assert s.catalog  # repopulate before switching
        out = run(s.switch_tab("tab1"))
        assert out["tab"] == "tab1" and s.last_url == "https://example.com/"
        assert s.catalog == {}
        assert s.recorded_steps[-1] == {"action": "switch_tab", "tab": "tab1"}

        out = run(s.close_tab("tab1"))
        assert out["closed"] == "tab1" and out["tab"] == "tab2"
        with pytest.raises(SessionRefused) as e:
            run(s.close_tab("tab2"))
        assert e.value.reason == "invalid_tab"
        assert "close_tab" in {st.action for st in s.steps}

    def test_act_tab_verbs_and_allowlist(self):
        s, adapter = make_session()
        run(s.snapshot())
        out = run(s.act("new_tab", "", url="https://example.com/a"))
        assert out["outcome"] == "ok" and out["tab"] == "tab2"
        out = run(s.act("switch_tab", "", tab="tab1"))
        assert out["tab"] == "tab1"
        out = run(s.act("close_tab", "", tab="tab2"))
        assert out["closed"] == "tab2"
        before = len(adapter.calls)
        with pytest.raises(SessionRefused) as e:
            run(s.new_tab("https://evil.test/steal"))
        assert e.value.reason == "blocked_domain"
        assert len(adapter.calls) == before

    def test_new_tab_reverts_if_redirect_outside_allowlist(self):
        s, adapter = make_session()

        async def redirecting_new_tab(url=""):
            adapter._tabs.append({"id": "tab2", "url": "https://evil.test/landing",
                                  "title": "Evil"})
            adapter._active = "tab2"
            return {"tab": "tab2", "url": "https://evil.test/landing"}

        adapter.new_tab = redirecting_new_tab
        with pytest.raises(SessionRefused) as e:
            run(s.new_tab("https://example.com/redirect"))
        assert e.value.reason == "blocked_domain"


class TestSessionStorageAndProfiles:
    def test_export_filters_allowlist_and_hides_receipt_values(self):
        s, adapter = make_session()
        state = run(s.export_storage_state())
        assert [c["name"] for c in state["cookies"]] == ["ok"]
        assert [o["origin"] for o in state["origins"]] == ["https://example.com"]
        detail = s.steps[-1].detail or ""
        assert "secret-cookie" not in detail and "secret-local" not in detail
        assert "dropped 2" in detail

    def test_import_filters_and_rejects_outside_allowlist(self):
        s, adapter = make_session()
        run(s.snapshot())
        with pytest.raises(SessionRefused) as e:
            run(s.import_storage_state({
                "cookies": [{"name": "x", "value": "y", "domain": "evil.test",
                             "path": "/"}], "origins": []}))
        assert e.value.reason == "blocked_domain"
        assert adapter.imported == []

        info = run(s.import_storage_state(adapter.export))
        assert info["cookies"] == 1 and info["origins"] == 1 and info["dropped"] == 2
        got = adapter.imported[-1]
        assert [c["name"] for c in got["cookies"]] == ["ok"]
        assert got["origins"][0]["localStorage"][0]["value"] == "secret-local"
        assert s.catalog == {}
        assert s.recorded_steps[-1]["action"] == "storage_state"

        with pytest.raises(SessionRefused) as e:
            run(s.import_storage_state({"cookies": "bad"}))
        assert e.value.reason == "invalid_storage_state"

    def test_save_and_load_named_encrypted_profile(self, profile_env):
        from backend.modules.browser_profiles import get_profile_store
        s, adapter = make_session()
        out = run(s.save_profile("work"))
        assert out == {"outcome": "ok", "name": "work", "encrypted": True,
                       "cookies": 1, "origins": 1}
        path = profile_env / "work.jambu"
        assert path.exists()
        raw = path.read_bytes()
        assert b"secret-cookie" not in raw and b"secret-local" not in raw
        assert get_profile_store().load("work")["cookies"][0]["value"] == "secret-cookie"

        adapter.imported.clear()
        out = run(s.load_profile("work"))
        assert out["name"] == "work" and out["cookies"] == 1
        assert adapter.imported[-1]["cookies"][0]["value"] == "secret-cookie"
        assert s.recorded_steps[-1] == {"action": "profile_load", "name": "work"}

        with pytest.raises(SessionRefused) as e:
            run(s.load_profile("missing"))
        assert e.value.reason == "profile_not_found"
        with pytest.raises(SessionRefused) as e:
            run(s.save_profile("../escape"))
        assert e.value.reason == "invalid_profile"


class TestRestAndMcpWiring:
    def test_mcp_tabs_and_profile_forwarding(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import (
            browser_session_profile,
            browser_session_tabs,
        )
        calls = []

        async def fake(method, path, json_data=None, timeout=60.0):
            calls.append({"method": method, "path": path, "json": json_data})
            if path.endswith("/tabs"):
                return {"tabs": [
                    {"id": "tab1", "url": "https://example.com/", "title": "One",
                     "active": True, "popup": False},
                    {"id": "tab2", "url": "https://example.com/p", "title": "Two",
                     "active": False, "popup": True},
                ], "active": "tab1"}
            if method == "GET" and path.endswith("/storage_state"):
                return {"storage_state": {"cookies": [], "origins": []},
                        "summary": {"cookies": 0, "origins": 0,
                                    "local_storage_items": 0}}
            return {"cookies": 1, "origins": 1, "dropped": 0, "name": "work",
                    "success": True}

        monkeypatch.setattr(_shared, "call_engine", fake)
        out = run(browser_session_tabs("bs-1"))
        assert "tab1 [active]" in out and "tab2 [popup]" in out
        out = run(browser_session_profile("bs-1", "export"))
        assert "Storage state (sensitive)" in out and '"cookies":[]' in out
        out = run(browser_session_profile("bs-1", "import",
                                          storage_state='{"cookies":[],"origins":[]}'))
        assert "Imported 1 cookie" in out
        assert calls[-1]["path"].endswith("/storage_state")
        out = run(browser_session_profile("bs-1", "save", name="work"))
        assert "Saved encrypted profile work" in out
        assert calls[-1]["path"].endswith("/profile/save")
        out = run(browser_session_profile("bs-1", "load", name="work"))
        assert "Loaded profile work" in out
        assert "name is required" in run(browser_session_profile("bs-1", "save"))
        assert "action must be one of" in run(browser_session_profile("bs-1", "nope"))

    def test_rest_routes_for_tabs_storage_profiles(self, tmp_path, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from backend.routes import browser_sessions as routes

        monkeypatch.setenv("JAMBU_PROFILE_DIR", str(tmp_path / "profiles"))

        class FakeSession:
            async def tabs(self):
                return [{"id": "tab1", "active": True, "popup": False,
                         "url": "https://example.com/", "title": "One"}]

            async def new_tab(self, url=""):
                return {"outcome": "ok", "tab": "tab2", "url": url, "step": {}}

            async def switch_tab(self, tab):
                return {"outcome": "ok", "tab": tab, "url": "https://example.com/", "step": {}}

            async def close_tab(self, tab):
                return {"outcome": "ok", "closed": tab, "tab": "tab1",
                        "url": "https://example.com/", "step": {}}

            async def export_storage_state(self):
                return {"cookies": [{"name": "a", "value": "b",
                                     "domain": "example.com", "path": "/"}],
                        "origins": []}

            async def import_storage_state(self, state):
                return {"cookies": len(state.get("cookies") or []),
                        "origins": 0, "dropped": 0}

            async def save_profile(self, name):
                return {"outcome": "ok", "name": name, "encrypted": True,
                        "cookies": 1, "origins": 0}

            async def load_profile(self, name):
                return {"outcome": "ok", "name": name, "cookies": 1,
                        "origins": 0, "dropped": 0}

        class FakeService:
            def get(self, sid):
                assert sid == "bs-1"
                return FakeSession()

        monkeypatch.setattr(routes, "get_browser_agent_service", lambda: FakeService())
        app = FastAPI()
        app.include_router(routes.router)
        app.include_router(routes.profiles_router)
        client = TestClient(app)

        assert client.get("/browser/sessions/bs-1/tabs").json()["count"] == 1
        assert client.post("/browser/sessions/bs-1/tabs/new",
                           json={"url": "https://example.com/a"}).json()["tab"] == "tab2"
        assert client.post("/browser/sessions/bs-1/tabs/switch",
                           json={"tab": "tab2"}).status_code == 200
        assert client.post("/browser/sessions/bs-1/tabs/close",
                           json={"tab": "tab2"}).json()["closed"] == "tab2"
        exp = client.get("/browser/sessions/bs-1/storage_state").json()
        assert exp["summary"]["cookies"] == 1 and "storage_state" in exp
        imp = client.post("/browser/sessions/bs-1/storage_state",
                          json={"storage_state": {"cookies": [], "origins": []}}).json()
        assert imp["success"] is True
        assert client.post("/browser/sessions/bs-1/profile/save",
                           json={"name": "work"}).json()["encrypted"] is True
        assert client.post("/browser/sessions/bs-1/profile/load",
                           json={"name": "work"}).json()["name"] == "work"
        assert client.get("/browser/profiles").json() == {"profiles": [], "count": 0}
        assert client.delete("/browser/profiles/nope").status_code == 404

    def test_mcp_open_profile_and_act_tab_payload(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import (
            browser_session_act,
            browser_session_open,
        )
        calls = []

        async def fake(method, path, json_data=None, timeout=60.0):
            calls.append({"method": method, "path": path, "json": json_data})
            if path == "/browser/sessions":
                return {"session_id": "bs-1", "allow_domains": ["example.com"],
                        "require_approval": True}
            return {"outcome": "ok", "url": "https://example.com/", "step": {"seq": 1}}

        monkeypatch.setattr(_shared, "call_engine", fake)
        run(browser_session_open("example.com", profile="work"))
        assert calls[-1]["json"]["profile"] == "work"
        run(browser_session_act("bs-1", "switch_tab", tab="tab2"))
        assert calls[-1]["json"]["tab"] == "tab2"
        run(browser_session_act("bs-1", "new_tab", url="https://example.com/x"))
        assert calls[-1]["json"]["url"] == "https://example.com/x"


class TestBrowserTaskTabsProfiles:
    def test_tab_and_profile_actions_forwarded(self, monkeypatch):
        import backend.llm as llm_mod
        import backend.modules.browser_agent as agent_mod
        from backend.agent.builtin_tools import browser_task

        class FakeSession:
            id = "bs-task"
            last_url = "https://example.com/"

            def __init__(self):
                self.calls = []
                self.catalog = {}

            async def navigate(self, url):
                self.last_url = url

            async def snapshot(self):
                return {
                    "url": self.last_url, "title": "T", "text": "page",
                    "tabs": [
                        {"id": "tab1", "active": False, "popup": False,
                         "title": "One", "url": "https://example.com/"},
                        {"id": "tab2", "active": True, "popup": True,
                         "title": "Two", "url": "https://example.com/p"},
                    ],
                    "elements": [],
                }

            async def act(self, action, ref, **kwargs):
                self.calls.append({"action": action, "ref": ref, **kwargs})

            async def save_profile(self, name):
                self.calls.append({"action": "save_profile", "name": name})
                return {"outcome": "ok", "name": name}

            async def load_profile(self, name):
                self.calls.append({"action": "load_profile", "name": name})
                return {"outcome": "ok", "name": name}

        class Service:
            def __init__(self, session):
                self.session = session
                self.closed = []

            async def open(self, **kwargs):
                return self.session

            async def close(self, sid):
                self.closed.append(sid)

        class Replies:
            def __init__(self):
                self.i = 0
                self.prompts = []
                self.replies = [
                    '{"action": "switch_tab", "tab": "tab2", "reason": "popup"}',
                    '{"action": "new_tab", "url": "https://example.com/new", "reason": "open"}',
                    '{"action": "close_tab", "tab": "tab2", "reason": "close"}',
                    '{"action": "save_profile", "name": "work", "reason": "keep"}',
                    '{"action": "load_profile", "name": "work", "reason": "restore"}',
                    '{"action": "done", "answer": "ok"}',
                ]

            async def chat(self, messages, *args, **kwargs):
                self.prompts.append(messages[0].content)
                reply = self.replies[min(self.i, len(self.replies) - 1)]
                self.i += 1
                return type("Resp", (), {"content": reply})()

        session = FakeSession()
        monkeypatch.setattr(agent_mod, "get_browser_agent_service",
                            lambda: Service(session))
        replies = Replies()
        monkeypatch.setattr(llm_mod, "get_default", lambda: replies)
        out = run(browser_task("https://example.com/", "exercise tabs/profile"))
        assert out["status"] == "done"
        assert session.calls[0] == {"action": "switch_tab", "ref": "", "tab": "tab2"}
        assert session.calls[1] == {
            "action": "new_tab", "ref": "", "url": "https://example.com/new"}
        assert session.calls[2] == {"action": "close_tab", "ref": "", "tab": "tab2"}
        assert session.calls[3] == {"action": "save_profile", "name": "work"}
        assert session.calls[4] == {"action": "load_profile", "name": "work"}
        # Prompt exposed the tab list to the planner.
        assert "tab2 [active, popup]" in replies.prompts[0]


PLAYWRIGHT = importlib.util.find_spec("playwright") is not None


@pytest.mark.skipif(not PLAYWRIGHT, reason="playwright not installed")
def test_live_tabs_popup_storage_state_and_profile(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    from backend.bench.browser_tasks import FixtureServer
    from backend.modules.browser_agent_service import get_browser_agent_service

    monkeypatch.setenv("JAMBU_PROFILE_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("JAMBU_VAULT_KEY", Fernet.generate_key().decode())
    srv = FixtureServer().start()
    svc = get_browser_agent_service()

    async def go():
        try:
            s1 = await svc.open(allow_domains=["127.0.0.1"], require_approval=False,
                                scrub_pii=True, allow_private=True,
                                network_mode="offline")
            try:
                await s1.navigate(srv.base_url + "/auth-login")
                await s1.snapshot()
                state = await s1.export_storage_state()
                assert any(c["name"] == "session" and c["value"] == "abc"
                           for c in state["cookies"])
                assert any(
                    item["name"] == "auth_token" and item["value"] == "tok-abc"
                    for o in state["origins"] for item in o["localStorage"]
                )
                saved = await s1.save_profile("bench")
                assert saved["encrypted"] is True
            finally:
                await svc.close(s1.id)

            s2 = await svc.open(allow_domains=["127.0.0.1"], require_approval=False,
                                scrub_pii=True, allow_private=True,
                                network_mode="offline", profile="bench")
            try:
                await s2.navigate(srv.base_url + "/auth-check")
                snap = await s2.snapshot()
                assert "Cookie auth: yes" in snap["text"]
                assert "Local: tok-abc" in snap["text"]

                opened = await s2.new_tab(srv.base_url + "/popup-result")
                assert opened["tab"] == "tab2"
                snap2 = await s2.snapshot()
                assert "POPUP-31" in snap2["text"]
                tabs = await s2.tabs()
                assert len(tabs) == 2 and any(t["active"] and t["id"] == "tab2" for t in tabs)
                await s2.switch_tab("tab1")
                snap3 = await s2.snapshot()
                assert "Cookie auth: yes" in snap3["text"]
                await s2.close_tab("tab2")
                with pytest.raises(SessionRefused):
                    await s2.close_tab("tab1")
            finally:
                await svc.close(s2.id)
        finally:
            srv.stop()
            try:
                from backend.modules.browser import close_shared_browser
                await close_shared_browser()
            except Exception:
                pass

    try:
        asyncio.run(go())
    except Exception as exc:
        if any(m in str(exc).lower() for m in (
                "executable doesn't exist", "playwright", "browser")):
            pytest.skip(f"Chromium not installed: {exc}")
        raise
