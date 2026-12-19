"""
Browser session routes — agent-driven browsing with safety rails.

Every session carries an allowlist, optional approval requirement, PII
scrubbing, and a hash-chained receipt log. Refusals are explicit HTTP 403s
with machine-readable reasons (``blocked_domain``, ``approval_required``,
``unsafe_url``, ``unknown_ref``, ``session_limit``).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, validator

from backend.modules.browser_agent import (
    SessionRefused,
    get_browser_agent_service,
)

log = logging.getLogger("jambu.browser_sessions")

router = APIRouter(prefix="/browser/sessions", tags=["browser-sessions"])
profiles_router = APIRouter(prefix="/browser/profiles", tags=["browser-profiles"])
receipts_router = APIRouter(prefix="/browser/receipts", tags=["browser-receipts"])


def _refusal_to_http(refusal: SessionRefused) -> HTTPException:
    status = (
        404 if refusal.reason == "not_found"
        else 429 if refusal.reason == "session_limit"
        else 503 if refusal.reason == "approval_unavailable"
        else 403
    )
    return HTTPException(
        status_code=status,
        detail={"reason": refusal.reason, "message": refusal.detail or refusal.reason},
    )


class ViewportOptions(BaseModel):
    """Viewport / device emulation, accepted on every entry point.

    Geometry used to be settable only through ``/matrix``, so a persistent
    session could never be taken to a phone width and the default size drifted
    with the session's fingerprint. These fields make it explicit everywhere,
    and ``context_options()`` folds them into Playwright options -- defaults
    included, so the default viewport is a fixed 1440x900 rather than
    whatever the fingerprint rotator picked.
    """

    viewport: Optional[Any] = None          # "1280x800", [w, h] or {width, height}
    device: Optional[str] = None            # preset: mobile, tablet, laptop, ...
    viewport_width: Optional[int] = None
    viewport_height: Optional[int] = None
    device_scale_factor: Optional[Any] = None
    is_mobile: Optional[bool] = None
    has_touch: Optional[bool] = None
    color_scheme: Optional[str] = None      # light | dark | no-preference | null
    reduced_motion: Optional[str] = None    # reduce | no-preference | null
    screen: Optional[Any] = None            # viewport-sized emulation screen

    def resolved_context_options(self, base: Optional[dict] = None,
                                 **overrides) -> dict:
        """Fold the viewport knobs plus *base* into Playwright context options.

        Named to avoid colliding with the ``context_options`` *field* the two
        request models carry (the caller's own dict).
        """
        from backend.modules.browser_context_options import normalize_context_options

        kwargs = dict(
            viewport=self.viewport, device=self.device,
            viewport_width=self.viewport_width, viewport_height=self.viewport_height,
            device_scale_factor=self.device_scale_factor,
            is_mobile=self.is_mobile, has_touch=self.has_touch,
            color_scheme=self.color_scheme, reduced_motion=self.reduced_motion,
            screen=self.screen,
        )
        kwargs.update(overrides)
        return normalize_context_options(base, **kwargs)


class OpenRequest(ViewportOptions):
    allow_domains: list[str]
    require_approval: bool = True
    # None means "use the policy default": off for local targets, on for public
    # hosts. Pass true/false to force it either way.
    scrub_pii: Optional[bool] = None
    privacy_level: Optional[str] = None
    allow_private: bool = False
    # Egress mode: "offline" (loopback only), "local" (loopback + private),
    # or "online" (explicit internet opt-in). None uses JAMBU_EGRESS_MODE.
    network_mode: Optional[str] = None
    # Greenwich (Improvement 5): auto-ingest scrapes into Memory Bridge.
    sync_to_greenwich_memory: bool = False
    storage_state: Optional[dict] = None
    profile: Optional[str] = None
    context_options: Optional[dict] = None
    # Optional capability-scoped team mandate; requested allow_domains must
    # fit inside the mandate's origins and every mutating action consumes it.
    mandate_id: Optional[int] = None
    actor: Optional[str] = None  # member identity for mandate RBAC (asserted mode)
    actor_token: Optional[str] = None  # signed token for mandate RBAC (X-Jambu-Actor-Token)

    @validator("allow_domains")
    def validate_domains(cls, v):
        domains = [d.strip().lower() for d in (v or []) if d and d.strip()]
        if not domains:
            raise ValueError("allow_domains must be non-empty (sessions fail closed)")
        return domains


class NavigateRequest(BaseModel):
    url: str


class GreenwichInputRequest(BaseModel):
    """Coordinate input for the SwiftUI live viewport (Improvement 2)."""
    type: str = "click"
    x: float = 0
    y: float = 0
    delta_x: float = 0
    delta_y: float = 0
    key: str = ""
    text: str = ""


class GreenwichActRequest(BaseModel):
    """Action-by-integer-ref against the AX tree (Improvement 3)."""
    action: str = "click"
    ref: int = 1
    text: str = ""
    approve: bool = False
    approval_token: str = ""
    press_enter: bool = False


class GreenwichSyncRequest(BaseModel):
    title: str = ""
    clean_markdown: str = ""
    url: str = ""
    citations: Optional[list] = None


class ActRequest(BaseModel):
    action: str
    ref: str = ""
    text: str = ""
    value: str = ""       # select option value (falls back to text)
    key: str = ""         # press key (falls back to text, default Enter)
    approve: bool = False
    approval_token: str = ""  # signed one-time operator approval token
    press_enter: bool = False  # type action: press Enter via the same act/token
    selector: str = ""
    files: Optional[list[str]] = None
    dialog: Optional[str] = None
    # Optional gesture parameters for drag/wheel/dblclick/set_range.
    to: Optional[dict] = None
    dx: Optional[float] = None
    dy: Optional[float] = None
    steps: Optional[int] = None
    button: Optional[str] = None
    modifiers: Optional[list[str]] = None
    press: Optional[bool] = None
    tab: str = ""         # switch_tab / close_tab target
    url: str = ""         # new_tab target
    # Per-step wait budget in ms. Previously read and then ignored by every
    # action except wait/api/download, so a "this must not be here" assertion
    # always cost the full default.
    timeout: Optional[int] = None
    # Snapshot generation the ref was issued in. When set and stale the action
    # is refused with stale_ref before approval/mandate/dispatch.
    generation: Optional[int] = None


class NewTabRequest(BaseModel):
    url: str = ""


class TabRequest(BaseModel):
    tab: str


class ProfileRequest(BaseModel):
    name: str


class StorageStateRequest(BaseModel):
    storage_state: dict


class FallbackRequest(BaseModel):
    key: str
    vision: bool = False
    prompt: str = ""


class WebMcpCallRequest(BaseModel):
    name: str
    arguments: dict = {}
    approve: bool = False
    approval_token: str = ""
    timeout: Optional[int] = None


class ActBatchRequest(BaseModel):
    actions: list[dict]
    approve: bool = False
    stop_on_error: bool = True
    generation: Optional[int] = None

    @validator("actions")
    def validate_actions(cls, v):
        if not v:
            raise ValueError("actions must be non-empty")
        if len(v) > 25:
            raise ValueError("at most 25 actions per batch")
        return v


class TakeoverRequest(BaseModel):
    active: bool = True


class RunFlowRequest(BaseModel):
    steps: list[dict]
    approve: bool = False
    stop_on_failure: bool = False
    observe: bool = True
    network: Optional[dict] = None
    resolve_sources: bool = False
    freeze_animations: bool = True
    settle_ms: int = 0
    forbid_evaluate: bool = False
    # Determinism knobs (Chromium): frozen/advanced clock, CDP network
    # shaping, JS coverage summary.
    clock: Optional[dict] = None
    throttle: Optional[dict] = None
    coverage: bool = False
    # Wait for pending requests to go quiet before the first step reads state.
    network_idle: bool = False
    wait_network_idle_ms: int = 15000


class RecordRequest(BaseModel):
    active: bool = True


class TestFlowRequest(ViewportOptions):
    url: str
    steps: list[dict] = []
    allow_domains: list[str] = []
    local: bool = False
    network_mode: Optional[str] = None
    approve: bool = False
    stop_on_failure: bool = False
    privacy_level: Optional[str] = None
    # None means "use the policy default": off for local targets, on for public
    # hosts. Pass true/false to force it either way.
    scrub_pii: Optional[bool] = None
    network: Optional[dict] = None
    resolve_sources: bool = False
    freeze_animations: bool = True
    # Playwright storage_state shape: {"cookies": [...], "origins": [{"origin":
    # str, "localStorage": [{"name": str, "value": str}]}]}. Use it to skip an
    # onboarding modal or reuse an authenticated session.
    storage_state: Optional[dict] = None
    profile: Optional[str] = None
    context_options: Optional[dict] = None
    trace: bool = False
    har: bool = False
    video: bool = False
    artifacts_dir: Optional[str] = None
    settle_ms: int = 0
    detect_dev_server: bool = False
    forbid_evaluate: bool = False
    clock: Optional[dict] = None
    throttle: Optional[dict] = None
    coverage: bool = False
    network_idle: bool = False
    wait_network_idle_ms: int = 15000

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "url": "http://127.0.0.1:5180/results",
                    "local": True,
                    "approve": True,
                    "device": "mobile",
                    "storage_state": {
                        "cookies": [],
                        "origins": [
                            {
                                "origin": "http://127.0.0.1:5180",
                                "localStorage": [
                                    {"name": "fealab_onboarded", "value": "1"}
                                ],
                            }
                        ],
                    },
                    "steps": [
                        {"action": "wait", "network_idle": True, "timeout": 20000},
                        {"action": "assert_canvas", "min_width": 320, "min_height": 240},
                    ],
                }
            ]
        }
    }


class PlanRequest(BaseModel):
    url: str
    goal: str = ""
    kind: Optional[str] = None
    use_llm: bool = False
    provider: str = ""


class SemanticDiffRequest(BaseModel):
    before_elements: list[dict] = []
    after_elements: list[dict] = []
    before_screenshot: Optional[str] = None
    after_screenshot: Optional[str] = None
    use_vision: bool = False
    explain: bool = False


class MatrixRequest(BaseModel):
    url: str
    steps: list[dict] = []
    matrix: Optional[list[dict]] = None
    local: bool = False
    network_mode: Optional[str] = None
    approve: bool = False
    stop_on_failure: bool = False
    network: Optional[dict] = None
    resolve_sources: bool = False
    trace: bool = False
    har: bool = False
    video: bool = False


class ExportRequest(BaseModel):
    steps: list[dict]
    name: str = "jambubrowser flow"
    url: str = ""
    base_url: str = ""
    format: str = "playwright"


class ImportRequest(BaseModel):
    code: str


@router.post("")
async def open_session(req: OpenRequest, request: Request):
    """Open an isolated browser session for an agent.

    ``scrub_pii`` left unset is resolved by policy (off for local targets), and
    viewport/device options may be set here so a persistent session renders at
    a known size instead of whatever the fingerprint picked.
    """
    actor = None
    actor_exp = None
    if req.mandate_id is not None:
        from backend.core.mandate_actor_auth import ActorAuthError, resolve_actor_claims

        try:
            claims = resolve_actor_claims(
                actor=req.actor or request.headers.get("x-jambu-actor") or "",
                actor_token=(req.actor_token
                             or request.headers.get("x-jambu-actor-token") or ""),
            )
            actor, actor_exp = claims["actor"], claims.get("exp")
        except ActorAuthError as exc:
            raise HTTPException(
                status_code=401, detail={"reason": exc.reason, "message": exc.message},
            )
    try:
        context_options = req.resolved_context_options(req.context_options)
        session = await get_browser_agent_service().open(
            allow_domains=req.allow_domains,
            require_approval=req.require_approval,
            scrub_pii=req.scrub_pii,
            privacy_level=req.privacy_level,
            allow_private=req.allow_private,
            network_mode=req.network_mode,
            storage_state=req.storage_state,
            profile=req.profile,
            context_options=context_options,
            sync_to_greenwich_memory=req.sync_to_greenwich_memory,
            mandate_id=req.mandate_id,
            mandate_actor=actor,
            mandate_actor_exp=actor_exp,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"reason": "invalid_viewport",
                                                     "message": str(exc)})
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    return session.info()


@router.get("")
async def list_sessions():
    sessions = get_browser_agent_service().list()
    return {"sessions": sessions, "count": len(sessions)}


@router.get("/savings")
async def token_savings():
    """Tokens/calls the flow + batch verbs saved versus a primitive MCP loop.

    Counted across every flow run by this engine process: ``primitive_tokens``
    is what the same scripts would have cost as one tool call per action plus a
    fresh snapshot after each mutation.
    """
    from backend.modules.browser_agent import token_savings as _savings

    return _savings()


@router.get("/{session_id}")
async def session_info(session_id: str):
    try:
        return get_browser_agent_service().get(session_id).info()
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/{session_id}/navigate")
async def navigate(session_id: str, req: NavigateRequest):
    session = _get(session_id)
    try:
        return await session.navigate(req.url)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.get("/{session_id}/snapshot")
async def snapshot(session_id: str, compact: bool = False, delta: bool = False,
                   query: str = "", roles: Optional[str] = None,
                   fields: Optional[str] = None, match: str = "all",
                   text: Optional[str] = None, max_tokens: int = 0,
                   gaps: bool = False):
    """Full page state, or a token-budgeted projection of it.

    ``compact=true`` runs the state through the observation projector:
    ``columns``/``rows`` instead of per-element dicts, optionally filtered by
    ``query`` (matched against name/value/href/role/type), ``roles``, and
    ``fields``. ``match=any`` treats the query words as a candidate set
    instead of requiring all of them. ``delta=true`` reports only what moved
    since the previous observation — the cheapest way to ask "did that click do
    anything?" after a mutating step. The default response is unchanged.

    ``gaps=true`` attaches the deterministic security-gap report for the
    current page; active same-origin probes run only in offline/local mode.
    """
    session = _get(session_id)
    observe: dict = {}
    if query:
        observe["query"] = query
    if roles:
        observe["roles"] = [r.strip() for r in roles.split(",") if r.strip()]
    if fields:
        observe["fields"] = [f.strip() for f in fields.split(",") if f.strip()]
    if match and match != "all":
        observe["match"] = match
    if text:
        observe["text"] = text
    if max_tokens:
        observe["max_tokens"] = max_tokens
    try:
        result = await session.snapshot(compact=compact, delta=delta, observe=observe)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    if gaps:
        from backend.modules.security_gaps import scan
        result["security"] = await scan(session)
    return result


@router.get("/{session_id}/webmcp")
async def session_webmcp_tools(session_id: str):
    """List page-declared WebMCP tools on the active page/frames."""
    session = _get(session_id)
    try:
        return await session.webmcp_tools()
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/{session_id}/webmcp/call")
async def session_webmcp_call(session_id: str, req: WebMcpCallRequest):
    """Execute one page-declared WebMCP tool (approval rails apply)."""
    session = _get(session_id)
    try:
        return await session.webmcp_call(
            req.name, req.arguments, approve=req.approve, timeout=req.timeout,
            approval_token=req.approval_token,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.get("/{session_id}/gaps")
async def session_gaps(session_id: str, probe: Optional[bool] = None):
    """Deterministic security-gap report for the session's current page.

    Passive checks always run. Same-origin GET probes run when ``probe=true``
    or, with ``probe`` omitted, when the session is in offline/local mode.
    """
    session = _get(session_id)
    from backend.modules.security_gaps import scan
    return await scan(session, probe=probe)


@router.post("/{session_id}/act")
async def act(session_id: str, req: ActRequest):
    session = _get(session_id)
    gesture = {
        k: v for k, v in {
            "to": req.to, "dx": req.dx, "dy": req.dy, "steps": req.steps,
            "button": req.button, "modifiers": req.modifiers, "press": req.press,
        }.items() if v is not None
    }
    if req.press_enter:
        gesture["press_enter"] = True
    try:
        return await session.act(
            req.action, req.ref, text=req.text, approve=req.approve,
            approval_token=req.approval_token,
            selector=req.selector, files=req.files, dialog=req.dialog,
            timeout=req.timeout, value=req.value, key=req.key,
            tab=req.tab, url=req.url, generation=req.generation, **gesture,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


class ApprovalIssueRequest(ActRequest):
    """Operator request for a signed, one-time action approval token.

    ``kind="act"`` (default) binds the supplied action fields + the session's
    current page URL, matching a later ``/act`` call. ``kind="step"`` binds a
    declarative flow-step object supplied in ``step`` instead.
    """
    action: str = ""
    kind: str = "act"
    step: Optional[dict] = None
    name: str = ""
    arguments: Optional[dict] = None
    ttl_seconds: Optional[int] = None


def _require_admin_key(request: Request) -> None:
    """Fail-closed operator auth for approval-token issuance."""
    import hmac
    import os

    admin_key = (os.environ.get("JAMBU_ADMIN_API_KEY") or "").strip()
    presented = request.headers.get("x-admin-api-key", "")
    if not admin_key:
        raise HTTPException(
            status_code=403,
            detail=(
                "browser approvals are disabled: set JAMBU_ADMIN_API_KEY and "
                "send it in the X-Admin-Api-Key header"
            ),
        )
    if not presented or not hmac.compare_digest(presented, admin_key):
        raise HTTPException(status_code=403, detail="invalid admin key")


@router.post("/{session_id}/approvals")
async def issue_session_approval(session_id: str, req: ApprovalIssueRequest,
                                 request: Request):
    """Issue a signed one-time approval token (admin-protected, fail closed)."""
    from backend.core.approval import (
        ApprovalError,
        act_operation,
        approval_secret,
        issue_approval_token,
        step_operation,
    )

    _require_admin_key(request)
    session = _get(session_id)
    kind = (req.kind or "act").strip().lower()
    if kind == "act":
        gesture = {
            k: v for k, v in {
                "to": req.to, "dx": req.dx, "dy": req.dy,
                "steps": req.steps, "button": req.button,
                "modifiers": req.modifiers, "press": req.press,
            }.items() if v is not None
        }
        if req.press_enter:
            gesture["press_enter"] = True
        operation = act_operation(
            page_url=session.last_url, action=req.action, ref=req.ref,
            selector=req.selector, text=req.text, value=req.value,
            key=req.key, files=req.files, dialog=req.dialog,
            tab=req.tab, url=req.url, extra=gesture,
        )
    elif kind == "step":
        if not isinstance(req.step, dict) or not req.step:
            raise HTTPException(status_code=422, detail="kind=step requires a non-empty step object")
        operation = step_operation(req.step)
    elif kind == "webmcp":
        from backend.core.approval import webmcp_operation

        if not (req.name or "").strip():
            raise HTTPException(status_code=422, detail="kind=webmcp requires a tool name")
        operation = webmcp_operation(
            page_url=session.last_url, name=req.name.strip(),
            arguments=req.arguments or {},
        )
    else:
        raise HTTPException(status_code=422, detail="kind must be 'act', 'step' or 'webmcp'")
    try:
        issued = issue_approval_token(
            approval_secret(), session_id=session.id, operation=operation,
            ttl_seconds=req.ttl_seconds,
        )
    except ApprovalError as exc:
        status = 503 if exc.code == "approval_unavailable" else 400
        raise HTTPException(status_code=status, detail=exc.message)
    issued["kind"] = kind
    issued["page"] = session.last_url
    return issued


@router.get("/{session_id}/approvals/pending")
async def get_pending_approval(session_id: str):
    """Return the last blocked action awaiting operator approval (no secrets)."""
    session = _get(session_id)
    return {
        "session_id": session.id,
        "pending": session.pending_approval is not None,
        "approval": session.pending_approval,
    }


@router.post("/{session_id}/approvals/pending")
async def issue_pending_approval(session_id: str, request: Request):
    """Issue a signed one-time token for the session's exact pending action."""
    from backend.core.approval import (
        ApprovalError,
        approval_secret,
        issue_approval_token,
    )

    _require_admin_key(request)
    session = _get(session_id)
    operation = getattr(session, "_pending_operation", None)
    if operation is None or not session.pending_approval:
        raise HTTPException(
            status_code=409,
            detail={"reason": "no_pending_approval",
                    "message": "no blocked browser action is awaiting approval"},
        )
    try:
        issued = issue_approval_token(
            approval_secret(), session_id=session.id, operation=operation,
        )
    except ApprovalError as exc:
        status = 503 if exc.code == "approval_unavailable" else 400
        raise HTTPException(status_code=status, detail=exc.message)
    issued["kind"] = str(operation.get("kind") or "act")
    issued["approval"] = session.pending_approval
    return issued


@router.post("/{session_id}/act_batch")
async def act_batch(session_id: str, req: ActBatchRequest):
    """Run several primitives in one call — the low-token way to drive a form.

    Each act still produces its own receipt and refusal; only the round trips
    and re-observations are shared. If the page navigated mid-batch the answer
    carries ``reobserve: true``: snapshot once before continuing.
    """
    session = _get(session_id)
    try:
        return await session.act_many(
            req.actions, approve=req.approve, stop_on_error=req.stop_on_error,
            generation=req.generation,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.get("/{session_id}/telemetry")
async def telemetry(session_id: str, drain: bool = False):
    """Console/network/dialog telemetry collected since the session opened.

    Cheaper than a snapshot when the only question is "did anything break?".
    ``drain=true`` clears the buffers so the next call reports a fresh delta.
    """
    session = _get(session_id)
    try:
        return session.telemetry_report(drain=drain)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/plan")
async def plan_flow(req: PlanRequest):
    """Propose a declarative step flow from a natural-language goal.

    Deterministic template matching by default; ``use_llm=true`` asks the
    configured provider to refine it. Nothing is executed.
    """
    from backend.modules.browser_plan import plan

    return plan(
        req.goal, req.url, kind=req.kind,
        use_llm=req.use_llm, provider=req.provider,
    )


@router.post("/export")
async def export_flow(req: ExportRequest):
    """Export a flow as Playwright Test source or a normalised JSON document."""
    from backend.modules.browser_codegen import flow_to_dict, flow_to_playwright

    if req.format == "json":
        return flow_to_dict(req.steps)
    return {
        "format": "playwright",
        "code": flow_to_playwright(
            req.steps, name=req.name, url=req.url, base_url=req.base_url,
        ),
    }


@router.post("/import")
async def import_flow(req: ImportRequest):
    """Convert a Playwright Test source into a flow (unparsed lines reported)."""
    from backend.modules.browser_codegen import playwright_to_flow

    doc = playwright_to_flow(req.code)
    path = doc.get("storage_state_path")
    if path:
        state = _load_storage_state(path)
        if state is not None:
            doc["storage_state"] = state
        else:
            doc["storage_state_note"] = (
                f"referenced storageState file {path!r} could not be loaded; "
                "pass its contents as storage_state"
            )
    return doc


def _load_storage_state(path: str) -> Optional[dict]:
    """Load a Playwright storageState file, confined to the working directory."""
    import json as _json
    import os

    from backend.core.security import is_safe_path

    try:
        base = os.path.realpath(os.getcwd())
        candidate = os.path.realpath(os.path.join(base, path))
        if not is_safe_path(candidate, base):
            return None
        if os.path.getsize(candidate) > 256 * 1024:
            return None
        with open(candidate, "r", encoding="utf-8") as fh:
            data = _json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


@router.post("/semantic-diff")
async def semantic_diff(req: SemanticDiffRequest):
    """Human-readable UI diff over element catalogs and/or screenshots."""
    from backend.modules.semantic_diff import (
        explain_diff,
        semantic_diff_elements,
        semantic_diff_images,
    )

    result: dict = {}
    if req.before_elements or req.after_elements:
        result.update(semantic_diff_elements(req.before_elements, req.after_elements))
    if req.before_screenshot and req.after_screenshot:
        result["image"] = await semantic_diff_images(
            req.before_screenshot, req.after_screenshot, use_vision=req.use_vision,
        )
    if req.explain:
        result["explanation"] = explain_diff(result)
    return result


@router.post("/matrix")
async def matrix_flow(req: MatrixRequest):
    """Run the same flow across viewports/locales concurrently."""
    try:
        return await get_browser_agent_service().run_matrix(
            url=req.url, steps=req.steps or None, matrix=req.matrix,
            local=req.local, approve=req.approve, network=req.network,
            stop_on_failure=req.stop_on_failure,
            resolve_sources=req.resolve_sources,
            trace=req.trace, har=req.har, video=req.video,
            network_mode=req.network_mode,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/run")
async def test_flow(req: TestFlowRequest):
    """One-shot local test: open → run a declarative flow → close.

    The single-call path an agent uses to test a product: one request covers
    navigation, intent-based interactions, assertions and telemetry.
    """
    try:
        context_options = req.resolved_context_options(req.context_options)
        return await get_browser_agent_service().run_test(
            url=req.url,
            steps=req.steps or None,
            allow_domains=req.allow_domains,
            local=req.local,
            network_mode=req.network_mode,
            approve=req.approve,
            stop_on_failure=req.stop_on_failure,
            privacy_level=req.privacy_level,
            scrub_pii=req.scrub_pii,
            network=req.network,
            resolve_sources=req.resolve_sources,
            freeze_animations=req.freeze_animations,
            storage_state=req.storage_state,
            profile=req.profile,
            context_options=context_options,
            trace=req.trace,
            har=req.har,
            video=req.video,
            artifacts_dir=req.artifacts_dir,
            settle_ms=req.settle_ms,
            detect_dev_server=req.detect_dev_server,
            clock=req.clock,
            throttle=req.throttle,
            coverage=req.coverage,
            forbid_evaluate=req.forbid_evaluate,
            network_idle=req.network_idle,
            wait_network_idle_ms=req.wait_network_idle_ms,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"reason": "invalid_viewport",
                                                     "message": str(exc)})
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/{session_id}/run")
async def run_flow(session_id: str, req: RunFlowRequest):
    """Run a declarative flow against an existing session."""
    session = _get(session_id)
    try:
        return await session.run_flow(
            req.steps, approve=req.approve,
            stop_on_failure=req.stop_on_failure, observe=req.observe,
            network=req.network, resolve_sources=req.resolve_sources,
            freeze_animations=req.freeze_animations, settle_ms=req.settle_ms,
            forbid_evaluate=req.forbid_evaluate,
            clock=req.clock, throttle=req.throttle, coverage=req.coverage,
            network_idle=req.network_idle,
            wait_network_idle_ms=req.wait_network_idle_ms,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.get("/{session_id}/receipts")
async def receipts(session_id: str):
    return _get(session_id).receipts()


@router.post("/{session_id}/record")
async def record_session(session_id: str, req: RecordRequest):
    """Start/stop recording session actions into a reusable flow."""
    session = _get(session_id)
    if req.active:
        return session.start_recording()
    return session.stop_recording()


@router.get("/{session_id}/flow")
async def recorded_flow(session_id: str):
    """Return the flow captured while recording this session."""
    session = _get(session_id)
    return {
        "session_id": session_id,
        "recording": session.recording,
        "steps": session.recorded_steps,
        "count": len(session.recorded_steps),
    }


@router.get("/{session_id}/screenshot")
async def session_screenshot(session_id: str, full_page: bool = False):
    """Current frame as base64 PNG — the live-view source for human takeover."""
    session = _get(session_id)
    data = await session.capture_screenshot(full_page)
    if data is None:
        raise HTTPException(status_code=501, detail="screenshots unavailable for this session")
    return {
        "session_id": session_id,
        "screenshot_base64": data,
        "human_takeover": session.human_takeover,
    }


@router.post("/{session_id}/takeover")
async def set_takeover(session_id: str, req: TakeoverRequest):
    """Pause/resume agent control for a human (CAPTCHA, 2FA, visual checks).

    Backend state hook — the desktop UI drives the live view.
    """
    session = _get(session_id)
    session.human_takeover = req.active
    return {"session_id": session_id, "human_takeover": session.human_takeover}


@router.post("/{session_id}/receipts/archive")
async def archive_session_receipts(session_id: str):
    """Snapshot the session's full receipt chain into the receipts archive."""
    from backend.core.receipts_archive import archive_receipts
    from backend.core.receipts_webhook import maybe_push_archive

    session = _get(session_id)
    archive_meta = archive_receipts(
        session.id, session.receipts(),
        evidence_bundle_id=getattr(session, "last_evidence_bundle_id", None),
    )
    pushed = await maybe_push_archive(archive_meta)
    if pushed is not None:
        archive_meta["webhook"] = pushed
    return archive_meta


@router.get("/{session_id}/receipts/export")
async def export_session_receipts(session_id: str, format: str = "ndjson"):
    """Export the live receipt chain as NDJSON, CEF or JSON for SIEM ingestion."""
    from backend.core.receipts_archive import (
        export_extension,
        export_media_type,
        format_siem_export,
    )

    session = _get(session_id)
    try:
        body = format_siem_export(session.receipts(), session.id, format)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    fmt = (format or "ndjson").strip().lower()
    return Response(
        content=body,
        media_type=export_media_type(fmt),
        headers={
            "Content-Disposition": (
                f'attachment; filename="browser-receipts-{session.id}.{export_extension(fmt)}"'
            ),
            "Cache-Control": "no-store",
        },
    )


class SessionEvidenceAnchorRequest(BaseModel):
    bundle_id: Optional[int] = None


@router.post("/{session_id}/evidence")
async def session_evidence(session_id: str):
    """Sign the session's receipt log into a verifiable evidence bundle."""
    from backend.decentralized.evidence import (
        build_bundle,
        save_bundle,
        verify_bundle,
    )

    session = _get(session_id)
    receipt_log = session.receipts()
    if not receipt_log.get("chain_valid"):
        raise HTTPException(
            status_code=500,
            detail={"reason": "receipt_chain_invalid",
                    "message": "session receipt chain failed verification"},
        )
    bundle = build_bundle(
        "browser_session",
        {
            "session_id": session.id,
            "allow_domains": session.allow_domains,
            "steps": receipt_log["count"],
            "merkle_root": receipt_log["merkle_root"],
            "chain_head": receipt_log.get("chain_head"),
            "chain_genesis": receipt_log.get("chain_genesis"),
            "verified_from_genesis": receipt_log.get("verified_from_genesis"),
        },
        receipt_log,
    )
    saved = save_bundle(bundle)
    session.last_evidence_bundle_id = saved["id"]
    saved["verification"] = verify_bundle(saved)
    from backend.core.receipts_archive import archive_receipts
    from backend.core.receipts_webhook import maybe_push_archive

    saved["archive"] = archive_receipts(
        session.id, receipt_log, evidence_bundle_id=saved["id"],
    )
    pushed = await maybe_push_archive(saved["archive"])
    if pushed is not None:
        saved["archive"]["webhook"] = pushed
    return saved


@router.get("/{session_id}/evidence")
async def latest_session_evidence(session_id: str):
    """Return the latest signed evidence bundle for this session, if any."""
    from backend.decentralized.evidence import get_bundle, verify_bundle

    session = _get(session_id)
    bundle_id = getattr(session, "last_evidence_bundle_id", None)
    if bundle_id is None:
        raise HTTPException(
            status_code=404,
            detail={"reason": "no_evidence",
                    "message": "no evidence bundle signed for this session yet"},
        )
    bundle = get_bundle(bundle_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="bundle not found")
    bundle["verification"] = verify_bundle(bundle)
    return bundle


@router.post("/{session_id}/evidence/anchor")
async def anchor_session_evidence(
    session_id: str, req: Optional[SessionEvidenceAnchorRequest] = None,
):
    """Anchor the session's latest (or explicit) evidence payload hash.

    Uses MeshPay's configured transport: Solana memo when a cluster/keypair
    is configured, otherwise a labelled offline mock record.
    """
    from backend.decentralized.evidence import (
        EvidenceAnchorError,
        anchor_saved_bundle,
        get_bundle,
        verify_bundle,
    )

    session = _get(session_id)
    bundle_id = req.bundle_id if req is not None else None
    if bundle_id is None:
        bundle_id = getattr(session, "last_evidence_bundle_id", None)
    if bundle_id is None:
        raise HTTPException(
            status_code=404,
            detail={"reason": "no_evidence",
                    "message": "sign an evidence bundle before anchoring"},
        )
    bundle = get_bundle(bundle_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="bundle not found")
    subject = bundle.get("subject") if isinstance(bundle.get("subject"), dict) else {}
    owner = subject.get("session_id")
    if owner != session.id:
        raise HTTPException(
            status_code=403,
            detail={"reason": "evidence_session_mismatch",
                    "message": "bundle belongs to a different browser session"},
        )
    try:
        anchor = await anchor_saved_bundle(bundle_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="bundle not found")
    except FileExistsError:
        raise HTTPException(status_code=409, detail="bundle already anchored")
    except EvidenceAnchorError as exc:
        raise HTTPException(status_code=502, detail=f"anchor failed: {exc}")
    updated = get_bundle(bundle_id)
    if updated is not None:
        updated["verification"] = verify_bundle(updated)
    return {
        **anchor,
        "anchored": True,
        "bundle": updated,
    }



# Greenwich bridge (Improvements 2/3/5/6)
@router.get("/{session_id}/ax-tree")
async def ax_tree(session_id: str):
    session = _get(session_id)
    try:
        state = await session.snapshot()
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    focused = await session.focused_ref()
    tree = session.ax_tree_text(state, focused_ref=focused)
    elements = state.get("elements") or []
    return {"session_id": session_id, "url": state.get("url", ""),
            "title": state.get("title", ""), "ax_tree": tree,
            "computed": state.get("ax"),
            "count": len(elements), "focused_ref": focused}


@router.get("/{session_id}/accessibility")
async def accessibility_tree(session_id: str):
    """Computed accessibility tree (ARIA roles/names/states/structure)."""
    session = _get(session_id)
    try:
        state = await session.snapshot()
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    ax = state.get("ax") or {}
    return {"session_id": session_id, "url": state.get("url", ""),
            "title": state.get("title", ""), "accessibility": ax,
            "ax": ax, "ax_tree": ax.get("text") or state.get("ax_tree") or "",
            "nodes": ax.get("nodes", 0), "interactive": ax.get("interactive", 0),
            "roles": ax.get("roles", []), "source": ax.get("source", "unknown")}

@router.post("/{session_id}/act-by-ref")
async def act_by_ref(session_id: str, req: GreenwichActRequest):
    session = _get(session_id)
    try:
        return await session.act_by_ax_ref(
            req.action, req.ref, text=req.text, approve=req.approve,
            press_enter=req.press_enter, approval_token=req.approval_token,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)

@router.post("/{session_id}/input")
async def session_input(session_id: str, req: GreenwichInputRequest):
    session = _get(session_id)
    return await session.send_input(req.type, x=req.x, y=req.y, delta_x=req.delta_x, delta_y=req.delta_y, key=req.key, text=req.text)

@router.get("/{session_id}/frame")
async def session_frame(session_id: str, quality: int = 80):
    session = _get(session_id)
    data = await session.capture_frame(quality=quality)
    if data is None:
        raise HTTPException(status_code=501, detail="screencast unavailable for this session")
    return {"session_id": session_id, "frame_base64": data, "format": "jpeg"}


@router.websocket("/{session_id}/stream")
async def session_stream(websocket: WebSocket, session_id: str):
    await websocket.accept()
    try:
        svc = get_browser_agent_service()
        try:
            session = svc.get(session_id)
        except SessionRefused:
            await websocket.send_json({"type": "error", "message": f"no such session: {session_id}"})
            await websocket.close(code=4404)
            return
        import asyncio as _aio
        async def _recv():
            try:
                while True:
                    msg = await websocket.receive_json()
                    if isinstance(msg, dict) and msg.get("type") in ("click", "move", "scroll", "keydown", "keypress", "type", "press"):
                        kind = msg.get("type")
                        if kind == "keypress":
                            kind = "keydown"
                        await session.send_input(kind, x=float(msg.get("x", 0) or 0), y=float(msg.get("y", 0) or 0), delta_x=float(msg.get("delta_x", 0) or 0), delta_y=float(msg.get("delta_y", 0) or 0), key=str(msg.get("key", "") or ""), text=str(msg.get("text", "") or ""))
            except Exception:
                log.debug("ignored failure", exc_info=True)
        recv_task = _aio.create_task(_recv())
        # Spec §2: prefer a pushed Page.startScreencast stream; keep-alive poll
        # covers idle pages (Chromium only pushes on visual damage) and the
        # non-CDP / fake-page path.
        frames = _aio.Queue(maxsize=4)

        def _push(payload):
            if frames.full():
                try:
                    frames.get_nowait()
                except Exception:
                    log.debug("ignored failure", exc_info=True)
            try:
                frames.put_nowait(payload)
            except Exception:
                log.debug("ignored failure", exc_info=True)

        pushed = await session.start_screencast(_push, quality=70)
        try:
            while True:
                payload = None
                if pushed:
                    try:
                        payload = await _aio.wait_for(frames.get(), timeout=2.0)
                    except _aio.TimeoutError:
                        payload = None
                if not payload:
                    payload = await session.capture_frame(quality=70)
                if payload:
                    await websocket.send_json({"type": "frame", "session_id": session_id, "frame_base64": payload, "format": "jpeg", "mode": "screencast" if pushed else "poll"})
                if not pushed:
                    await _aio.sleep(0.5)
        except WebSocketDisconnect:
            pass
        except Exception:
            try:
                await websocket.close()
            except Exception:
                log.debug("ignored failure", exc_info=True)
        finally:
            if pushed:
                try:
                    await session.stop_screencast()
                except Exception:
                    log.debug("ignored failure", exc_info=True)
            recv_task.cancel()
    except Exception:
        try:
            await websocket.close()
        except Exception:
            log.debug("ignored failure", exc_info=True)

@router.get("/{session_id}/events")
async def session_events(session_id: str):
    import asyncio as _aio
    import json as _json
    _get(session_id)
    from backend.engine_runtime import manager as _manager
    async def _gen():
        q = _manager.session_subscribe(session_id)
        try:
            yield f"event: ready\ndata: {_json.dumps({'session_id': session_id})}\n\n"
            while True:
                try:
                    payload = await _aio.wait_for(q.get(), timeout=25.0)
                    yield f"event: {payload.get('event', 'message')}\ndata: {_json.dumps(payload)}\n\n"
                except _aio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            _manager.session_unsubscribe(session_id, q)
    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

@router.post("/{session_id}/sync-greenwich")
async def session_sync_greenwich(session_id: str, req: GreenwichSyncRequest):
    session = _get(session_id)
    return await session.sync_to_greenwich(title=req.title, clean_markdown=req.clean_markdown, url=req.url, citations=req.citations)

@router.delete("/{session_id}")
async def close_session(session_id: str):
    try:
        return await get_browser_agent_service().close(session_id)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


def _get(session_id: str):
    try:
        return get_browser_agent_service().get(session_id)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


# ---------------------------------------------------------------------------
# Tabs / popups
# ---------------------------------------------------------------------------

@router.get("/{session_id}/tabs")
async def list_tabs(session_id: str):
    session = _get(session_id)
    try:
        tabs = await session.tabs()
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    active = next((t["id"] for t in tabs if t.get("active")), "")
    return {"tabs": tabs, "count": len(tabs), "active": active}


@router.post("/{session_id}/tabs/new")
async def new_tab(session_id: str, req: NewTabRequest):
    session = _get(session_id)
    try:
        return await session.new_tab(req.url)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/{session_id}/tabs/switch")
async def switch_tab(session_id: str, req: TabRequest):
    session = _get(session_id)
    try:
        return await session.switch_tab(req.tab)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/{session_id}/tabs/close")
async def close_tab(session_id: str, req: TabRequest):
    session = _get(session_id)
    try:
        return await session.close_tab(req.tab)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


# ---------------------------------------------------------------------------
# storage_state export/import
# ---------------------------------------------------------------------------

@router.get("/{session_id}/storage_state")
async def export_storage_state(session_id: str):
    """Export the session's allowlisted cookies/localStorage (sensitive)."""
    from backend.modules.browser_profiles import summarize_storage_state

    session = _get(session_id)
    try:
        state = await session.export_storage_state()
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    return {"storage_state": state, "summary": summarize_storage_state(state)}


@router.post("/{session_id}/storage_state")
async def import_storage_state(session_id: str, req: StorageStateRequest):
    session = _get(session_id)
    try:
        info = await session.import_storage_state(req.storage_state)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    return {"success": True, **info}


# ---------------------------------------------------------------------------
# Named encrypted profiles
# ---------------------------------------------------------------------------

@router.post("/{session_id}/profile/save")
async def save_profile(session_id: str, req: ProfileRequest):
    session = _get(session_id)
    try:
        return await session.save_profile(req.name)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@router.post("/{session_id}/profile/load")
async def load_profile(session_id: str, req: ProfileRequest):
    session = _get(session_id)
    try:
        return await session.load_profile(req.name)
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


# ---------------------------------------------------------------------------
# Canvas / PDF / blind-spot fallback capture (screenshot + optional vision)
# ---------------------------------------------------------------------------

@router.post("/{session_id}/fallback")
async def session_fallback(session_id: str, req: FallbackRequest):
    session = _get(session_id)
    try:
        return await session.fallback_capture(
            req.key, vision=req.vision, prompt=req.prompt,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)


@profiles_router.get("")
async def list_profiles():
    """List named encrypted profiles (names + metadata only, no secrets)."""
    from backend.modules.browser_profiles import get_profile_store

    profiles = get_profile_store().list()
    return {"profiles": profiles, "count": len(profiles)}


@profiles_router.delete("/{name}")
async def delete_profile(name: str):
    from backend.modules.browser_profiles import ProfileError, get_profile_store

    try:
        removed = get_profile_store().delete(name)
    except ProfileError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not removed:
        raise HTTPException(status_code=404, detail=f"no profile named {name!r}")
    return {"success": True, "deleted": name}


@receipts_router.get("/archives")
async def list_archived_receipts(limit: int = 50, session_id: str = ""):
    """List persisted receipt-chain archives (metadata, newest first)."""
    from backend.core.receipts_archive import list_receipt_archives

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be 1..200")
    rows = list_receipt_archives(limit=limit, session_id=session_id.strip())
    return {"archives": rows, "count": len(rows)}


@receipts_router.post("/archives/prune")
async def prune_archived_receipts():
    """Apply retention/rotation policy and return removed-row counts."""
    from backend.core.receipts_archive import prune_receipt_archives

    return prune_receipt_archives()


@receipts_router.get("/archives/{archive_id}")
async def get_archived_receipts(archive_id: int):
    """Fetch one archived snapshot including its full receipt steps."""
    from backend.core.receipts_archive import get_receipt_archive

    row = get_receipt_archive(archive_id)
    if row is None:
        raise HTTPException(status_code=404, detail="receipt archive not found")
    return row


@receipts_router.post("/archives/{archive_id}/push")
async def push_archived_receipts(archive_id: int, force: bool = False):
    """Push an archived snapshot to the signed SIEM webhook (or retry it)."""
    from backend.core.receipts_webhook import (
        WebhookConfigError,
        push_archive_webhook,
    )

    try:
        result = await push_archive_webhook(archive_id, force=force)
    except LookupError:
        raise HTTPException(status_code=404, detail="receipt archive not found")
    except WebhookConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if result.get("skipped"):
        raise HTTPException(
            status_code=409,
            detail={"reason": "webhook_not_configured", "message": result.get("reason")},
        )
    if not result.get("delivered"):
        raise HTTPException(
            status_code=502,
            detail={"reason": "webhook_failed", "error": result.get("error"),
                    "http_status": result.get("http_status"), "archive_id": archive_id},
        )
    return result


@receipts_router.get("/archives/{archive_id}/export")
async def export_archived_receipts(archive_id: int, format: str = "ndjson"):
    """Export an archived snapshot as NDJSON, CEF or JSON."""
    from backend.core.receipts_archive import (
        export_extension,
        export_media_type,
        format_siem_export,
        get_receipt_archive,
    )

    row = get_receipt_archive(archive_id)
    if row is None:
        raise HTTPException(status_code=404, detail="receipt archive not found")
    try:
        body = format_siem_export(
            row.get("receipts") or {}, str(row.get("session_id") or ""), format,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    fmt = (format or "ndjson").strip().lower()
    return Response(
        content=body,
        media_type=export_media_type(fmt),
        headers={
            "Content-Disposition": (
                f'attachment; filename="browser-receipts-archive-{archive_id}.'
                f'{export_extension(fmt)}"'
            ),
            "Cache-Control": "no-store",
        },
    )


@receipts_router.delete("/archives/{archive_id}")
async def delete_archived_receipts(archive_id: int):
    """Delete one receipt archive snapshot."""
    from backend.core.receipts_archive import delete_receipt_archive

    if not delete_receipt_archive(archive_id):
        raise HTTPException(status_code=404, detail="receipt archive not found")
    return {"deleted": True, "archive_id": archive_id}
