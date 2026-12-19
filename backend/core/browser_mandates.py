"""Capability-scoped browser mandates for teams (policy + audit boundary).

A mandate is a server-side grant that narrows what an agent session may do:
origin allowlist (host or subdomain suffix), capability list, maximum consumed
actions, expiry, and whether approval is required. Sessions opened with a
``mandate_id`` are checked at open (requested allow_domains must fit) and on
every mutating action; usage increments atomically in SQLite so caps hold
across sessions and restarts. Refusals use machine-readable reasons
``mandate_*`` and are recorded as blocked receipts by ``BrowserAgentSession``.
"""
from __future__ import annotations

import json
import time
from typing import Any, Optional
from urllib.parse import urlparse

MANDATE_CAPABILITIES = (
    "navigate", "click", "type", "upload", "download", "evaluate",
    "api", "webmcp",
)

MANDATE_ROLES = ("owner", "manager", "operator", "viewer")
ROLE_PERMISSIONS = {
    "owner": frozenset({"view", "use", "manage", "revoke"}),
    "manager": frozenset({"view", "use", "manage", "revoke"}),
    "operator": frozenset({"view", "use"}),
    "viewer": frozenset({"view"}),
}

_ACTION_CAPABILITIES = {
    "navigate": "navigate",
    "reload": "navigate",
    "back": "navigate",
    "forward": "navigate",
    "click": "click",
    "tap": "click",
    "hover": "click",
    "dblclick": "click",
    "drag": "click",
    "wheel": "click",
    "click_at": "click",
    "set_range": "click",
    "mouse": "click",
    "scroll": "click",
    "type": "type",
    "fill": "type",
    "press": "type",
    "select": "type",
    "check": "type",
    "uncheck": "type",
    "upload": "upload",
    "attach_file": "upload",
    "set_input_files": "upload",
    "download": "download",
    "expect_download": "download",
    "assert_download": "download",
    "evaluate": "evaluate",
    "api": "api",
    "http": "api",
    "request": "api",
    "webmcp": "webmcp",
    "webmcp_call": "webmcp",
}


class MandateError(RuntimeError):
    """A mandate is missing, inactive, expired, exhausted or out of scope."""

    def __init__(self, reason: str, message: str):
        self.reason = reason
        self.message = message
        super().__init__(message)


def capability_for_action(action: str) -> Optional[str]:
    """Map a browser action/flow-step name to its mandate capability."""
    return _ACTION_CAPABILITIES.get((action or "").strip().lower())


def _normalize_host(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    if "://" in text:
        try:
            text = (urlparse(text).hostname or "").strip().lower()
        except ValueError:
            return ""
    else:
        text = text.split("/", 1)[0]
        if "@" in text:
            text = text.rsplit("@", 1)[-1]
    if text.count(":") == 1 and text.rsplit(":", 1)[1].isdigit():
        text = text.rsplit(":", 1)[0]
    return text.rstrip(".").lstrip(".")


def normalize_origins(origins: Any) -> list[str]:
    """Validate/dedupe mandate origin host suffixes (wildcards rejected)."""
    out: list[str] = []
    for raw in origins or []:
        text = str(raw or "").strip().lower()
        if not text:
            continue
        if "*" in text:
            raise ValueError("wildcard origins are not allowed in a mandate")
        if "://" in text:
            parsed = urlparse(text)
            if parsed.scheme not in ("http", "https"):
                raise ValueError(f"unsupported origin scheme: {parsed.scheme!r}")
        host = _normalize_host(text)
        if not host or "*" in host or any(ch.isspace() for ch in host):
            raise ValueError(f"invalid origin: {raw!r}")
        if host not in out:
            out.append(host)
    if not out:
        raise ValueError("a mandate needs at least one origin/domain")
    return out


def normalize_capabilities(capabilities: Any) -> list[str]:
    """Validate/dedupe capability names against the known vocabulary."""
    out: list[str] = []
    for raw in capabilities or []:
        cap = str(raw or "").strip().lower()
        if not cap:
            continue
        if cap not in MANDATE_CAPABILITIES:
            raise ValueError(
                f"unknown capability {cap!r}; allowed: {', '.join(MANDATE_CAPABILITIES)}"
            )
        if cap not in out:
            out.append(cap)
    if not out:
        raise ValueError(
            "a mandate needs at least one capability from: "
            + ", ".join(MANDATE_CAPABILITIES)
        )
    return out


def host_within_origins(host: str, origins: list[str]) -> bool:
    """Exact host or subdomain match against normalized mandate origins."""
    candidate = _normalize_host(host)
    if not candidate or "*" in candidate:
        return False
    for origin in origins or []:
        domain = _normalize_host(origin)
        if not domain or domain == "*" or "*" in domain:
            continue
        if candidate == domain or candidate.endswith("." + domain):
            return True
    return False


def _host_of(url: str) -> tuple[str, str]:
    try:
        parsed = urlparse(str(url or ""))
    except ValueError:
        return "", ""
    return (parsed.scheme or "").lower(), (parsed.hostname or "").lower()


def _row_to_mandate(row: Any, now: Optional[float] = None) -> dict[str, Any]:
    record = dict(row)
    stamp = time.time() if now is None else float(now)
    try:
        origins = json.loads(record.get("origins_json") or "[]")
    except ValueError:
        origins = []
    try:
        capabilities = json.loads(record.get("capabilities_json") or "[]")
    except ValueError:
        capabilities = []
    max_actions = int(record.get("max_actions") or 0)
    used_actions = int(record.get("used_actions") or 0)
    expires_at = record.get("expires_at")
    revoked_at = record.get("revoked_at")
    active = bool(record.get("active"))
    if not active or revoked_at is not None:
        status = "revoked"
    elif expires_at is not None and float(expires_at) <= stamp:
        status = "expired"
    elif used_actions >= max_actions:
        status = "exhausted"
    else:
        status = "active"
    return {
        "id": record.get("id"),
        "name": record.get("name"),
        "team_id": record.get("team_id"),
        "created_by": record.get("created_by"),
        "origins": [str(o) for o in origins],
        "capabilities": [str(c) for c in capabilities],
        "max_actions": max_actions,
        "used_actions": used_actions,
        "remaining_actions": max(0, max_actions - used_actions),
        "require_approval": bool(record.get("require_approval", 1)),
        "active": active,
        "expires_at": expires_at,
        "note": record.get("note") or "",
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "revoked_at": revoked_at,
        "status": status,
    }


def _normalize_member_email(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text or len(text) > 120 or any(ch.isspace() for ch in text):
        raise ValueError(f"invalid member email: {raw!r}")
    return text


def _normalize_role(raw: Any) -> str:
    role = str(raw or "").strip().lower()
    if role not in MANDATE_ROLES:
        raise ValueError(
            f"unknown mandate role {raw!r}; allowed: {', '.join(MANDATE_ROLES)}"
        )
    return role


def _member_input(item: Any) -> tuple[str, str]:
    if isinstance(item, dict):
        email = item.get("email")
        role = item.get("role", "operator")
    else:
        email = getattr(item, "email", None)
        role = getattr(item, "role", "operator")
    return _normalize_member_email(email), _normalize_role(role)


def _member_meta(row: Any) -> dict[str, Any]:
    record = dict(row)
    return {
        "mandate_id": record.get("mandate_id"),
        "email": record.get("email"),
        "role": record.get("role"),
        "added_by": record.get("added_by"),
        "added_at": record.get("added_at"),
        "updated_at": record.get("updated_at"),
    }


def list_mandate_members(mandate_id: int) -> list[dict[str, Any]]:
    """List the per-member RBAC rows for a mandate."""
    from backend.core.database import get_db

    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM browser_mandate_members WHERE mandate_id = ? "
            "ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'manager' THEN 1 "
            "WHEN 'operator' THEN 2 ELSE 3 END, email",
            (int(mandate_id),),
        ).fetchall()
    return [_member_meta(row) for row in rows]


def get_mandate_member(mandate_id: int, email: str) -> Optional[dict[str, Any]]:
    """Fetch one member row of a mandate (or None)."""
    from backend.core.database import get_db

    try:
        clean = _normalize_member_email(email)
    except ValueError:
        return None
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM browser_mandate_members "
            "WHERE mandate_id = ? AND email = ?",
            (int(mandate_id), clean),
        ).fetchone()
    return _member_meta(row) if row is not None else None


def add_mandate_member(
    mandate_id: int, email: str, role: str = "operator",
    *, added_by: Optional[str] = None,
) -> dict[str, Any]:
    """Add or update one member role; keeps at least one owner."""
    from backend.core.database import get_db

    clean_email = _normalize_member_email(email)
    clean_role = _normalize_role(role)
    now = time.time()
    actor = str(added_by or "operator").strip().lower()[:120] or "operator"
    with get_db() as conn:
        mandate = conn.execute(
            "SELECT id FROM browser_mandates WHERE id = ?", (int(mandate_id),),
        ).fetchone()
        if mandate is None:
            raise LookupError(f"mandate {mandate_id} not found")
        existing = conn.execute(
            "SELECT * FROM browser_mandate_members "
            "WHERE mandate_id = ? AND email = ?",
            (int(mandate_id), clean_email),
        ).fetchone()
        if existing is not None and existing["role"] == "owner" and clean_role != "owner":
            owners = conn.execute(
                "SELECT COUNT(*) AS n FROM browser_mandate_members "
                "WHERE mandate_id = ? AND role = 'owner'",
                (int(mandate_id),),
            ).fetchone()
            if int(owners["n"] or 0) <= 1:
                raise ValueError("mandate must keep at least one owner")
        if existing is not None:
            conn.execute(
                "UPDATE browser_mandate_members SET role = ?, added_by = ?,"
                " updated_at = ? WHERE mandate_id = ? AND email = ?",
                (clean_role, actor, now, int(mandate_id), clean_email),
            )
        else:
            conn.execute(
                "INSERT INTO browser_mandate_members "
                "(mandate_id, email, role, added_by, added_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (int(mandate_id), clean_email, clean_role, actor, now, now),
            )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM browser_mandate_members "
            "WHERE mandate_id = ? AND email = ?",
            (int(mandate_id), clean_email),
        ).fetchone()
    return _member_meta(row)


def remove_mandate_member(mandate_id: int, email: str) -> bool:
    """Remove one mandate member; refuses removing the last owner."""
    from backend.core.database import get_db

    clean_email = _normalize_member_email(email)
    with get_db() as conn:
        existing = conn.execute(
            "SELECT * FROM browser_mandate_members "
            "WHERE mandate_id = ? AND email = ?",
            (int(mandate_id), clean_email),
        ).fetchone()
        if existing is None:
            return False
        if existing["role"] == "owner":
            owners = conn.execute(
                "SELECT COUNT(*) AS n FROM browser_mandate_members "
                "WHERE mandate_id = ? AND role = 'owner'",
                (int(mandate_id),),
            ).fetchone()
            if int(owners["n"] or 0) <= 1:
                raise ValueError("cannot remove the last owner from a mandate")
        conn.execute(
            "DELETE FROM browser_mandate_members "
            "WHERE mandate_id = ? AND email = ?",
            (int(mandate_id), clean_email),
        )
        conn.commit()
        return True


def check_mandate_permission(
    mandate_id: int, actor: Optional[str], permission: str,
) -> str:
    """Return the actor's role if it grants *permission*; else raise.

    Every mandate has member rows (new mandates seed the creator as owner;
    legacy zero-member rows are migrated on schema init). A mandate with no
    member rows fails closed.
    """
    from backend.core.database import get_db

    perm = str(permission or "").strip().lower()
    now = time.time()
    with get_db() as conn:
        mandate = conn.execute(
            "SELECT * FROM browser_mandates WHERE id = ?", (int(mandate_id),),
        ).fetchone()
        if mandate is None:
            raise MandateError(
                "mandate_not_found", f"no browser mandate with id {mandate_id}",
            )
        status_value = _row_to_mandate(mandate, now)["status"]
        if status_value == "revoked":
            raise MandateError(
                "mandate_revoked", f"mandate {mandate_id} has been revoked",
            )
        if status_value == "expired":
            raise MandateError(
                "mandate_expired", f"mandate {mandate_id} has expired",
            )
        rows = conn.execute(
            "SELECT email, role FROM browser_mandate_members WHERE mandate_id = ?",
            (int(mandate_id),),
        ).fetchall()
    if not rows:
        raise MandateError(
            "mandate_rbac_required",
            f"mandate {mandate_id} has no member roles; add an owner first",
        )
    actor_clean = str(actor or "").strip().lower()
    if not actor_clean:
        raise MandateError(
            "mandate_rbac_required",
            f"actor email is required to perform {perm!r} on mandate {mandate_id}",
        )
    role = next(
        (str(row["role"]) for row in rows if row["email"] == actor_clean),
        None,
    )
    if role is None:
        raise MandateError(
            "mandate_rbac_forbidden",
            f"actor {actor_clean!r} is not a member of mandate {mandate_id}",
        )
    allowed = ROLE_PERMISSIONS.get(role, frozenset())
    if perm not in allowed:
        raise MandateError(
            "mandate_rbac_forbidden",
            f"role {role!r} cannot {perm!r} mandate {mandate_id}",
        )
    return role


def seed_mandate_members(
    mandate_id: int, created_by: str,
    members: Optional[list[tuple[str, str]]] = None,
) -> list[dict[str, Any]]:
    """Internal bootstrap: creator becomes owner, then add validated members."""
    add_mandate_member(mandate_id, created_by, "owner", added_by=created_by)
    for email, role in members or []:
        add_mandate_member(mandate_id, email, role, added_by=created_by)
    return list_mandate_members(mandate_id)


def create_mandate(
    name: str, origins: Any, capabilities: Any, *,
    team_id: Optional[int] = None, created_by: str = "operator",
    max_actions: int = 25, require_approval: bool = True,
    expires_at: Optional[float] = None, note: str = "",
    members: Optional[list[Any]] = None,
) -> dict[str, Any]:
    """Persist a new mandate; raises ``ValueError`` on invalid input."""
    from backend.core.database import get_db

    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("mandate name is required")
    clean_name = clean_name[:120]
    clean_origins = normalize_origins(origins)
    clean_caps = normalize_capabilities(capabilities)
    try:
        cap_limit = int(max_actions)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_actions must be an integer") from exc
    if cap_limit < 1 or cap_limit > 100000:
        raise ValueError("max_actions must be between 1 and 100000")
    now = time.time()
    expiry: Optional[float] = None
    if expires_at is not None:
        try:
            expiry = float(expires_at)
        except (TypeError, ValueError) as exc:
            raise ValueError("expires_at must be a unix timestamp") from exc
        if expiry <= now:
            raise ValueError("expires_at must be in the future")
    if team_id is not None:
        try:
            team_id_int = int(team_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("team_id must be an integer") from exc
        from backend.core.teams import get_team

        if get_team(team_id_int) is None:
            raise ValueError(f"team {team_id_int} does not exist")
        team_id = team_id_int
    created = str(created_by or "operator").strip()[:80] or "operator"
    _normalize_member_email(created)
    validated_members = [_member_input(item) for item in (members or [])]
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO browser_mandates "
            "(name, team_id, created_by, origins_json, capabilities_json, "
            " max_actions, used_actions, require_approval, active, expires_at, "
            " note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?, ?, ?)",
            (
                clean_name, team_id, created,
                json.dumps(clean_origins, separators=(",", ":")),
                json.dumps(clean_caps, separators=(",", ":")),
                cap_limit, 1 if require_approval else 0, expiry,
                str(note or "")[:500], now, now,
            ),
        )
        conn.commit()
        mandate_id = int(cur.lastrowid)
    seed_mandate_members(mandate_id, created, validated_members)
    created_mandate = get_mandate(mandate_id)
    assert created_mandate is not None
    return created_mandate


def get_mandate(mandate_id: int) -> Optional[dict[str, Any]]:
    """Return one mandate with computed status (or None when missing)."""
    from backend.core.database import get_db

    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM browser_mandates WHERE id = ?", (int(mandate_id),),
        ).fetchone()
    return _row_to_mandate(row) if row is not None else None


def list_mandates(
    team_id: Optional[int] = None, *, include_revoked: bool = False,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """List mandates newest-first (optionally filtered by team)."""
    from backend.core.database import get_db

    bounded = max(1, min(int(limit or 100), 200))
    clauses: list[str] = []
    args: list[Any] = []
    if team_id is not None:
        clauses.append("team_id = ?")
        args.append(int(team_id))
    if not include_revoked:
        clauses.append("active = 1 AND revoked_at IS NULL")
    query = "SELECT * FROM browser_mandates"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    args.append(bounded)
    with get_db() as conn:
        rows = conn.execute(query, args).fetchall()
    now = time.time()
    return [_row_to_mandate(row, now) for row in rows]


def revoke_mandate(mandate_id: int) -> Optional[dict[str, Any]]:
    """Revoke a mandate immediately; returns None when it does not exist."""
    from backend.core.database import get_db

    now = time.time()
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM browser_mandates WHERE id = ?", (int(mandate_id),),
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE browser_mandates SET active = 0,"
            " revoked_at = COALESCE(revoked_at, ?), updated_at = ? "
            "WHERE id = ?",
            (now, now, int(mandate_id)),
        )
        conn.commit()
    return get_mandate(mandate_id)


def validate_mandate_for_session(
    mandate_id: int, allow_domains: list[str], require_approval: bool,
    *, actor: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    """Verify a mandate is usable, covers allowlist and actor has ``use``."""
    mandate = get_mandate(mandate_id)
    if mandate is None:
        raise MandateError(
            "mandate_not_found", f"no browser mandate with id {mandate_id}",
        )
    if mandate["status"] == "revoked":
        raise MandateError(
            "mandate_revoked", f"mandate {mandate_id} has been revoked",
        )
    if mandate["status"] == "expired":
        raise MandateError(
            "mandate_expired", f"mandate {mandate_id} has expired",
        )
    if mandate["status"] == "exhausted":
        raise MandateError(
            "mandate_limit", f"mandate {mandate_id} has no actions remaining",
        )
    for raw in allow_domains or []:
        host = _normalize_host(raw)
        if not host or not host_within_origins(host, mandate["origins"]):
            raise MandateError(
                "mandate_origin",
                f"requested allow_domain {raw!r} is outside mandate "
                f"{mandate['name']!r} origins {mandate['origins']}",
            )
    check_mandate_permission(mandate_id, actor, "use")
    effective_require = bool(require_approval or mandate["require_approval"])
    return mandate, effective_require


def consume_mandate_action(
    mandate_id: int, capability: str, *, target_url: str = "",
    actor: Optional[str] = None,
) -> dict[str, Any]:
    """Check scope/RBAC/expiry and atomically consume one action on a mandate."""
    from backend.core.database import get_db

    now = time.time()
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM browser_mandates WHERE id = ?", (int(mandate_id),),
        ).fetchone()
        if row is not None:
            mandate = _row_to_mandate(row, now)
            if mandate["status"] == "revoked":
                raise MandateError(
                    "mandate_revoked", f"mandate {mandate_id} has been revoked",
                )
            if mandate["status"] == "expired":
                raise MandateError(
                    "mandate_expired", f"mandate {mandate_id} has expired",
                )
            if mandate["status"] == "exhausted":
                raise MandateError(
                    "mandate_limit",
                    f"mandate {mandate_id} exhausted its "
                    f"{mandate['max_actions']} action budget",
                )
            cap = (capability or "").strip().lower()
            if cap not in mandate["capabilities"]:
                raise MandateError(
                    "mandate_capability",
                    f"capability {cap!r} is not granted by mandate "
                    f"{mandate['name']!r} ({', '.join(mandate['capabilities'])})",
                )
            if target_url:
                scheme, host = _host_of(target_url)
                if scheme in ("http", "https") and host:
                    if not host_within_origins(host, mandate["origins"]):
                        raise MandateError(
                            "mandate_origin",
                            f"{host} is outside mandate {mandate['name']!r} "
                            f"origins {mandate['origins']}",
                        )
            check_mandate_permission(int(mandate_id), actor, "use")
        else:
            mandate = None
            raise MandateError(
                "mandate_not_found", f"no browser mandate with id {mandate_id}",
            )
        cur = conn.execute(
            "UPDATE browser_mandates SET used_actions = used_actions + 1,"
            " updated_at = ? WHERE id = ? AND active = 1"
            " AND revoked_at IS NULL AND used_actions < max_actions",
            (now, int(mandate_id)),
        )
        if cur.rowcount == 0:
            raise MandateError(
                "mandate_limit",
                f"mandate {mandate_id} exhausted its action budget",
            )
        conn.commit()
    return {
        **mandate,
        "used_actions": mandate["used_actions"] + 1,
        "remaining_actions": max(0, mandate["remaining_actions"] - 1),
    }
