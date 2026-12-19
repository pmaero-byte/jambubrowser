"""Team mandates: CRUD, validation, session enforcement and HTTP routes."""
from __future__ import annotations

import asyncio
import time

import pytest

from backend.core import browser_mandates as bm
from backend.core import database
from backend.modules.browser_agent import BrowserAgentSession, SessionRefused


def run(coro):
    return asyncio.run(coro)


class MandatePage:
    def __init__(self):
        self.url = "about:blank"
        self.elements: list[dict] = []
        self.gotos: list[str] = []
        self.clicks: list[str] = []

    async def goto(self, url: str) -> None:
        self.gotos.append(url)
        self.url = url

    async def snapshot(self):
        return {
            "url": self.url, "title": "Mandate",
            "elements": self.elements, "text": "body",
        }

    async def click(self, ref: str) -> None:
        self.clicks.append(ref)

    async def type_text(self, ref: str, text: str) -> None:
        return None

    async def current_url(self) -> str:
        return self.url


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = str(tmp_path / "mandates.db")
    monkeypatch.setattr(database, "DB_PATH", path)
    return path


def _mandate(**overrides):
    kwargs = dict(
        name="Checkout research",
        origins=["example.com"],
        capabilities=["navigate", "click"],
        max_actions=5,
        require_approval=False,
    )
    kwargs.update(overrides)
    return bm.create_mandate(**kwargs)


def _session(mandate, **overrides):
    kwargs = dict(
        allow_domains=["example.com", "other.com"],
        require_approval=False,
        mandate=mandate,
    )
    kwargs.update(overrides)
    return BrowserAgentSession("bs-mandate", MandatePage(), **kwargs)


# ---------------------------------------------------------------------------
# Core CRUD / validation
# ---------------------------------------------------------------------------

def test_mandate_create_normalize_status_and_list(isolated_db):
    from backend.core.teams import create_team

    team = create_team("Research", owner="lead")
    mandate = bm.create_mandate(
        "  Shopping run  ",
        ["https://Example.com/path", "shop.example.com", "example.com"],
        ["Navigate", "click", "click"],
        team_id=team.id, created_by="lead", max_actions=3,
        require_approval=True, note="task #7",
        expires_at=time.time() + 3600,
    )
    assert mandate["name"] == "Shopping run"
    assert mandate["origins"] == ["example.com", "shop.example.com"]
    assert mandate["capabilities"] == ["navigate", "click"]
    assert mandate["team_id"] == team.id
    assert mandate["status"] == "active"
    assert mandate["remaining_actions"] == 3
    assert mandate["require_approval"] is True

    found = [m for m in bm.list_mandates(team_id=team.id) if m["id"] == mandate["id"]]
    assert len(found) == 1
    assert bm.get_mandate(mandate["id"])["note"] == "task #7"
    assert bm.get_mandate(999999) is None


def test_mandate_rejects_bad_input(isolated_db):
    with pytest.raises(ValueError, match="name"):
        bm.create_mandate("", ["example.com"], ["navigate"])
    with pytest.raises(ValueError, match="origin"):
        bm.create_mandate("x", [], ["navigate"])
    with pytest.raises(ValueError, match="wildcard"):
        bm.create_mandate("x", ["*"], ["navigate"])
    with pytest.raises(ValueError, match="wildcard"):
        bm.create_mandate("x", ["*.example.com"], ["navigate"])
    with pytest.raises(ValueError, match="capability"):
        bm.create_mandate("x", ["example.com"], [])
    with pytest.raises(ValueError, match="unknown capability"):
        bm.create_mandate("x", ["example.com"], ["teleport"])
    with pytest.raises(ValueError, match="max_actions"):
        bm.create_mandate("x", ["example.com"], ["navigate"], max_actions=0)
    with pytest.raises(ValueError, match="future"):
        bm.create_mandate(
            "x", ["example.com"], ["navigate"],
            expires_at=time.time() - 5,
        )
    with pytest.raises(ValueError, match="team"):
        bm.create_mandate("x", ["example.com"], ["navigate"], team_id=4242)


def test_validate_mandate_for_session_scope(isolated_db):
    mandate = _mandate(origins=["example.com"], capabilities=["navigate"])
    ok, require = bm.validate_mandate_for_session(mandate["id"], ["example.com"], False)
    assert ok["id"] == mandate["id"] and require is False
    # A mandate with require_approval forces approval on the session.
    strict = _mandate(name="Strict", require_approval=True)
    _, require_strict = bm.validate_mandate_for_session(
        strict["id"], ["sub.example.com"], False,
    )
    assert require_strict is True
    with pytest.raises(bm.MandateError) as exc:
        bm.validate_mandate_for_session(mandate["id"], ["other.com"], False)
    assert exc.value.reason == "mandate_origin"
    with pytest.raises(bm.MandateError) as exc:
        bm.validate_mandate_for_session(999999, ["example.com"], False)
    assert exc.value.reason == "mandate_not_found"
    bm.revoke_mandate(mandate["id"])
    with pytest.raises(bm.MandateError) as exc:
        bm.validate_mandate_for_session(mandate["id"], ["example.com"], False)
    assert exc.value.reason == "mandate_revoked"


# ---------------------------------------------------------------------------
# Session enforcement
# ---------------------------------------------------------------------------

def test_session_mandate_navigate_capability_origin_and_budget(isolated_db):
    mandate = _mandate(
        origins=["example.com"], capabilities=["navigate"], max_actions=2,
    )
    session = _session(mandate)
    page = session.page
    page.elements = [
        {"ref": "@e1", "tag": "button", "role": "", "type": "",
         "name": "Go", "href": ""},
    ]

    result = run(session.navigate("https://example.com/start"))
    assert result["url"] == "https://example.com/start"
    assert bm.get_mandate(mandate["id"])["used_actions"] == 1
    info = session.info()["mandate"]
    assert info["id"] == mandate["id"] and info["remaining_actions"] == 1

    # Capability not granted: denied without consuming budget.
    with pytest.raises(SessionRefused) as exc:
        run(session.act("click", "@e1", approve=True))
    assert exc.value.reason == "mandate_capability"
    assert session.receipts()["steps"][-1]["outcome"] == "blocked"
    assert bm.get_mandate(mandate["id"])["used_actions"] == 1

    # Origin outside mandate origins is denied and recorded.
    with pytest.raises(SessionRefused) as exc:
        run(session.navigate("https://other.com/page"))
    assert exc.value.reason == "mandate_origin"
    assert session.receipts()["steps"][-1]["outcome"] == "blocked"
    assert page.clicks == []

    # Second allowed action exhausts the budget; the third is refused.
    run(session.navigate("https://example.com/second"))
    with pytest.raises(SessionRefused) as exc:
        run(session.navigate("https://example.com/third"))
    assert exc.value.reason == "mandate_limit"
    assert bm.get_mandate(mandate["id"])["used_actions"] == 2
    assert bm.get_mandate(mandate["id"])["status"] == "exhausted"


def test_session_mandate_revocation_expiry_and_flow_consumes_once(isolated_db):
    from backend.core.database import get_db

    mandate = _mandate(
        origins=["example.com"], capabilities=["navigate"], max_actions=3,
        expires_at=time.time() + 600,
    )
    session = _session(mandate)
    # A flow step consumes the mandate exactly once even though it calls
    # session.navigate internally.
    detail, _ = run(session._run_step(
        {"action": "navigate", "url": "https://example.com/flow"},
        approve=False, observe=False,
    ))
    assert "example.com/flow" in detail
    assert bm.get_mandate(mandate["id"])["used_actions"] == 1

    # Expiry is evaluated on every action.
    with get_db() as conn:
        conn.execute(
            "UPDATE browser_mandates SET expires_at = ? WHERE id = ?",
            (time.time() - 5, mandate["id"]),
        )
        conn.commit()
    with pytest.raises(SessionRefused) as exc:
        run(session.navigate("https://example.com/expired"))
    assert exc.value.reason == "mandate_expired"

    # Revocation wins even on a fresh mandate.
    fresh = _mandate(name="Fresh", origins=["example.com"], capabilities=["navigate"])
    fresh_session = _session(fresh)
    bm.revoke_mandate(fresh["id"])
    listed = bm.list_mandates()
    assert all(m["id"] != fresh["id"] for m in listed)
    assert any(
        m["id"] == fresh["id"] and m["status"] == "revoked"
        for m in bm.list_mandates(include_revoked=True)
    )
    with pytest.raises(SessionRefused) as exc:
        run(fresh_session.navigate("https://example.com/after-revoke"))
    assert exc.value.reason == "mandate_revoked"
    assert fresh_session.receipts()["steps"][-1]["outcome"] == "blocked"


# ---------------------------------------------------------------------------
# HTTP routes
# ---------------------------------------------------------------------------

class TestMandateRoutes:
    @pytest.fixture
    def client(self, isolated_db, monkeypatch):
        from fastapi.testclient import TestClient

        from backend.engine import app

        monkeypatch.setenv("JAMBU_ADMIN_API_KEY", "mandate-admin")
        with TestClient(app) as c:
            yield c

    def _create(self, client, **overrides):
        body = {
            "name": "QA mandate",
            "origins": ["example.com"],
            "capabilities": ["navigate", "click"],
            "max_actions": 4,
        }
        body.update(overrides)
        return client.post(
            "/browser/mandates", json=body,
            headers={"X-Admin-Api-Key": "mandate-admin"},
        )

    def test_mandate_crud_and_admin_gate(self, client):
        denied = client.post("/browser/mandates", json={
            "name": "x", "origins": ["example.com"],
            "capabilities": ["navigate"],
        })
        assert denied.status_code == 403
        wrong = client.post(
            "/browser/mandates",
            json={"name": "x", "origins": ["example.com"],
                  "capabilities": ["navigate"]},
            headers={"X-Admin-Api-Key": "wrong"},
        )
        assert wrong.status_code == 403

        bad = self._create(client, origins=["*"])
        assert bad.status_code == 422
        bad_cap = self._create(client, capabilities=["teleport"])
        assert bad_cap.status_code == 422
        bad_ttl = self._create(client, ttl_seconds=0)
        assert bad_ttl.status_code == 422

        created = self._create(client, ttl_seconds=600, note="route test")
        assert created.status_code == 200, created.text
        mandate = created.json()
        assert mandate["status"] == "active"
        assert mandate["expires_at"] is not None
        mid = mandate["id"]

        fetched = client.get(f"/browser/mandates/{mid}")
        assert fetched.status_code == 200
        assert fetched.json()["name"] == "QA mandate"
        listed = client.get("/browser/mandates")
        assert listed.status_code == 200
        assert any(m["id"] == mid for m in listed.json()["mandates"])
        assert client.get("/browser/mandates", params={"limit": 0}).status_code == 422

        # Opening a session with a mandate outside origins is refused before
        # any browser launch, with the machine-readable mandate_* reason.
        outside = client.post("/browser/sessions", json={
            "allow_domains": ["other.com"], "mandate_id": mid,
        })
        assert outside.status_code == 403
        assert outside.json()["detail"]["reason"] == "mandate_origin"
        missing = client.post("/browser/sessions", json={
            "allow_domains": ["example.com"], "mandate_id": 999999,
        })
        assert missing.status_code == 403
        assert missing.json()["detail"]["reason"] == "mandate_not_found"

        unrevoke = client.post(f"/browser/mandates/{mid}/revoke")
        assert unrevoke.status_code == 403
        revoked = client.post(
            f"/browser/mandates/{mid}/revoke",
            headers={"X-Admin-Api-Key": "mandate-admin"},
        )
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "revoked"
        assert revoked.json()["active"] is False
        assert client.get("/browser/mandates").json()["count"] == 0
        with_revoked = client.get(
            "/browser/mandates", params={"include_revoked": True},
        )
        assert with_revoked.json()["count"] >= 1
        assert client.get("/browser/mandates/999999").status_code == 404
        assert client.post(
            "/browser/mandates/999999/revoke",
            headers={"X-Admin-Api-Key": "mandate-admin"},
        ).status_code == 404
