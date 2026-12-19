"""MCP 2026-07-28 protocol dispatcher (stateless Streamable HTTP).

The installed MCP SDK (``mcp`` 1.30.x, latest protocol 2025-11-25) implements
the legacy ``initialize`` handshake. This module layers the published
2026-07-28 revision on top of the same FastMCP registry without touching the
SDK:

* ``server/discover`` (MUST) with supported versions, capabilities,
  ``io.modelcontextprotocol/serverInfo``, instructions, ``ttlMs``/``cacheScope``.
* Per-request ``_meta`` (protocol version, client capabilities/info, logLevel);
  no ``initialize`` handshake, no ``Mcp-Session-Id``.
* Mandatory Streamable HTTP headers: ``MCP-Protocol-Version``, ``Mcp-Method``,
  ``Mcp-Name``, and ``Mcp-Param-*`` validation for ``x-mcp-header`` tool
  parameters. Base64 sentinel values are decoded before comparison.
* ``resultType`` on every result (``complete`` / ``input_required`` / ``task``).
* Multi Round-Trip Requests (MRTR): ``input_required`` results with
  ``inputRequests`` + signed ``requestState``; retry via ``inputResponses``.
* Structured tool output (``outputSchema`` + ``structuredContent``), and
  input-validation failures reported as tool execution errors (``isError``).
* Cacheable list/read results with ``ttlMs`` and ``cacheScope`` and
  deterministic ordering.
* Resources list/templates/read + ``subscriptions/listen`` SSE streams.
* Official tasks extension ``io.modelcontextprotocol/tasks``:
  server-directed task creation for long-running tool calls, ``tasks/get``,
  ``tasks/update`` and ``tasks/cancel`` (``tasks/list`` removed).
* OAuth 2.1 scope enforcement (``403 insufficient_scope`` + RFC 9728
  ``resource_metadata`` challenge) for signed JWT access tokens.

Requests from legacy clients (no 2026 `_meta` / new methods) fall through to
the underlying FastMCP Streamable HTTP app unchanged.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from starlette.responses import JSONResponse, StreamingResponse

from backend.mcp_mrtr import (
    McpInputRequired,
    client_supports_elicitation,
    decode_request_state,
    encode_request_state,
    mrtr_context,
    params_digest,
)
from backend.mcp_oauth import (
    AuthContext,
    bearer_challenge,
    protected_resource_metadata_url,
    request_base_url,
    required_scopes_for,
)

log = logging.getLogger("jambu.mcp.protocol")

PROTOCOL_VERSION = "2026-07-28"
LEGACY_VERSIONS = {"2025-03-26", "2025-06-18", "2025-11-25"}
NEW_METHODS = {
    "server/discover",
    "subscriptions/listen",
    "tasks/get",
    "tasks/update",
    "tasks/cancel",
    "tasks/list",
    "tasks/result",
}
MRTR_METHODS = {"tools/call", "resources/read", "prompts/get"}
METHODS = {
    "server/discover",
    "tools/list",
    "tools/call",
    "resources/list",
    "resources/templates/list",
    "resources/read",
    "prompts/list",
    "prompts/get",
    "tasks/get",
    "tasks/update",
    "tasks/cancel",
    "subscriptions/listen",
}
TASKS_EXTENSION = "io.modelcontextprotocol/tasks"
DEFAULT_TASK_TOOLS = (
    "browser_task",
    "browser_test_flow",
    "browser_test_plan",
    "browser_test_matrix",
    "browser_session_run",
)
TASK_TTL_MS = 10 * 60 * 1000
TASK_POLL_INTERVAL_MS = 250
LIST_TTL_MS = 60_000


# ---------------------------------------------------------------------------
# JSON-RPC errors
# ---------------------------------------------------------------------------

class RpcError(Exception):
    def __init__(
        self,
        code: int,
        message: str,
        data: Any = None,
        http_status: int = 200,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.http_status = http_status

    def to_dict(self, req_id: Any) -> dict[str, Any]:
        err: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _error_body(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _header_mismatch(message: str, req_id: Any = None) -> RpcError:
    return RpcError(-32020, message, http_status=400)


def _unsupported_version(req_id: Any, requested: str) -> RpcError:
    return RpcError(
        -32022,
        "Unsupported protocol version",
        data={"supported": [PROTOCOL_VERSION], "requested": requested},
        http_status=400,
    )


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _scope_headers(scope: dict[str, Any]) -> dict[str, str]:
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }


class _BodyReceiver:
    """Replay a consumed request body, then forward to the real receive."""

    def __init__(self, receive, body: bytes) -> None:
        self._receive = receive
        self._body = body
        self._sent = False

    async def __call__(self):
        if not self._sent:
            self._sent = True
            return {"type": "http.request", "body": self._body, "more_body": False}
        return await self._receive()


async def _read_body(receive) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunk = message.get("body") or b""
        chunks.append(chunk)
        size += len(chunk)
        if size > 16 * 1024 * 1024:
            raise RpcError(-32600, "Request body too large", http_status=413)
        if not message.get("more_body"):
            break
    return b"".join(chunks)


async def _send_json(send, status: int, payload: Any, headers: Optional[dict] = None):
    extra_headers = {}
    for key, value in (headers or {}).items():
        if key.lower() not in ("content-type", "content-length"):
            extra_headers[key] = value
    response = JSONResponse(payload, status_code=status, headers=extra_headers)
    await response({"type": "http"}, None, send)


def _send_no_content(send, status: int = 202):
    async def _run():
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [],
        })
        await send({"type": "http.response.body", "body": b""})
    return _run()


# ---------------------------------------------------------------------------
# Header value encoding (Base64 sentinel)
# ---------------------------------------------------------------------------

B64_PREFIX = "=?base64?"
B64_SUFFIX = "?="


def decode_header_value(raw: str, header_name: str = "header") -> tuple[Optional[str], Optional[str]]:
    """Decode a Streamable HTTP header value per 2026-07-28.

    Values may be plain printable ASCII or the Base64 sentinel
    ``=?base64?{base64}?=``. Control characters / non-ASCII without the
    sentinel are invalid.
    """
    if raw is None:
        return None, f"{header_name} is missing"
    value = raw.strip()
    if not value:
        return None, f"{header_name} is empty"
    if value.startswith(B64_PREFIX) and value.endswith(B64_SUFFIX):
        payload = value[len(B64_PREFIX):-len(B64_SUFFIX)]
        if not payload:
            return None, f"{header_name} has empty base64 payload"
        try:
            decoded = base64.b64decode(payload, validate=True).decode("utf-8")
        except Exception:  # noqa: BLE001 - malformed base64
            return None, f"{header_name} has invalid base64 encoding"
        return decoded, None
    for ch in value:
        code = ord(ch)
        if code < 0x20 or code > 0x7E:
            return None, f"{header_name} contains invalid characters"
    return value, None


def collect_mcp_param_expectations(
    schema: dict[str, Any], arguments: dict[str, Any],
) -> dict[str, Any]:
    """Map ``x-mcp-header`` annotations to expected values from arguments.

    A property annotated with ``x-mcp-header: "Name"`` must be mirrored in
    ``Mcp-Param-Name`` when present and non-null; must be absent when the
    argument is absent or null.
    """
    expected: dict[str, Any] = {}

    def walk(sub_schema: Any, value: Any) -> None:
        if not isinstance(sub_schema, dict):
            return
        props = sub_schema.get("properties")
        if not isinstance(props, dict):
            return
        source = value if isinstance(value, dict) else {}
        for prop, prop_schema in props.items():
            if not isinstance(prop_schema, dict):
                continue
            header_name = prop_schema.get("x-mcp-header")
            if isinstance(header_name, str) and header_name.strip():
                if prop in source and source[prop] is not None:
                    expected[header_name.strip()] = source[prop]
                else:
                    expected[header_name.strip()] = None
            if prop in source and isinstance(source[prop], dict):
                walk(prop_schema, source[prop])

    walk(schema, arguments)
    return expected


def _value_to_header_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def validate_header_matching(
    headers: dict[str, str],
    *,
    method: str,
    params: dict[str, Any],
    schema: Optional[dict[str, Any]] = None,
    arguments: Optional[dict[str, Any]] = None,
) -> None:
    """Validate 2026-07-28 Streamable HTTP headers against request body.

    Raises ``RpcError(-32020, ..., http_status=400)`` on mismatch.
    """
    header_version = headers.get("mcp-protocol-version")
    meta = params.get("_meta") if isinstance(params, dict) else None
    meta = meta if isinstance(meta, dict) else {}
    meta_version = meta.get("io.modelcontextprotocol/protocolVersion")
    if header_version is None:
        raise _header_mismatch("Header mismatch: missing MCP-Protocol-Version header")
    if meta_version is None:
        raise _unsupported_version(None, header_version)
    if str(header_version) != str(meta_version):
        raise _header_mismatch(
            "Header mismatch: MCP-Protocol-Version header "
            f"'{header_version}' does not match body value '{meta_version}'"
        )
    if str(meta_version) != PROTOCOL_VERSION:
        raise _unsupported_version(None, str(meta_version))

    mcp_method = headers.get("mcp-method")
    if mcp_method is None:
        raise _header_mismatch("Header mismatch: missing Mcp-Method header")
    if mcp_method != method:
        raise _header_mismatch(
            f"Header mismatch: Mcp-Method header value '{mcp_method}' "
            f"does not match body value '{method}'"
        )

    if method in ("tools/call", "prompts/get", "resources/read"):
        source_key = "uri" if method == "resources/read" else "name"
        body_value = params.get(source_key) if isinstance(params, dict) else None
        raw_name = headers.get("mcp-name")
        if raw_name is None:
            raise _header_mismatch("Header mismatch: missing Mcp-Name header")
        decoded, err = decode_header_value(raw_name, "Mcp-Name")
        if err:
            raise _header_mismatch(f"Header mismatch: {err}")
        if body_value is None:
            raise _header_mismatch(
                "Header mismatch: Mcp-Name header present but body has no "
                f"'{source_key}' value"
            )
        if decoded != str(body_value):
            raise _header_mismatch(
                f"Header mismatch: Mcp-Name header value '{decoded}' "
                f"does not match body value '{body_value}'"
            )

    # Validate syntax of every Mcp-Param-* header present.
    decoded_params: dict[str, str] = {}
    for key, raw in headers.items():
        if not key.startswith("mcp-param-"):
            continue
        name = key[len("mcp-param-"):]
        if not name:
            raise _header_mismatch("Header mismatch: empty Mcp-Param- name")
        decoded, err = decode_header_value(raw, f"Mcp-Param-{name}")
        if err:
            raise _header_mismatch(f"Header mismatch: {err}")
        decoded_params[name] = decoded or ""

    if schema is not None:
        expected = collect_mcp_param_expectations(schema, arguments or {})
        for header_name, value in expected.items():
            key = header_name.lower()
            present = key in decoded_params
            if value is None:
                if present:
                    raise _header_mismatch(
                        f"Header mismatch: Mcp-Param-{header_name} must be omitted "
                        "when the parameter is absent or null"
                    )
                continue
            if not present:
                raise _header_mismatch(
                    f"Header mismatch: missing Mcp-Param-{header_name} header"
                )
            wanted = _value_to_header_text(value)
            if decoded_params[key] != wanted:
                raise _header_mismatch(
                    f"Header mismatch: Mcp-Param-{header_name} value "
                    f"'{decoded_params[key]}' does not match body value '{wanted}'"
                )


# ---------------------------------------------------------------------------
# Subscriptions hub
# ---------------------------------------------------------------------------

@dataclass
class _Subscription:
    sub_id: Any
    filters: dict[str, Any]
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)


class SubscriptionHub:
    def __init__(self) -> None:
        self._subs: list[_Subscription] = []

    def subscribe(self, sub_id: Any, filters: dict[str, Any]) -> _Subscription:
        sub = _Subscription(sub_id=sub_id, filters=dict(filters or {}))
        self._subs.append(sub)
        return sub

    def unsubscribe(self, sub: _Subscription) -> None:
        try:
            self._subs.remove(sub)
        except ValueError:
            pass

    @staticmethod
    def acknowledged_filter(filters: dict[str, Any]) -> dict[str, Any]:
        ack: dict[str, Any] = {}
        if filters.get("toolsListChanged"):
            ack["toolsListChanged"] = True
        if filters.get("resourcesListChanged"):
            ack["resourcesListChanged"] = True
        resources = filters.get("resourceSubscriptions")
        if isinstance(resources, list):
            uris = [str(u) for u in resources if isinstance(u, str) and u]
            if uris:
                ack["resourceSubscriptions"] = uris
        return ack

    @staticmethod
    def matches(
        filters: dict[str, Any], method: str, params: Optional[dict[str, Any]],
    ) -> bool:
        params = params or {}
        if method == "notifications/tools/list_changed":
            return bool(filters.get("toolsListChanged"))
        if method == "notifications/resources/list_changed":
            return bool(filters.get("resourcesListChanged"))
        if method == "notifications/resources/updated":
            uris = filters.get("resourceSubscriptions") or []
            return str(params.get("uri") or "") in [str(u) for u in uris]
        return False

    @staticmethod
    def format_notification(
        sub_id: Any, method: str, params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "method": method,
            "params": {
                **(params or {}),
                "_meta": {
                    "io.modelcontextprotocol/subscriptionId": sub_id,
                },
            },
        }

    def publish(self, method: str, params: Optional[dict[str, Any]] = None) -> int:
        """Queue a notification locally to every matching subscription."""
        sent = 0
        params = params or {}
        for sub in list(self._subs):
            if not self.matches(sub.filters, method, params):
                continue
            sub.queue.put_nowait(self.format_notification(sub.sub_id, method, params))
            sent += 1
        return sent


HUB = SubscriptionHub()


def publish_resource_updated(uri: str) -> int:
    """Persist a resource-updated event for durable/cross-process delivery."""
    return TASKS.record_event("notifications/resources/updated", {"uri": uri})


def publish_tools_list_changed() -> int:
    """Persist a tools-list-changed event for durable/cross-process delivery."""
    return TASKS.record_event("notifications/tools/list_changed", {})


# ---------------------------------------------------------------------------
# Tasks extension store
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z",
    )


def configured_task_tools() -> set[str]:
    raw = os.environ.get("JAMBU_MCP_TASK_TOOLS")
    if raw is None:
        return set(DEFAULT_TASK_TOOLS)
    value = raw.strip().lower()
    if value in ("", "none", "off", "0", "false"):
        return set()
    return {part.strip() for part in raw.split(",") if part.strip()}


def _client_has_tasks_extension(caps: dict[str, Any]) -> bool:
    if not isinstance(caps, dict):
        return False
    extensions = caps.get("extensions")
    if not isinstance(extensions, dict):
        return False
    return isinstance(extensions.get(TASKS_EXTENSION), dict)


@dataclass
class TaskRecord:
    task_id: str
    tool: str
    arguments: dict[str, Any]
    params: dict[str, Any]
    meta: dict[str, Any]
    auth: Optional[AuthContext]
    protocol: Optional["McpProtocol2026"] = None
    store: Optional["TaskStore"] = None
    status: str = "working"
    status_message: Optional[str] = None
    created_at: str = field(default_factory=_now_iso)
    created_epoch: float = field(default_factory=time.time)
    last_updated_at: str = field(default_factory=_now_iso)
    ttl_ms: int = TASK_TTL_MS
    poll_interval_ms: int = TASK_POLL_INTERVAL_MS
    result: Optional[dict[str, Any]] = None
    error: Optional[dict[str, Any]] = None
    input_requests: Optional[dict[str, Any]] = None
    mrtr_state_data: Optional[dict[str, Any]] = None
    runner: Optional[asyncio.Task] = None

    def _save(self) -> None:
        if self.store is not None:
            try:
                self.store.persist(self)
            except Exception:  # noqa: BLE001 - persistence failure must not crash the runner
                log.warning("Failed to persist MCP task %s", self.task_id, exc_info=True)

    def seed(self) -> dict[str, Any]:
        return {
            "taskId": self.task_id,
            "status": self.status,
            "createdAt": self.created_at,
            "lastUpdatedAt": self.last_updated_at,
            "ttlMs": self.ttl_ms,
            "pollIntervalMs": self.poll_interval_ms,
        }

    def detailed(self) -> dict[str, Any]:
        data = self.seed()
        if self.status == "completed":
            data["result"] = self.result
        elif self.status == "failed":
            data["error"] = self.error
        elif self.status == "input_required":
            data["inputRequests"] = self.input_requests or {}
        if self.status_message:
            data["statusMessage"] = self.status_message
        return data

    def start(self) -> None:
        self.runner = asyncio.create_task(self._run())

    async def _run(
        self,
        input_responses: Optional[dict[str, Any]] = None,
        state_data: Optional[dict[str, Any]] = None,
    ) -> None:
        try:
            kind, payload, new_state = await self.protocol.execute_tool(
                self.tool, self.arguments,
                params=self.params, meta=self.meta, auth=self.auth,
                input_responses=input_responses,
                state_payload=state_data if state_data is not None else self.mrtr_state_data,
            )
            self.last_updated_at = _now_iso()
            if kind == "input_required":
                self.status = "input_required"
                self.status_message = "Waiting for client input"
                self.input_requests = payload.get("inputRequests") or {}
                self.mrtr_state_data = new_state
                self.result = None
            else:
                self.status = "completed"
                self.status_message = None
                self.result = _result_payload(payload)
                self.input_requests = None
        except asyncio.CancelledError:
            self.status = "cancelled"
            self.status_message = "Task cancelled"
            self.last_updated_at = _now_iso()
            self._save()
            raise
        except RpcError as exc:
            self.status = "failed"
            self.status_message = "Task failed with a JSON-RPC error"
            err: dict[str, Any] = {"code": exc.code, "message": exc.message}
            if exc.data is not None:
                err["data"] = exc.data
            self.error = err
            self.last_updated_at = _now_iso()
        except Exception as exc:  # noqa: BLE001
            log.warning("MCP task %s failed", self.task_id, exc_info=True)
            self.status = "failed"
            self.status_message = "Task execution failed"
            self.error = {"code": -32603, "message": str(exc)}
            self.last_updated_at = _now_iso()
        self._save()

    def update(self, input_responses: dict[str, Any]) -> None:
        if self.status != "input_required":
            return
        self.status = "working"
        self.status_message = None
        self.last_updated_at = _now_iso()
        self._save()
        self.runner = asyncio.create_task(self._run(input_responses=input_responses))

    def cancel(self) -> None:
        if self.status in ("completed", "failed", "cancelled"):
            return
        if self.runner is not None and not self.runner.done():
            self.runner.cancel()
        self.status = "cancelled"
        self.status_message = "Task cancelled"
        self.last_updated_at = _now_iso()
        self._save()


def _task_db_path() -> str:
    """SQLite path for durable MCP task state.

    ``JAMBU_MCP_TASK_DB`` overrides; otherwise the engine database path
    (``JAMBU_DB_PATH`` / ``rag_data.db``) is reused so a deployed engine has
    one backup/retention story.
    """
    return (
        (os.environ.get("JAMBU_MCP_TASK_DB") or "").strip()
        or (os.environ.get("JAMBU_DB_PATH") or "").strip()
        or "rag_data.db"
    )


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS mcp_tasks (
        task_id TEXT PRIMARY KEY,
        tool TEXT NOT NULL,
        arguments_json TEXT NOT NULL,
        params_json TEXT NOT NULL,
        meta_json TEXT NOT NULL,
        auth_json TEXT,
        status TEXT NOT NULL,
        status_message TEXT,
        created_at TEXT NOT NULL,
        created_epoch REAL NOT NULL,
        last_updated_at TEXT NOT NULL,
        ttl_ms INTEGER NOT NULL,
        poll_interval_ms INTEGER NOT NULL,
        result_json TEXT,
        error_json TEXT,
        input_requests_json TEXT,
        mrtr_state_data_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mcp_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at REAL NOT NULL,
        method TEXT NOT NULL,
        params_json TEXT NOT NULL
    )
    """,
)


def _auth_to_json(auth: Optional[AuthContext]) -> Optional[str]:
    if auth is None:
        return None
    return json.dumps({
        "principal": auth.principal,
        "token_kind": auth.token_kind,
        "scopes": sorted(auth.scopes) if auth.scopes is not None else None,
    }, separators=(",", ":"))


def _auth_from_json(raw: Optional[str]) -> Optional[AuthContext]:
    if not raw:
        return None
    data = json.loads(raw)
    scopes = data.get("scopes")
    return AuthContext(
        principal=str(data.get("principal") or "unknown"),
        token_kind=str(data.get("token_kind") or "unknown"),
        scopes=frozenset(scopes) if scopes is not None else None,
    )


class TaskStore:
    """Durable MCP task state machine backed by SQLite.

    A record is committed before ``CreateTaskResult`` is returned. On process
    restart, ``working`` tasks (whose asyncio runner died with the old
    process) are marked failed; ``input_required`` tasks remain resumable via
    ``tasks/update`` because their tool, arguments, auth principal/scopes and
    MRTR state were persisted. Terminal tasks keep their final result/error.
    """

    def __init__(self, db_path: Optional[str] = None) -> None:
        self._tasks: dict[str, TaskRecord] = {}
        self._explicit_path = db_path
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()
        self._recover_orphaned_working()

    def _resolve_path(self) -> str:
        return self._explicit_path or _task_db_path()

    @contextmanager
    def _connect(self):
        path = self._resolve_path()
        if path == ":memory:":
            with self._lock:
                if self._mem_conn is None:
                    conn = sqlite3.connect(":memory:", check_same_thread=False)
                    conn.row_factory = sqlite3.Row
                    for statement in _SCHEMA_STATEMENTS:
                        conn.execute(statement)
                    conn.commit()
                    self._mem_conn = conn
                self._ensure_schema(self._mem_conn)
                try:
                    yield self._mem_conn
                    self._mem_conn.commit()
                finally:
                    pass
            return
        conn = sqlite3.connect(path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            self._ensure_schema(conn)
            yield conn
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        for statement in _SCHEMA_STATEMENTS:
            conn.execute(statement)

    def _recover_orphaned_working(self) -> None:
        """Mark tasks whose in-process runner died with the previous process."""
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT task_id, created_epoch FROM mcp_tasks "
                    "WHERE status = 'working'"
                ).fetchall()
                for row in rows:
                    conn.execute(
                        "UPDATE mcp_tasks SET status = 'failed', "
                        "status_message = ?, error_json = ?, last_updated_at = ? "
                        "WHERE task_id = ?",
                        (
                            "Task interrupted by server restart",
                            json.dumps({
                                "code": -32603,
                                "message": (
                                    "Task interrupted before completion "
                                    "(server restarted)"
                                ),
                            }, separators=(",", ":")),
                            _now_iso(),
                            row["task_id"],
                        ),
                    )
        except Exception:  # noqa: BLE001
            log.warning("MCP task recovery scan failed", exc_info=True)

    @staticmethod
    def _row_params(record: TaskRecord) -> tuple:
        return (
            record.task_id,
            record.tool,
            json.dumps(record.arguments, separators=(",", ":"), default=str),
            json.dumps(record.params, separators=(",", ":"), default=str),
            json.dumps(record.meta, separators=(",", ":"), default=str),
            _auth_to_json(record.auth),
            record.status,
            record.status_message,
            record.created_at,
            float(record.created_epoch),
            record.last_updated_at,
            int(record.ttl_ms),
            int(record.poll_interval_ms),
            json.dumps(record.result, separators=(",", ":"), default=str)
            if record.result is not None else None,
            json.dumps(record.error, separators=(",", ":"), default=str)
            if record.error is not None else None,
            json.dumps(record.input_requests, separators=(",", ":"), default=str)
            if record.input_requests is not None else None,
            json.dumps(record.mrtr_state_data, separators=(",", ":"), default=str)
            if record.mrtr_state_data is not None else None,
        )

    def persist(self, record: TaskRecord) -> None:
        sql = """
            INSERT OR REPLACE INTO mcp_tasks (
                task_id, tool, arguments_json, params_json, meta_json, auth_json,
                status, status_message, created_at, created_epoch,
                last_updated_at, ttl_ms, poll_interval_ms, result_json,
                error_json, input_requests_json, mrtr_state_data_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        with self._connect() as conn:
            conn.execute(sql, self._row_params(record))

    def _inflate(self, row: sqlite3.Row) -> TaskRecord:
        def load(name: str) -> Any:
            raw = row[name]
            return json.loads(raw) if raw else None

        return TaskRecord(
            task_id=row["task_id"],
            tool=row["tool"],
            arguments=load("arguments_json") or {},
            params=load("params_json") or {},
            meta=load("meta_json") or {},
            auth=_auth_from_json(row["auth_json"]),
            store=self,
            status=row["status"],
            status_message=row["status_message"],
            created_at=row["created_at"],
            created_epoch=float(row["created_epoch"]),
            last_updated_at=row["last_updated_at"],
            ttl_ms=int(row["ttl_ms"]),
            poll_interval_ms=int(row["poll_interval_ms"]),
            result=load("result_json"),
            error=load("error_json"),
            input_requests=load("input_requests_json"),
            mrtr_state_data=load("mrtr_state_data_json"),
        )

    def _load(self, task_id: str) -> Optional[TaskRecord]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM mcp_tasks WHERE task_id = ?", (task_id,),
                ).fetchone()
        except Exception:  # noqa: BLE001
            log.warning("MCP task load failed for %s", task_id, exc_info=True)
            return None
        if row is None:
            return None
        return self._inflate(row)

    def _expire_if_needed(self, record: TaskRecord) -> None:
        if record.status not in ("working", "input_required"):
            return
        expires = record.created_epoch + max(record.ttl_ms, 0) / 1000.0
        if time.time() <= expires:
            return
        record.status = "failed"
        record.status_message = "Task TTL expired"
        record.error = {"code": -32603, "message": "Task TTL expired"}
        record.last_updated_at = _now_iso()
        record._save()

    def create(
        self,
        *,
        tool: str,
        arguments: dict[str, Any],
        params: dict[str, Any],
        meta: dict[str, Any],
        auth: Optional[AuthContext],
        protocol: "McpProtocol2026",
    ) -> TaskRecord:
        task_id = f"tsk_{uuid.uuid4().hex}"
        record = TaskRecord(
            task_id=task_id, tool=tool, arguments=arguments, params=params,
            meta=meta, auth=auth, protocol=protocol, store=self,
        )
        # Durable before returning CreateTaskResult: tasks/get must resolve.
        self.persist(record)
        self._tasks[task_id] = record
        record.start()
        return record

    def get(self, task_id: str) -> Optional[TaskRecord]:
        record = self._tasks.get(task_id)
        if record is None:
            record = self._load(task_id)
            if record is not None:
                self._tasks[task_id] = record
        if record is not None:
            self._expire_if_needed(record)
        return record

    def clear(self) -> None:
        for record in list(self._tasks.values()):
            if record.runner is not None and not record.runner.done():
                record.runner.cancel()
        self._tasks.clear()
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM mcp_tasks")
                conn.execute("DELETE FROM mcp_events")
        except Exception:  # noqa: BLE001
            log.debug("MCP task table clear failed", exc_info=True)

    # -- durable subscription notification log -----------------------------
    def record_event(self, method: str, params: Optional[dict[str, Any]] = None) -> int:
        """Persist a notification event for cross-process subscription polling."""
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO mcp_events (created_at, method, params_json) "
                "VALUES (?, ?, ?)",
                (
                    time.time(), method,
                    json.dumps(params or {}, separators=(",", ":"), default=str),
                ),
            )
            # Bound storage: retain the most recent 2000 events.
            conn.execute(
                "DELETE FROM mcp_events WHERE id <= "
                "(SELECT COALESCE(MAX(id), 0) - 2000 FROM mcp_events)"
            )
            return int(cursor.lastrowid or 0)

    def latest_event_id(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id FROM mcp_events"
            ).fetchone()
            return int(row["max_id"] if row else 0)

    def events_after(
        self, after_id: int, limit: int = 200,
    ) -> list[tuple[int, str, dict[str, Any]]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, method, params_json FROM mcp_events "
                "WHERE id > ? ORDER BY id ASC LIMIT ?",
                (int(after_id), int(limit)),
            ).fetchall()
        events = []
        for row in rows:
            try:
                params = json.loads(row["params_json"] or "{}")
            except Exception:  # noqa: BLE001
                params = {}
            events.append((int(row["id"]), str(row["method"]), params))
        return events


TASKS = TaskStore()


def reset_protocol_state() -> None:
    TASKS.clear()
    HUB._subs.clear()  # noqa: SLF001


# ---------------------------------------------------------------------------
# Protocol dispatcher
# ---------------------------------------------------------------------------

def server_info() -> dict[str, Any]:
    from backend import __version__

    return {
        "name": "Jambubrowser",
        "title": "Jambubrowser Sovereign Engine",
        "version": __version__,
    }


def server_capabilities() -> dict[str, Any]:
    return {
        "tools": {"listChanged": False},
        "resources": {"subscribe": True, "listChanged": False},
        "prompts": {"listChanged": False},
        "extensions": {
            TASKS_EXTENSION: {},
            "io.modelcontextprotocol/ui": {},
        },
    }


def _result_payload(body: dict[str, Any], result_type: str = "complete") -> dict[str, Any]:
    data = {"resultType": result_type}
    data.update(body)
    meta = data.get("_meta")
    meta = dict(meta) if isinstance(meta, dict) else {}
    meta.setdefault("io.modelcontextprotocol/serverInfo", server_info())
    data["_meta"] = meta
    return data


def _tool_to_mcp(tool: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description or "",
        "inputSchema": tool.parameters,
    }
    if getattr(tool, "title", None):
        data["title"] = tool.title
    schema = getattr(tool, "output_schema", None)
    if schema:
        data["outputSchema"] = schema
    annotations = getattr(tool, "annotations", None)
    if annotations is not None:
        if hasattr(annotations, "model_dump"):
            data["annotations"] = annotations.model_dump(
                mode="json", exclude_none=True, by_alias=True,
            )
        else:
            data["annotations"] = annotations
    icons = getattr(tool, "icons", None)
    if icons:
        data["icons"] = [
            i.model_dump(mode="json", exclude_none=True, by_alias=True)
            if hasattr(i, "model_dump") else i for i in icons
        ]
    meta = getattr(tool, "meta", None)
    if meta:
        data["_meta"] = meta
    return data


def _serialize_model(item: Any) -> Any:
    if hasattr(item, "model_dump"):
        return item.model_dump(mode="json", exclude_none=True, by_alias=True)
    return item


class McpProtocol2026:
    """ASGI app that serves 2026-07-28 JSON-RPC and delegates legacy traffic."""

    def __init__(self, fallback_app) -> None:
        self.fallback = fallback_app

    # -- ASGI entry ---------------------------------------------------------
    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.fallback(scope, receive, send)
        headers = _scope_headers(scope)
        http_method = scope.get("method", "GET").upper()
        proto_header = headers.get("mcp-protocol-version")

        if http_method != "POST":
            if proto_header == PROTOCOL_VERSION or headers.get("mcp-method"):
                # 2026-07-28 removes the GET SSE stream; only POST is served.
                await _send_json(
                    send, 405,
                    _error_body(
                        None, -32600,
                        "Method not allowed: 2026-07-28 Streamable HTTP uses POST only",
                    ),
                    headers={"Allow": "POST"},
                )
                return
            return await self.fallback(scope, receive, send)

        try:
            body_bytes = await _read_body(receive)
        except RpcError as exc:
            return await _send_json(send, exc.http_status, _error_body(None, exc.code, exc.message))
        receiver = _BodyReceiver(receive, body_bytes)

        try:
            parsed = json.loads(body_bytes.decode("utf-8")) if body_bytes else None
        except Exception:  # noqa: BLE001 - malformed JSON
            if proto_header == PROTOCOL_VERSION:
                await _send_json(send, 400, _error_body(None, -32700, "Parse error: invalid JSON"))
                return
            return await self.fallback(scope, receiver, send)

        if not self._is_2026_request(parsed, proto_header):
            return await self.fallback(scope, receiver, send)

        # From here on the request is treated as 2026-07-28 (including
        # malformed/unsupported-version requests that try to use the new
        # surface, so they receive modern errors).
        try:
            await self._dispatch(scope, receiver, send, headers, parsed)
        except RpcError as exc:
            req_id = parsed.get("id") if isinstance(parsed, dict) else None
            await _send_json(send, exc.http_status, exc.to_dict(req_id))
        except Exception:  # noqa: BLE001
            log.exception("MCP 2026-07-28 request failed")
            req_id = parsed.get("id") if isinstance(parsed, dict) else None
            await _send_json(
                send, 500, _error_body(req_id, -32603, "Internal error"),
            )

    @staticmethod
    def _is_2026_request(parsed: Any, proto_header: Optional[str]) -> bool:
        if isinstance(parsed, list):
            return any(McpProtocol2026._is_2026_request(item, proto_header) for item in parsed)
        if not isinstance(parsed, dict):
            return proto_header == PROTOCOL_VERSION or bool(proto_header)
        method = parsed.get("method")
        if method in NEW_METHODS or (
            isinstance(method, str) and method.startswith(("tasks/", "subscriptions/"))
        ):
            return True
        params = parsed.get("params")
        if isinstance(params, dict):
            meta = params.get("_meta")
            if isinstance(meta, dict) and any(
                key.startswith("io.modelcontextprotocol/") for key in meta
            ):
                return True
        if proto_header:
            # Legacy SDK clients send their negotiated version header on
            # follow-up requests; route those to the legacy handshake app.
            if proto_header in LEGACY_VERSIONS:
                return False
            return True
        return False

    async def _dispatch(self, scope, receive, send, headers, parsed):
        auth = scope.get("jambu_mcp_auth")
        if isinstance(parsed, list):
            if not parsed:
                raise RpcError(-32600, "Invalid Request: empty batch", http_status=400)
            responses = []
            for item in parsed:
                resp = await self._handle_single(
                    item, scope=scope, headers=headers, auth=auth,
                    send=None, allow_stream=False,
                )
                if resp is not None:
                    responses.append(resp[1])
            await _send_json(send, 200, responses)
            return

        req_id, payload, status, extra_headers, stream = await self._handle_single(
            parsed, scope=scope, headers=headers, auth=auth,
            send=None, allow_stream=True,
        )
        if stream is not None:
            response = StreamingResponse(
                stream,
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                },
            )
            await response(scope, receive, send)
            return
        if payload is None:
            await _send_no_content(send, status or 202)
            return
        await _send_json(send, status or 200, payload, headers=extra_headers)

    # -- single JSON-RPC message -------------------------------------------
    async def _handle_single(
        self,
        body: Any,
        *,
        scope: dict[str, Any],
        headers: dict[str, str],
        auth: Optional[AuthContext],
        send: Any,
        allow_stream: bool,
    ):
        if not isinstance(body, dict):
            raise RpcError(-32600, "Invalid Request", http_status=400)
        req_id = body.get("id") if "id" in body else None
        has_id = "id" in body
        method = body.get("method")
        params = body.get("params")
        if params is None:
            params = {}
        if body.get("jsonrpc") != "2.0" or not isinstance(method, str):
            raise RpcError(
                -32600, "Invalid Request: jsonrpc '2.0' and method required",
                http_status=400,
            )
        if not isinstance(params, dict):
            raise RpcError(-32602, "Invalid params: params must be an object")

        # Notifications have no id and receive no JSON-RPC response.
        if not has_id:
            if method == "notifications/cancelled":
                return req_id, None, 202, None, None
            return req_id, None, 202, None, None

        meta = params.get("_meta")
        if meta is not None and not isinstance(meta, dict):
            raise RpcError(-32600, "Invalid Request: _meta must be an object", http_status=400)
        # Header + version + per-request metadata validation.
        try:
            validate_header_matching(
                headers, method=method, params=params,
            )
        except RpcError as exc:
            exc.data = exc.data
            raise RpcError(
                exc.code, exc.message, data=exc.data, http_status=exc.http_status,
            ) from exc
        meta = meta if isinstance(meta, dict) else {}
        caps = meta.get("io.modelcontextprotocol/clientCapabilities") or {}
        if not isinstance(caps, dict):
            raise RpcError(-32600, "clientCapabilities must be an object", http_status=400)
        # logLevel is accepted (deprecated logging); no notifications emitted.
        log_level = meta.get("io.modelcontextprotocol/logLevel")
        if log_level is not None and not isinstance(log_level, str):
            raise RpcError(-32602, "logLevel must be a string")

        if method not in METHODS:
            # Unimplemented / removed methods (initialize, ping, tasks/list,
            # logging/setLevel, resources/subscribe, roots/list, sampling...)
            raise RpcError(-32601, f"Method not found: {method}", http_status=404)

        # Scope step-up check for signed JWT tokens.
        required = required_scopes_for(method, params)
        if auth is not None and not auth.has_scopes(required):
            missing = sorted(
                required - set(auth.scopes or frozenset())
            ) or sorted(required)
            base = request_base_url(scope)
            challenge = bearer_challenge(
                resource_metadata_url=protected_resource_metadata_url(base),
                scope=" ".join(missing),
                error="insufficient_scope",
                error_description="Insufficient scope for this MCP method",
            )
            log.info("MCP scope step-up required: %s", missing)
            return (
                req_id,
                {
                    "error": "insufficient_scope",
                    "error_description": "Insufficient scope for this MCP method",
                    "required_scopes": sorted(required),
                    "missing_scopes": missing,
                },
                403,
                {"WWW-Authenticate": challenge},
                None,
            )

        # MRTR retry fields.
        input_responses = None
        state_payload = None
        if method in MRTR_METHODS:
            raw_responses = params.get("inputResponses")
            if raw_responses is not None:
                if not isinstance(raw_responses, dict):
                    raise RpcError(-32602, "inputResponses must be an object")
                input_responses = raw_responses
            raw_state = params.get("requestState")
            if raw_state is not None:
                if not isinstance(raw_state, str):
                    raise RpcError(-32602, "requestState must be a string")
                principal = auth.principal if auth else "anonymous"
                state_payload, state_err = decode_request_state(
                    raw_state,
                    method=method,
                    digest=params_digest(params),
                    principal=principal,
                )
                if state_err:
                    raise RpcError(-32602, state_err)

        if method == "server/discover":
            result = self._discover_result()
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "tools/list":
            mcp = self._mcp()
            tools = sorted(mcp._tool_manager.list_tools(), key=lambda t: t.name)
            result = _result_payload({
                "tools": [_tool_to_mcp(t) for t in tools],
                "ttlMs": LIST_TTL_MS,
                "cacheScope": "public",
            })
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "resources/list":
            mcp = self._mcp()
            resources = await mcp.list_resources()
            items = sorted(
                (_serialize_model(r) for r in resources),
                key=lambda r: str(r.get("uri", "")),
            )
            result = _result_payload({
                "resources": items,
                "ttlMs": LIST_TTL_MS,
                "cacheScope": "public",
            })
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "resources/templates/list":
            mcp = self._mcp()
            templates = await mcp.list_resource_templates()
            items = sorted(
                (_serialize_model(t) for t in templates),
                key=lambda t: str(t.get("uriTemplate", "")),
            )
            result = _result_payload({
                "resourceTemplates": items,
                "ttlMs": LIST_TTL_MS,
                "cacheScope": "public",
            })
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "prompts/list":
            mcp = self._mcp()
            try:
                prompts = await mcp.list_prompts()
            except Exception:  # noqa: BLE001
                prompts = []
            items = sorted(
                (_serialize_model(p) for p in prompts),
                key=lambda p: str(p.get("name", "")),
            )
            result = _result_payload({
                "prompts": items,
                "ttlMs": LIST_TTL_MS,
                "cacheScope": "public",
            })
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "prompts/get":
            name = params.get("name")
            if not isinstance(name, str) or not name:
                raise RpcError(-32602, "Invalid params: name is required")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise RpcError(-32602, "Invalid params: arguments must be an object")
            mcp = self._mcp()
            try:
                prompt_result = await mcp.get_prompt(name, arguments)
            except Exception as exc:  # noqa: BLE001
                raise RpcError(-32602, f"Unknown prompt: {name} ({exc})") from exc
            result = _result_payload(_serialize_model(prompt_result))
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                raise RpcError(-32602, "Invalid params: uri is required")
            try:
                kind, payload, new_state = await self._read_resource(
                    uri, params=params, meta=meta, auth=auth,
                    input_responses=input_responses, state_payload=state_payload,
                )
            except RpcError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise RpcError(-32602, "Resource not found", data={"uri": uri}) from exc
            if kind == "input_required":
                result = self._mrtr_result(
                    payload, new_state, method=method, params=params, auth=auth,
                )
                return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None
            result = _result_payload(payload)
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "tools/call":
            return await self._handle_tools_call(
                req_id, params=params, meta=meta, caps=caps, auth=auth,
                headers=headers, input_responses=input_responses,
                state_payload=state_payload,
            )

        if method == "tasks/get":
            task_id = params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                raise RpcError(-32602, "Invalid params: taskId is required")
            record = TASKS.get(task_id)
            if record is None:
                raise RpcError(-32602, f"Unknown task: {task_id}", data={"taskId": task_id})
            result = _result_payload(record.detailed())
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "tasks/update":
            task_id = params.get("taskId")
            responses = params.get("inputResponses")
            if not isinstance(task_id, str) or not task_id:
                raise RpcError(-32602, "Invalid params: taskId is required")
            if not isinstance(responses, dict):
                raise RpcError(-32602, "Invalid params: inputResponses must be an object")
            record = TASKS.get(task_id)
            if record is None:
                raise RpcError(-32602, f"Unknown task: {task_id}", data={"taskId": task_id})
            if record.protocol is None:
                record.protocol = self
            record.update(responses)
            result = _result_payload({})
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "tasks/cancel":
            task_id = params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                raise RpcError(-32602, "Invalid params: taskId is required")
            record = TASKS.get(task_id)
            if record is None:
                raise RpcError(-32602, f"Unknown task: {task_id}", data={"taskId": task_id})
            record.cancel()
            result = _result_payload({})
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        if method == "subscriptions/listen":
            if not allow_stream:
                raise RpcError(-32600, "subscriptions/listen is not allowed in a batch")
            filters = params.get("notifications")
            if filters is None:
                filters = {}
            if not isinstance(filters, dict):
                raise RpcError(-32602, "Invalid params: notifications must be an object")
            sub = HUB.subscribe(req_id, filters)
            ack_filter = SubscriptionHub.acknowledged_filter(filters)
            ack = {
                "jsonrpc": "2.0",
                "method": "notifications/subscriptions/acknowledged",
                "params": {
                    "_meta": {"io.modelcontextprotocol/subscriptionId": req_id},
                    "notifications": ack_filter,
                },
            }

            async def event_stream():
                def sse(msg: dict[str, Any]) -> bytes:
                    return (
                        "event: message\ndata: "
                        + json.dumps(msg, separators=(",", ":"))
                        + "\n\n"
                    ).encode("utf-8")

                try:
                    try:
                        cursor = TASKS.latest_event_id()
                    except Exception:  # noqa: BLE001
                        cursor = 0
                    last_keepalive = time.monotonic()
                    yield sse(ack)
                    while True:
                        try:
                            message = await asyncio.wait_for(
                                sub.queue.get(), timeout=0.15,
                            )
                        except asyncio.TimeoutError:
                            # Poll the durable event log so events published by
                            # another worker/process reach this stream too.
                            try:
                                events = TASKS.events_after(cursor)
                            except Exception:  # noqa: BLE001
                                events = []
                            for ev_id, ev_method, ev_params in events:
                                cursor = max(cursor, ev_id)
                                if HUB.matches(sub.filters, ev_method, ev_params):
                                    yield sse(HUB.format_notification(
                                        sub.sub_id, ev_method, ev_params,
                                    ))
                            if time.monotonic() - last_keepalive >= 15.0:
                                yield b": keep-alive\r\n\r\n"
                                last_keepalive = time.monotonic()
                            continue
                        if message is None:
                            break
                        yield sse(message)
                finally:
                    HUB.unsubscribe(sub)

            return req_id, None, 200, None, event_stream()

        raise RpcError(-32601, f"Method not found: {method}", http_status=404)

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _mcp():
        from backend.mcp_server import mcp

        return mcp

    def _discover_result(self) -> dict[str, Any]:
        from backend import __version__

        return _result_payload({
            "supportedVersions": [PROTOCOL_VERSION],
            "capabilities": server_capabilities(),
            "_meta": {"io.modelcontextprotocol/serverInfo": {
                "name": "Jambubrowser",
                "title": "Jambubrowser Sovereign Engine",
                "version": __version__,
            }},
            "instructions": (
                __import__(
                    "backend.mcp_tool_policy", fromlist=["SERVER_INSTRUCTIONS"],
                ).SERVER_INSTRUCTIONS
            ),
            "ttlMs": 3_600_000,
            "cacheScope": "public",
        })

    def _mrtr_result(
        self,
        payload: dict[str, Any],
        state_data: Optional[dict[str, Any]],
        *,
        method: str,
        params: dict[str, Any],
        auth: Optional[AuthContext],
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "resultType": "input_required",
            "inputRequests": payload.get("inputRequests") or {},
        }
        if state_data is not None:
            result["requestState"] = encode_request_state(
                state_data,
                method=method,
                digest=params_digest(params),
                principal=auth.principal if auth else "anonymous",
            )
        result["_meta"] = {
            "io.modelcontextprotocol/serverInfo": server_info(),
        }
        return result

    async def _handle_tools_call(
        self,
        req_id: Any,
        *,
        params: dict[str, Any],
        meta: dict[str, Any],
        caps: dict[str, Any],
        auth: Optional[AuthContext],
        headers: dict[str, str],
        input_responses: Optional[dict[str, Any]],
        state_payload: Optional[dict[str, Any]],
    ):
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise RpcError(-32602, "Invalid params: tool name is required")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise RpcError(-32602, "Invalid params: 'arguments' must be an object")

        mcp = self._mcp()
        tool = mcp._tool_manager.get_tool(name)
        if tool is None:
            raise RpcError(-32602, f"Unknown tool: {name}", data={"tool": name})

        # Validate x-mcp-header annotated parameters now that the schema is known.
        validate_header_matching(
            headers, method="tools/call", params=params,
            schema=tool.parameters, arguments=arguments,
        )

        client_caps = meta.get("io.modelcontextprotocol/clientCapabilities") or {}
        if (
            name in configured_task_tools()
            and _client_has_tasks_extension(client_caps)
            and not input_responses and not state_payload
        ):
            record = TASKS.create(
                tool=name, arguments=arguments, params=params, meta=meta,
                auth=auth, protocol=self,
            )
            result = _result_payload(record.seed(), result_type="task")
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

        try:
            kind, payload, new_state = await self.execute_tool(
                name, arguments, params=params, meta=meta, auth=auth,
                input_responses=input_responses, state_payload=state_payload,
            )
        except RpcError:
            raise
        if kind == "input_required":
            result = self._mrtr_result(
                payload, new_state, method="tools/call", params=params, auth=auth,
            )
            return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None
        result = _result_payload(payload)
        return req_id, {"jsonrpc": "2.0", "id": req_id, "result": result}, 200, None, None

    async def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        params: dict[str, Any],
        meta: dict[str, Any],
        auth: Optional[AuthContext],
        input_responses: Optional[dict[str, Any]] = None,
        state_payload: Optional[dict[str, Any]] = None,
    ) -> tuple[str, dict[str, Any], Optional[dict[str, Any]]]:
        """Invoke a FastMCP tool and convert its result for 2026-07-28."""
        from mcp.server.fastmcp.exceptions import ToolError

        from backend.mcp_tools._shared import ERROR_META_KEY, McpToolFailure

        def _failure_payload(failure: McpToolFailure) -> dict[str, Any]:
            text = str(failure)
            hint = getattr(failure, "hint", "")
            if hint and hint not in text:
                text = f"{text}\nHint: {hint}"
            return {
                "content": [{"type": "text", "text": text}],
                "isError": True,
                "_meta": {ERROR_META_KEY: failure.metadata()},
            }

        mcp = self._mcp()
        caps = meta.get("io.modelcontextprotocol/clientCapabilities") or {}
        with mrtr_context(
            enabled=True,
            input_responses=input_responses,
            state_payload=state_payload,
            client_capabilities=caps,
        ):
            try:
                raw = await mcp._tool_manager.call_tool(
                    name, arguments, context=mcp.get_context(),
                    convert_result=True,
                )
            except ToolError as exc:
                cause: Optional[BaseException] = exc.__cause__
                while cause is not None:
                    if isinstance(cause, McpInputRequired):
                        return self._mrtr_from_required(cause, caps)
                    if isinstance(cause, McpToolFailure):
                        return "complete", _failure_payload(cause), None
                    cause = getattr(cause, "__cause__", None)
                return (
                    "complete",
                    {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                    None,
                )
            except McpInputRequired as req:
                return self._mrtr_from_required(req, caps)
            except McpToolFailure as failure:
                return "complete", _failure_payload(failure), None
            except Exception as exc:  # noqa: BLE001
                log.warning("MCP tool %s raised", name, exc_info=True)
                return (
                    "complete",
                    {
                        "content": [{"type": "text", "text": f"Tool execution failed: {exc}"}],
                        "isError": True,
                    },
                    None,
                )

        content = raw[0] if isinstance(raw, tuple) and len(raw) == 2 else raw
        structured = raw[1] if isinstance(raw, tuple) and len(raw) == 2 else None
        blocks: list[dict[str, Any]] = []
        if content is not None:
            for block in (content if isinstance(content, (list, tuple)) else [content]):
                if isinstance(block, dict):
                    blocks.append(block)
                else:
                    blocks.append(_serialize_model(block))
        payload: dict[str, Any] = {"content": blocks, "isError": False}
        if structured is not None:
            payload["structuredContent"] = structured
        return "complete", payload, None

    @staticmethod
    def _mrtr_from_required(
        req: McpInputRequired, caps: dict[str, Any],
    ) -> tuple[str, dict[str, Any], Optional[dict[str, Any]]]:
        if not client_supports_elicitation(caps):
            return (
                "complete",
                {
                    "content": [{
                        "type": "text",
                        "text": (
                            "This action requires user approval via MCP "
                            "elicitation, but the client did not declare "
                            "elicitation capability for this request."
                        ),
                    }],
                    "isError": True,
                },
                None,
            )
        return "input_required", {"inputRequests": req.input_requests}, req.state_data

    async def _read_resource(
        self,
        uri: str,
        *,
        params: dict[str, Any],
        meta: dict[str, Any],
        auth: Optional[AuthContext],
        input_responses: Optional[dict[str, Any]],
        state_payload: Optional[dict[str, Any]],
    ) -> tuple[str, dict[str, Any], Optional[dict[str, Any]]]:
        from backend.mcp_mrtr import mrtr_context
        from backend.mcp_resources import resource_cache_meta

        mcp = self._mcp()
        caps = meta.get("io.modelcontextprotocol/clientCapabilities") or {}
        with mrtr_context(
            enabled=True, input_responses=input_responses,
            state_payload=state_payload, client_capabilities=caps,
        ):
            try:
                entries = await mcp.read_resource(uri)
            except Exception as exc:  # noqa: BLE001
                raise RpcError(
                    -32602, "Resource not found", data={"uri": uri},
                ) from exc
            contents = []
            for entry in entries:
                content = entry.content if hasattr(entry, "content") else entry
                mime = getattr(entry, "mime_type", None) or "text/plain"
                if isinstance(content, bytes):
                    item: dict[str, Any] = {
                        "uri": uri,
                        "mimeType": mime,
                        "blob": base64.b64encode(content).decode("ascii"),
                    }
                else:
                    item = {"uri": uri, "mimeType": mime, "text": str(content)}
                entry_meta = getattr(entry, "meta", None)
                if isinstance(entry_meta, dict) and entry_meta:
                    item["_meta"] = entry_meta
                contents.append(item)
        if not contents:
            raise RpcError(-32602, "Resource not found", data={"uri": uri})
        ttl_ms, scope = resource_cache_meta(uri)
        return "complete", {
            "contents": contents,
            "ttlMs": ttl_ms,
            "cacheScope": scope,
        }, None


# Backwards-friendly alias used by tests/imports.
MCP2026ProtocolApp = McpProtocol2026
