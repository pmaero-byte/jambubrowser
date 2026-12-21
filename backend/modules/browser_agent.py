"""
Browser sessions as a service — the agent loop, hardened.

Exposes the perception pattern that won the category's bake-offs
(accessibility/DOM snapshot → typed element catalog with refs → deterministic
dispatch by ref) with the safety rails browser agents need in production:

- **Domain allowlist** per session. Navigations outside it are refused; link
  clicks are pre-checked against the catalog ``href`` and post-checked after
  the action (a disallowed landing page is reverted to ``about:blank`` and
  recorded as a violation).
- **Approval gates**. Sessions can require ``approve=true`` for input
  actions, and a *risk classifier* (buy/pay/delete/send/transfer/…) always
  requires explicit approval — prompt injection cannot click "Delete
  account" through the agent.
- **PII scrubbing**. Snapshot text, element names and hrefs pass through the
  shared :class:`PIIDetector` before an agent sees them.
- **Per-step receipts**. Every step is hash-chained (MeshPay's JS-faithful
  canonical serializer); the session receipt log has a Merkle root and can be
  signed into an evidence bundle.

The page is abstracted behind a small adapter (:class:`PlaywrightPage` in
production, a scripted fake in tests), so the safety semantics are unit
tested without a browser.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import hashlib
import inspect
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Optional

from backend.core.approval import (
    ApprovalError,
    act_operation,
    approval_mode,
    approval_secret,
    canonical_digest,
    signed_approvals_required,
    step_operation,
    verify_approval_token,
    webmcp_operation,
)
from backend.core.browser_mandates import MandateError, capability_for_action
from backend.core.receipt_chain import compute_step_hash, verify_receipt_chain
from backend.core.security import is_safe_url
from backend.modules.browser_debug import (
    SourceMapData,
    compact_observation,
    diff_elements,
    map_url_for,
)

log = logging.getLogger("jambu.browser_agent")

MAX_SESSIONS = 4
SESSION_TTL_SECONDS = 900

# Active process reaper default: Greenwich asked for 5-minute idle TTL
# (JAMBU_BROWSER_IDLE_TTL / JAMBU_SESSION_IDLE_TTL, seconds).
SESSION_IDLE_TTL_SECONDS = 300


def _idle_ttl_seconds() -> int:
    for key in ("JAMBU_SESSION_IDLE_TTL", "JAMBU_BROWSER_IDLE_TTL"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            try:
                return max(30, int(raw))
            except ValueError:
                continue
    return SESSION_IDLE_TTL_SECONDS
MAX_TEXT_CHARS = 4000

# Ceiling for any single action's wait. Playwright's own 10s was hardcoded into
# every selector dispatch, so a step could neither fail faster nor wait longer
# than that regardless of what it asked for.
MAX_STEP_TIMEOUT_MS = 120000

# File uploads / downloads: bounded so a flow cannot exfiltrate or hoard disks.
MAX_UPLOAD_FILES = 10
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

# An assertion reads at most this much text before it truncates.
MAX_ASSERT_TEXT = 2000
# Options ``snapshot(compact=…)`` forwards to the pure observation projector.
_OBSERVE_OPTIONS = frozenset({
    "query", "roles", "fields", "match", "changed_since",
    "include_hidden", "limit", "text", "max_tokens",
})
# How many times a flow may silently re-observe to rescue a stale target
# before it gives up and asks the agent for a fresh observation.
DEFAULT_REOBSERVE_BUDGET = 3

# Actions the single-primitive verb (``act``) accepts; everything else in the
# vocabulary is reachable through the flow runner / batch verb.
_ACT_ACTIONS = (
    "click", "type", "upload", "drag", "wheel", "dblclick", "set_range",
    "select", "press", "check", "uncheck", "hover",
    "new_tab", "switch_tab", "close_tab",
)

# Refusal reasons that are policy blocks rather than failed page actions;
# used to label per-step receipts so a bundle distinguishes "blocked" from
# "assertion_failed"/"wait_timeout".
_FLOW_BLOCKED_REASONS = frozenset({
    "approval_required", "approval_invalid", "approval_expired",
    "approval_replayed", "approval_mismatch", "approval_unavailable",
    "blocked_domain", "blocked_protocol", "unsafe_url",
    "unknown_ref", "invalid_target", "human_takeover", "upload_path_denied",
    "invalid_step", "target_required", "invalid_action", "egress_policy",
    "mandate_not_found", "mandate_revoked", "mandate_expired",
    "mandate_capability", "mandate_origin", "mandate_limit",
    "mandate_rbac_required", "mandate_rbac_forbidden",
    "mandate_actor_token_expired",
})


# Context-local so one async request's verified flow-step token cannot
# pre-approve a concurrent request running against the same session.
_PREAPPROVED_STEP: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "jambu_preapproved_step", default=False,
)
# Set while a flow step has already been mandate-checked so nested navigate/act
# calls do not consume the same action twice.
_MANDATE_STEP_ACTIVE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "jambu_mandate_step_active", default=False,
)
_PENDING_APPROVAL_REASONS = frozenset({
    "approval_required", "approval_invalid", "approval_expired",
    "approval_mismatch",
})

_PENDING_CANDIDATE: contextvars.ContextVar[Optional[dict]] = (
    contextvars.ContextVar("jambu_pending_approval_candidate", default=None)
)


def _record_action_outcome(method):
    """Record failures/refusals and publish a pending-approval descriptor."""
    @functools.wraps(method)
    async def wrapper(self, action, *args, **kwargs):
        before = len(self.steps)
        candidate_token = _PENDING_CANDIDATE.set(None)
        try:
            try:
                result = await method(self, action, *args, **kwargs)
            except SessionRefused as exc:
                if len(self.steps) == before:
                    ref = kwargs.get("ref")
                    if ref is None and args and isinstance(args[0], str):
                        ref = args[0] if action not in ("selector",) else None
                    outcome = (
                        "blocked" if exc.reason in _FLOW_BLOCKED_REASONS
                        else "failed"
                    )
                    self._record(
                        action, outcome, ref=ref or None,
                        detail=f"{exc.reason}: {exc.detail or exc.reason}"[:200],
                    )
                if exc.reason in _PENDING_APPROVAL_REASONS:
                    self._commit_pending_candidate()
                raise
            except Exception as exc:
                if len(self.steps) == before:
                    self._record(
                        action, "failed",
                        detail=f"{type(exc).__name__}: {str(exc)[:160]}",
                    )
                raise
            self._clear_pending_approval()
            return result
        finally:
            _PENDING_CANDIDATE.reset(candidate_token)
    return wrapper

# Steps whose failure is worth explaining in DOM terms. A refused ``evaluate``
# (someone forgot ``approve=true``) needs no diagnosis; a click that timed out
# almost always does -- it was the wrong element, off-screen, disabled, or
# covered by something else.
_DIAGNOSABLE_ACTIONS = frozenset({
    "click", "dblclick", "type", "hover", "press", "select", "check", "uncheck",
    "set_range", "drag", "fill", "tap", "click_at",
    "wait", "wait_for", "assert", "assert_visible", "assert_not_visible",
    "assert_text", "assert_count", "assert_value", "upload", "attach_file",
    # A download that never starts is usually the same story as a click that
    # never lands: the trigger moved, was covered, or is disabled.
    "download", "expect_download", "assert_download",
})

# Loopback / private hosts that a *local* test session is allowed to reach.
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"}

# Injected before flows so transitions/animations don't cause flaky reads.
DISABLE_ANIM_CSS = (
    "*,*::before,*::after{transition:none!important;animation:none!important;"
    "animation-duration:0s!important;caret-color:transparent!important}"
)


def _run_isolated(awaitable):
    """Resolve an awaitable on a private event loop.

    Only for the odd adapter whose synchronous telemetry hook happens to return
    a coroutine; the real adapter is synchronous, so this is a compatibility
    path rather than something to lean on.
    """
    try:
        return asyncio.run(_as_coroutine(awaitable)) or {}
    except Exception:
        log.debug("could not resolve async telemetry hook", exc_info=True)
        return {}


async def _as_coroutine(awaitable):
    return await awaitable


def _wants_visible(step: dict) -> bool:
    """Whether a wait step is satisfied by a *rendered* element (the default).

    Waiting for a selector to exist matches nodes that are in the DOM but not on
    screen, and waiting for text matches the document title or offscreen copy.
    Both let a flow continue onto a page that has not finished rendering, so
    the next step reads a half-built DOM. ``visible: false`` opts back into the
    looser existence check for the cases that genuinely want it.
    """
    value = step.get("visible", True)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)

# Words that mark an action as irreversible/high-stakes regardless of session
# settings. Matched case-insensitively against element name/role/href.
RISKY_PATTERNS = (
    "buy", "purchase", "checkout", "pay ", "payment", "delete", "remove",
    "send", "transfer", "withdraw", "subscribe", "unsubscribe", "confirm",
    "order", "book", "publish", "post ", "submit", "sign up", "sign-up",
    "donate", "upgrade", "cancel plan", "close account",
)




# ---------------------------------------------------------------------------
# Page adapters
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------

@dataclass
class Step:
    seq: int
    ts: float
    action: str
    outcome: str            # ok | blocked | reverted
    url: str
    ref: Optional[str] = None
    detail: str = ""
    prev_hash: Optional[str] = None
    step_hash: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "seq": self.seq, "ts": self.ts, "action": self.action,
            "outcome": self.outcome, "url": self.url, "ref": self.ref,
            "detail": self.detail, "prev_hash": self.prev_hash,
            "step_hash": self.step_hash,
        }


# SessionRefused now lives in browser_agent_errors so extracted subsystems can
# raise it without importing this module (see that file's docstring).
from backend.modules.browser_agent_errors import SessionRefused  # noqa: E402

# Re-exported so existing importers keep working while the implementation
# lives with the assertion engine that owns it.
from backend.modules.browser_assertions import json_path as _json_path  # noqa: E402,F401

# The flow/report helpers live in browser_flow (they are pure functions over
# JSON, so they can be tested without a session). Imported here because
# run_flow/act_many are their only callers and they are part of this module's
# contract.
from backend.modules.browser_flow import (  # noqa: E402,F401
    FLOW_BLOCKED_REASONS,
    MAX_BATCH_ACTS,
    MAX_FLOW_STEPS,
    MAX_TARGET_CANDIDATES,
    MUTATING_ACTIONS,
    classify_flow_status,
    classify_step_failure,
    estimate_primitive_cost,
    estimate_tokens,
    host_of,
    normalize_acts,
    normalize_flow_steps,
    parse_dialog_spec,
    record_flow_savings,
    render_flow_report,
    summarize_flow_diagnostics,
    token_savings,
)

# The page adapter (PlaywrightPage, Telemetry, the catalog JS and the coverage
# arithmetic) lives in browser_page: session logic and driver logic change for
# different reasons and are read from different tracebacks. These names are
# re-exported because this module is the entry point browser-agent code imports,
# and because MAX_ELEMENTS is used below.
from backend.modules.browser_page import (  # noqa: E402,F401
    DEFAULT_STEP_TIMEOUT_MS,
    MAX_ELEMENTS,
    PageAdapter,
    PlaywrightPage,
    Telemetry,
    summarise_coverage,
)
from backend.modules.browser_step_actions import (  # noqa: E402
    run_api_step,
    run_dialog_and_navigation,
    run_file_step,
    run_interaction,
    run_pointer_step,
)

# Old private spellings, kept so any importer of them still resolves.
_host = host_of  # noqa: E305,F401
_FLOW_BLOCKED_REASONS = FLOW_BLOCKED_REASONS  # noqa: E305,F401


def host_allowed(host: str, allow_domains: list[str]) -> bool:
    """Exact host or subdomain match against the session allowlist."""
    host = (host or "").lower()
    if not host:
        return False
    # Local-workspace mode: loopback/file hosts pass when allowlisted.
    try:
        from backend.core.security import _local_workspaces_allowed
        if host in ("localhost", "127.0.0.1", "::1") and _local_workspaces_allowed():
            for domain in allow_domains:
                d = str(domain).lower().lstrip(".")
                if host == d or (d in ("localhost", "127.0.0.1", "*")):
                    return True
    except Exception:
        log.debug("ignored failure", exc_info=True)
    for domain in allow_domains:
        domain = domain.lower().lstrip(".")
        if host == domain or host.endswith("." + domain):
            return True
    return False


# Implicit ARIA roles for the snapshot's tag set, so the AX tree reads the way
# the spec's example does (``link`` / ``textbox``) instead of raw tag names.
_AX_TAG_ROLES = {
    "a": "link", "button": "button", "select": "combobox",
    "textarea": "textbox", "option": "option", "summary": "button",
}
_AX_INPUT_ROLES = {
    "text": "textbox", "search": "searchbox", "email": "textbox",
    "password": "textbox", "tel": "textbox", "url": "textbox",
    "number": "spinbutton", "checkbox": "checkbox", "radio": "radio",
    "range": "slider", "file": "button", "submit": "button",
    "reset": "button", "button": "button", "color": "button",
    "date": "textbox", "datetime-local": "textbox", "month": "textbox",
    "time": "textbox", "week": "textbox",
}
_AX_VALUE_ROLES = frozenset({"textbox", "searchbox", "combobox", "spinbutton"})


def ax_role(element: dict) -> str:
    """Role for one snapshot element: explicit role attr wins, else implicit."""
    explicit = str(element.get("role") or "").strip().lower()
    if explicit:
        return explicit
    tag = str(element.get("tag") or "").lower()
    if tag == "input":
        return _AX_INPUT_ROLES.get(str(element.get("type") or "text").lower(), "textbox")
    return _AX_TAG_ROLES.get(tag, tag or "element")


def classify_risk(*parts: str) -> Optional[str]:
    """Return the matched risky phrase, or None for ordinary elements."""
    blob = " ".join(p or "" for p in parts).lower()
    for pattern in RISKY_PATTERNS:
        if pattern in blob:
            return pattern.strip()
    return None

# ---------------------------------------------------------------------------
# Local file access: uploads in, downloads out
# ---------------------------------------------------------------------------

UPLOAD_ROOTS_ENV = "JAMBU_UPLOAD_ROOTS"
DOWNLOAD_DIR_ENV = "JAMBU_DOWNLOAD_DIR"


def _roots(raw: str) -> list[str]:
    parts = [p for p in (raw or "").split(os.pathsep) if p.strip()]
    return [os.path.realpath(os.path.expanduser(p)) for p in parts]


def upload_roots() -> list[str]:
    """Directories an agent may read files *from* (default: the working dir).

    An upload step reads from the machine running the engine, so without a root
    fence a flow could ship ``~/.ssh/id_rsa`` through a contact form.
    """
    return _roots(os.environ.get(UPLOAD_ROOTS_ENV, "")) or [os.path.realpath(os.getcwd())]


def resolve_upload_paths(files: Any, *, roots: Optional[list[str]] = None) -> list[str]:
    """Validate agent-supplied upload paths; raise :class:`SessionRefused`.

    Every path must resolve inside a configured root, exist, and be a regular
    file under :data:`MAX_UPLOAD_BYTES`. Count is capped by MAX_UPLOAD_FILES.
    """
    if isinstance(files, str):
        files = [p for p in files.split(os.pathsep) if p.strip()]
    if not isinstance(files, list) or not files:
        raise SessionRefused("invalid_step", "upload requires a non-empty 'files' list")
    if len(files) > MAX_UPLOAD_FILES:
        raise SessionRefused(
            "upload_limit", f"at most {MAX_UPLOAD_FILES} files per upload step",
        )
    allowed = roots if roots is not None else upload_roots()
    out: list[str] = []
    for item in files:
        if not isinstance(item, str) or not item.strip():
            raise SessionRefused("invalid_step", "upload file entries must be strings")
        candidate = os.path.realpath(os.path.expanduser(item.strip()))
        if not any(
            candidate == root or candidate.startswith(root + os.sep)
            for root in allowed
        ):
            raise SessionRefused(
                "upload_path_denied",
                f"{item!r} is outside the upload roots "
                f"({UPLOAD_ROOTS_ENV}={os.pathsep.join(allowed)})",
            )
        if not os.path.isfile(candidate):
            raise SessionRefused("upload_path_denied", f"not a readable file: {item!r}")
        size = os.path.getsize(candidate)
        if size > MAX_UPLOAD_BYTES:
            raise SessionRefused(
                "upload_limit", f"{item!r} is {size} bytes (cap {MAX_UPLOAD_BYTES})",
            )
        out.append(candidate)
    return out


def download_dir_for(session_id: str, artifacts_dir: Optional[str] = None) -> str:
    """Where saved downloads land: the session's artifact dir when it has one."""
    if artifacts_dir:
        return artifacts_dir
    configured = _roots(os.environ.get(DOWNLOAD_DIR_ENV, ""))
    base = configured[0] if configured else os.path.join(
        tempfile.gettempdir(), f"jambu-downloads-{session_id}",
    )
    os.makedirs(base, exist_ok=True)
    return base




class BrowserAgentSession:
    """One agent-facing session: catalog snapshots, gated actions, receipts."""

    def __init__(
        self,
        session_id: str,
        page: PageAdapter,
        *,
        allow_domains: list[str],
        require_approval: bool = True,
        scrub_pii: bool = True,
        allow_private: bool = False,
        created_at: Optional[float] = None,
        artifacts_dir: Optional[str] = None,
        mandate: Optional[dict] = None,
        mandate_actor: Optional[str] = None,
        mandate_actor_exp: Optional[float] = None,
    ):
        if not allow_domains:
            raise ValueError("allow_domains must be non-empty (fail closed)")
        self.id = session_id
        self.page = page
        self.network_policy = getattr(page, "network_policy", None)
        self.allow_domains = [d.strip() for d in allow_domains if d.strip()]
        self.require_approval = require_approval
        # Capability-scoped team mandate attached at open; every mutating
        # action checks/consumes it through ``_enforce_mandate``.
        self.mandate_id: Optional[int] = (
            mandate.get("id") if isinstance(mandate, dict) else None
        )
        self.mandate_name: str = (
            str(mandate.get("name") or "") if isinstance(mandate, dict) else ""
        )
        self.mandate_actor: Optional[str] = (
            str(mandate_actor or "").strip().lower() or None
        )
        self.mandate_actor_exp: Optional[float] = (
            float(mandate_actor_exp) if mandate_actor_exp is not None else None
        )
        self.scrub_pii = scrub_pii
        # Local dev testing: permit loopback/private hosts, but only for hosts
        # that also appear in the explicit allowlist (both gates must agree).
        self.allow_private = allow_private
        self.created_at = created_at or time.time()
        self.last_activity = self.created_at
        self.sync_to_greenwich_memory = False
        self.greenwich_audit_score: Optional[float] = None
        self.steps: list[Step] = []
        self.catalog: dict[str, dict] = {}
        # Monotonic ref-catalog version. Every fresh observation issues a new
        # generation; invalidating the catalog (navigation, tab switch,
        # storage-state import) advances it too, so a caller holding refs from
        # an older snapshot can be rejected with ``stale_ref`` before approval
        # or action dispatch even if a later snapshot reused the same @eN ids.
        self.generation: int = 0
        self.last_url = ""
        self.closed = False
        self._source_maps: dict[str, Optional[SourceMapData]] = {}
        # Human-in-the-loop hook: interactive sessions can pause for a human
        # (CAPTCHA/2FA) and resume. The desktop UI drives this; the backend
        # exposes the state and frame.
        self.human_takeover = False
        # Action recording: when on, performed actions are captured as a flow.
        self.recording = False
        self.recorded_steps: list[dict] = []
        self._settle_ms = 0
        self._forbid_evaluate = False
        # Last API-step response, read by assert_status/json/latency/schema.
        self._last_api: Optional[dict] = None
        # Last verified download, so a follow-up step can assert on its content
        # or a later step can parse the exported file.
        self._last_download: Optional[dict] = None
        # Where saved downloads land (artifact dir when the session has one).
        self.artifacts_dir = artifacts_dir
        # Signed operator approvals: one-time jti ledger (+ expiries).
        self._consumed_approvals: dict[str, float] = {}
        # Last blocked approval: operator-facing summary + exact operation
        # kept server-side so /approvals/pending can issue a bound token.
        self.pending_approval: Optional[dict] = None
        self._pending_operation: Optional[dict] = None
        self.last_evidence_bundle_id: Optional[int] = None

    # -- helpers -------------------------------------------------------------

    def touch(self) -> None:
        """Mark session activity (drives the idle-TTL reaper)."""
        self.last_activity = time.time()

    def _invalidate_catalog(self) -> int:
        """Drop all refs and advance the catalog generation (stale-ref fence)."""
        self.catalog = {}
        self.generation += 1
        return self.generation

    def _require_generation(self, generation: Optional[int], *,
                            action: str = "act", ref: str = "") -> None:
        """Refuse an action carrying refs from an older snapshot generation.

        ``None`` keeps legacy callers working: they still get the live
        identity check (or ``unknown_ref`` when the catalog is empty).
        """
        if generation is None:
            return
        try:
            expected = int(generation)
        except (TypeError, ValueError) as exc:
            raise SessionRefused(
                "invalid_step",
                f"generation must be an integer, got {generation!r}",
            ) from exc
        if expected != self.generation:
            raise SessionRefused(
                "stale_ref",
                f"ref belongs to snapshot generation {expected}, current is "
                f"{self.generation} — call browser_session_snapshot again",
            )

    @property
    def adapter(self) -> PageAdapter:
        return self.page

    @property
    def idle_seconds(self) -> float:
        return time.time() - getattr(self, "last_activity", self.created_at)

    def _scrub(self, text: str) -> str:
        if not text:
            return text
        # Untrusted-content hygiene runs regardless of the PII policy. Masking
        # PII is a *privacy* control; removing invisible characters and flagging
        # injection markers is *visibility parity* — it stops a page hiding
        # instructions from the human while the model still reads them. Element
        # names and hrefs are attacker-controlled text, so this is the front
        # door of the boundary and must not be conditional.
        from backend.core.untrusted import sanitize_untrusted

        cleaned = sanitize_untrusted(text, detect=True)
        if cleaned.injection_markers:
            log.warning(
                "possible prompt injection in page content: %s",
                ", ".join(cleaned.injection_markers),
            )

        masked = cleaned.text
        if not self.scrub_pii:
            return masked

        from backend.core.privacy import PIIDetector

        for pii_type in PIIDetector.PATTERNS:
            masked = PIIDetector.mask_pii(masked, pii_type)
        return masked

    def _scrub_step(self, text: str, override: Any = None) -> str:
        """Mask *text* honouring a per-step ``scrub`` override.

        ``None`` keeps the session policy. ``True``/``False`` force masking or
        raw output for this one step. An unrecognised value keeps the session
        policy rather than guessing, because silently treating ``"false"`` (the
        string, from a JSON-ish caller) as True would keep masking.
        """
        if override is None:
            return self._scrub(text)
        if isinstance(override, bool):
            return self._mask(text) if override else text
        if isinstance(override, str):
            lowered = override.strip().lower()
            if lowered in ("true", "1", "yes", "on"):
                return self._mask(text)
            if lowered in ("false", "0", "no", "off"):
                return text
        return self._scrub(text)

    @staticmethod
    def _mask(text: str) -> str:
        """Apply every PII pattern regardless of the session's policy."""
        if not text:
            return text
        from backend.core.privacy import PIIDetector

        masked = text
        for pii_type in PIIDetector.PATTERNS:
            masked = PIIDetector.mask_pii(masked, pii_type)
        return masked

    def _record(self, action: str, outcome: str, *, url: str = "",
                ref: Optional[str] = None, detail: str = "") -> Step:
        prev = self.steps[-1].step_hash if self.steps else None
        step = Step(
            seq=len(self.steps) + 1, ts=time.time(), action=action,
            outcome=outcome, url=url or self.last_url, ref=ref, detail=detail,
            prev_hash=prev,
        )
        payload = {
            "seq": step.seq, "ts": step.ts, "action": step.action,
            "outcome": step.outcome, "url": step.url, "ref": step.ref,
            "detail": step.detail, "prev_hash": step.prev_hash,
        }
        step.step_hash = compute_step_hash(payload)
        self.steps.append(step)
        return step

    def _approval_hint(self) -> str:
        if signed_approvals_required():
            return (
                "a signed operator approval token is required; "
                "approve=true is disabled in signed-approval mode"
            )
        return "re-send with approve=true"

    def _approval_record_blocked(self, action: str, code: str, message: str,
                                 ref: Optional[str] = None) -> None:
        self._record(action, "blocked", ref=ref, detail=message[:200])

    def _consume_approval_payload(self, payload: dict) -> None:
        jti = str(payload.get("jti") or "")
        exp = float(payload.get("exp") or 0)
        now = time.time()
        for key in [
            token for token, expiry in self._consumed_approvals.items()
            if expiry <= now
        ]:
            self._consumed_approvals.pop(key, None)
        if not jti:
            raise ApprovalError("approval_invalid", "approval token has no jti")
        if jti in self._consumed_approvals:
            raise ApprovalError(
                "approval_replayed",
                "approval token has already been used in this session",
            )
        self._consumed_approvals[jti] = max(exp, now + 1)

    def _set_pending_approval(
        self, action: str, operation: dict, *, ref: str = "",
        selector: str = "", detail: str = "",
    ) -> None:
        """Remember the exact blocked operation for operator approval."""
        target = ""
        if ref and ref in self.catalog:
            target = str(self.catalog[ref].get("name") or "")
        self._pending_operation = operation
        self.pending_approval = {
            "kind": str(operation.get("kind") or "act"),
            "action": str(operation.get("action") or action),
            "ref": str(ref or ""),
            "selector": str(selector or ""),
            "target": target,
            "page_url": self.last_url,
            "digest": canonical_digest(operation),
            "detail": str(detail or "")[:200],
        }

    def _commit_pending_candidate(self) -> None:
        candidate = _PENDING_CANDIDATE.get()
        if isinstance(candidate, dict) and candidate.get("operation") is not None:
            self._set_pending_approval(
                candidate.get("action", "act"), candidate["operation"],
                ref=candidate.get("ref", ""),
                selector=candidate.get("selector", ""),
                detail=candidate.get("detail", ""),
            )

    def _clear_pending_approval(self) -> None:
        self.pending_approval = None
        self._pending_operation = None

    def mandate_info(self) -> Optional[dict[str, Any]]:
        """Live mandate state for session info/UI (None when unbound)."""
        if not self.mandate_id:
            return None
        try:
            from backend.core.browser_mandates import get_mandate

            mandate = get_mandate(self.mandate_id)
        except Exception:
            log.debug("mandate lookup failed", exc_info=True)
            return {
                "id": self.mandate_id, "name": self.mandate_name,
                "status": "unavailable",
            }
        if mandate is None:
            return {
                "id": self.mandate_id, "name": self.mandate_name,
                "status": "missing",
            }
        return mandate

    def _enforce_mandate(
        self, action: str, *, capability: Optional[str] = None,
        url: str = "", ref: str = "",
    ) -> None:
        """Check and consume one action against the session mandate, if bound.

        Raised ``SessionRefused`` reasons are ``mandate_*``; callers record the
        blocked receipt. Read-only actions (no capability mapping) are free.
        Nested calls made while a flow step is already checked are skipped via
        ``_MANDATE_STEP_ACTIVE`` so each action consumes exactly once.
        """
        if not self.mandate_id or _MANDATE_STEP_ACTIVE.get():
            return
        cap = capability if capability is not None else capability_for_action(action)
        if not cap:
            return
        if (
            self.mandate_actor_exp is not None
            and time.time() >= self.mandate_actor_exp
        ):
            raise SessionRefused(
                "mandate_actor_token_expired",
                "mandate actor token has expired; reopen the session with a fresh token",
            )
        target_url = (url or "").strip()
        if not target_url and ref:
            element = self.catalog.get(ref)
            href = str((element or {}).get("href") or "").strip()
            if href.startswith(("http://", "https://")):
                target_url = href
        if not target_url:
            target_url = self.last_url or ""
        try:
            from backend.core.browser_mandates import consume_mandate_action

            consume_mandate_action(
                int(self.mandate_id), cap, target_url=target_url,
                actor=self.mandate_actor,
            )
        except MandateError as exc:
            raise SessionRefused(exc.reason, exc.message) from exc

    def _resolve_operation_approval(
        self, action: str, approve: bool, approval_token: str,
        operation: dict, *, ref: Optional[str] = None,
    ) -> bool:
        """Validate a signed token (if supplied) or apply the legacy boolean."""
        if approval_token:
            try:
                secret = approval_secret()
                payload = verify_approval_token(
                    approval_token, secret, session_id=self.id,
                    operation=operation,
                )
                self._consume_approval_payload(payload)
                return True
            except ApprovalError as exc:
                self._approval_record_blocked(
                    action, exc.code, exc.message, ref=ref,
                )
                raise SessionRefused(exc.code, exc.message) from exc
        if signed_approvals_required():
            return False
        return bool(approve)

    def _resolve_approval(
        self, action: str, approve: bool, approval_token: str = "", *,
        ref: str = "", selector: str = "", text: str = "", value: str = "",
        key: str = "", files: Any = None, dialog: Any = None, tab: str = "",
        url: str = "", extra: Optional[dict] = None,
    ) -> bool:
        """Resolve effective approval for one direct ``act``-style call."""
        if _PREAPPROVED_STEP.get():
            return True
        operation = act_operation(
            page_url=self.last_url, action=action, ref=ref,
            selector=selector, text=text, value=value, key=key,
            files=files, dialog=dialog, tab=tab, url=url, extra=extra,
        )
        _PENDING_CANDIDATE.set({
            "action": action, "operation": operation, "ref": ref,
            "selector": selector, "detail": self._approval_hint(),
        })
        if approval_token or signed_approvals_required():
            return self._resolve_operation_approval(
                action, approve, approval_token, operation,
                ref=ref or selector or None,
            )
        return bool(approve)

    def _resolve_step_approval(self, step: dict, approve: bool,
                               approval_token: str = "") -> bool:
        """Resolve approval for a declarative flow step (step-bound token)."""
        if _PREAPPROVED_STEP.get():
            return True
        action = str(step.get("action") or "step").strip().lower()
        operation = step_operation(step)
        _PENDING_CANDIDATE.set({
            "action": action, "operation": operation,
            "ref": str(step.get("ref") or ""),
            "selector": str(step.get("selector") or ""),
            "detail": self._approval_hint(),
        })
        if approval_token or signed_approvals_required():
            return self._resolve_operation_approval(
                action, approve, approval_token, operation,
                ref=str(step.get("ref") or "") or None,
            )
        return bool(approve)

    def _require_agent_control(self, action: str) -> None:
        """Refuse mutating actions while a human has taken over the session."""
        if self.human_takeover:
            raise SessionRefused(
                "human_takeover",
                f"session is under human control; '{action}' refused",
            )

    def _url_allowed_after_nav(self, url: str) -> bool:
        """Post-navigation gate that understands file:// URLs.

        ``host_allowed`` is the right question for http(s); a ``file://`` page
        has no host at all, so it has to be judged by workspace confinement
        instead — otherwise every local preview is silently reverted to
        ``about:blank`` after loading correctly.
        """
        if str(url or "").lower().startswith("file:"):
            try:
                from backend.core.security import is_safe_file_url
                return is_safe_file_url(url)
            except Exception:
                return False
        return host_allowed(host_of(url), self.allow_domains)

    def _check_navigation(self, url: str) -> None:
        # Local-workspace preview: file:// confined to workspace roots.
        try:
            from backend.core.security import is_safe_file_url
            if isinstance(url, str) and url.lower().startswith("file:"):
                if is_safe_file_url(url):
                    return
                raise SessionRefused("unsafe_url", f"file URL outside workspace roots: {url}")
        except SessionRefused:
            raise
        except Exception:
            log.debug("ignored failure", exc_info=True)
        try:
            from backend.core.security import is_engine_url
            if is_engine_url(url):
                raise SessionRefused(
                    "blocked_domain",
                    "the engine's own HTTP surface is not reachable from an agent session",
                )
        except SessionRefused:
            raise
        except Exception:
            log.warning("engine-origin check errored; continuing", exc_info=True)
        try:
            from backend.core.egress import EgressPolicy
            mode = getattr(getattr(self, "network_policy", None), "network_mode", None)
            decision = EgressPolicy(mode).check_url(url)
            if not decision.allowed:
                raise SessionRefused(
                    "blocked_domain",
                    f"destination is outside egress mode {decision.mode!r} "
                    f"({decision.reason})",
                )
        except SessionRefused:
            raise
        except Exception:
            log.warning("egress navigation check errored; continuing", exc_info=True)
        if not is_safe_url(url, allow_private=self.allow_private):
            raise SessionRefused("unsafe_url", f"URL failed safety checks: {url}")
        if not host_allowed(host_of(url), self.allow_domains):
            raise SessionRefused(
                "blocked_domain",
                f"{host_of(url) or url} is outside the allowlist: {self.allow_domains}",
            )

    def _guard_click_target(self, ref: str) -> dict:
        element = self.catalog.get(ref)
        if element is None:
            raise SessionRefused(
                "unknown_ref", f"{ref} is not in the current snapshot — snapshot again",
            )
        href = element.get("href") or ""
        if href and href.startswith("http"):
            host = host_of(href)
            if host and not host_allowed(host, self.allow_domains):
                raise SessionRefused(
                    "blocked_domain",
                    f"link target {host} is outside the allowlist: {self.allow_domains}",
                )
        return element

    # -- API -----------------------------------------------------------------

    @property
    def download_dir(self) -> str:
        """Directory saved downloads land in (created on the first download)."""
        return download_dir_for(self.id, self.artifacts_dir)

    def info(self) -> dict:
        return {
            "session_id": self.id,
            "allow_domains": self.allow_domains,
            "require_approval": self.require_approval,
            "approval_mode": approval_mode(),
            "signed_approvals_required": signed_approvals_required(),
            "scrub_pii": self.scrub_pii,
            "allow_private": self.allow_private,
            "network_policy": (
                self.network_policy.report() if self.network_policy is not None
                else {"enforced": False, "reason": "adapter_without_request_policy"}
            ),
            "created_at": self.created_at,
            "age_seconds": round(time.time() - self.created_at, 1),
            "steps": len(self.steps),
            "url": self.last_url,
            "generation": self.generation,
            "closed": self.closed,
            "mandate": self.mandate_info(),
            "mandate_actor": self.mandate_actor,
            "mandate_actor_expires_at": self.mandate_actor_exp,
        }

    async def navigate(self, url: str) -> dict:
        self.touch()
        self._require_agent_control("navigate")
        try:
            self._enforce_mandate("navigate", capability="navigate", url=url)
            self._check_navigation(url)
        except SessionRefused as refusal:
            self._record("navigate", "blocked", url=url, detail=refusal.detail)
            await self._emit_event("error", {"message": refusal.detail or refusal.reason,
                                             "reason": refusal.reason, "url": url})
            raise
        # nav:start fires before the request so a status bar can show
        # "connecting" rather than only reporting completion. Navigating
        # changes the document: fence every ref issued before this call, even
        # when goto raises after partially committing.
        await self._emit_event("nav:start", {"url": url})
        self._invalidate_catalog()
        try:
            await self.page.goto(url)
        except Exception as exc:
            if "ERR_BLOCKED_BY_CLIENT" in str(exc):
                # The request-level egress/allowlist policy aborted the
                # navigation (Playwright surfaces that as a blocked client
                # request). That is a policy refusal, not a harness bug:
                # record it as blocked and raise the typed reason so HTTP
                # clients get 403 egress_policy instead of an unhandled 500.
                detail = (
                    f"navigation to {url} was blocked by the egress/request "
                    f"policy (ERR_BLOCKED_BY_CLIENT); check allow_domains, "
                    f"allow_private and network_mode"
                )
                self._record("navigate", "blocked", url=url, detail=detail[:200])
                await self._emit_event("error", {
                    "message": detail, "reason": "egress_policy", "url": url})
                raise SessionRefused("egress_policy", detail) from exc
            self._record(
                "navigate", "failed", url=url,
                detail=f"{type(exc).__name__}: {str(exc)[:160]}",
            )
            raise
        self.last_url = await self.page.current_url()
        self.touch()
        await self._emit_event("nav:domcontentloaded",
                               {"url": self.last_url, "title": await self._page_title()})
        await self._emit_event("nav:networkidle", {"url": self.last_url})
        # Post-check: redirects can land outside the allowlist.
        if not self._url_allowed_after_nav(self.last_url):
            await self.page.goto("about:blank")
            self._record(
                "navigate", "reverted", url=self.last_url,
                detail=f"redirected outside allowlist: {host_of(self.last_url)}",
            )
            await self._emit_event("error", {
                "message": f"redirect landed on {host_of(self.last_url)} (outside allowlist); reverted",
                "reason": "blocked_domain", "url": self.last_url})
            raise SessionRefused(
                "blocked_domain",
                f"redirect landed on {host_of(self.last_url)} (outside allowlist); reverted",
            )
        step = self._record("navigate", "ok", url=self.last_url)
        self._capture_step({"action": "navigate", "url": url})
        return {"url": self.last_url, "generation": self.generation,
                "step": step.to_dict()}

    # -- tabs / popups -------------------------------------------------------

    async def tabs(self) -> list[dict]:
        """List open tabs/popups for this session."""
        fn = getattr(self.page, "tabs", None)
        if not callable(fn):
            return [{
                "id": "tab1", "url": self.last_url, "title": "",
                "active": True, "popup": False,
            }]
        try:
            result = fn()
            if inspect.isawaitable(result):
                result = await result
        except SessionRefused:
            raise
        except Exception as exc:  # adapter fakes may not implement tabs
            raise SessionRefused("unsupported_action",
                                 f"tabs unavailable: {type(exc).__name__}") from exc
        return list(result or [])

    async def new_tab(self, url: str = "") -> dict:
        """Open a new tab (optionally navigating) and make it active."""
        self.touch()
        self._require_agent_control("new_tab")
        target = (url or "").strip()
        try:
            self._enforce_mandate("new_tab", capability="navigate", url=target)
        except SessionRefused as refusal:
            self._record(
                "new_tab", "blocked", url=target,
                detail=(refusal.detail or refusal.reason)[:200],
            )
            raise
        if target:
            self._check_navigation(target)
        try:
            info = await self._call_optional("new_tab", target)
        except SessionRefused:
            raise
        tab_id = str((info or {}).get("tab") or (info or {}).get("id") or "")
        self._invalidate_catalog()
        try:
            self.last_url = await self.page.current_url()
        except Exception:
            self.last_url = str((info or {}).get("url") or self.last_url)
        if target and not self._url_allowed_after_nav(self.last_url):
            try:
                if tab_id:
                    await self._call_optional("close_tab", tab_id)
            except Exception:
                log.debug("failed to close disallowed new tab", exc_info=True)
            self._record("new_tab", "reverted", url=self.last_url,
                         detail=f"new tab landed outside allowlist: {host_of(self.last_url)}")
            raise SessionRefused(
                "blocked_domain",
                f"new tab navigated to {host_of(self.last_url)} (outside allowlist)",
            )
        step = self._record("new_tab", "ok", detail=f"opened {tab_id or 'tab'} {target[:120]}".strip())
        self._capture_step({"action": "new_tab", "tab": tab_id,
                            **({"url": target} if target else {})})
        return {"outcome": "ok", "tab": tab_id, "url": self.last_url,
                "generation": self.generation, "step": step.to_dict()}

    async def switch_tab(self, tab_id: str) -> dict:
        """Switch the active page to *tab_id*; stale refs are cleared."""
        self.touch()
        self._require_agent_control("switch_tab")
        target = (tab_id or "").strip()
        if not target:
            raise SessionRefused("invalid_step", "switch_tab requires a tab id")
        info = await self._call_optional("switch_tab", target)
        self._invalidate_catalog()
        try:
            self.last_url = await self.page.current_url()
        except Exception:
            self.last_url = str((info or {}).get("url") or self.last_url)
        step = self._record("switch_tab", "ok", detail=f"active tab {target}")
        self._capture_step({"action": "switch_tab", "tab": target})
        return {"outcome": "ok", "tab": target, "url": self.last_url,
                "generation": self.generation, "step": step.to_dict()}

    async def close_tab(self, tab_id: str) -> dict:
        """Close *tab_id*; refuses to close the last open tab."""
        self.touch()
        self._require_agent_control("close_tab")
        target = (tab_id or "").strip()
        if not target:
            raise SessionRefused("invalid_step", "close_tab requires a tab id")
        info = await self._call_optional("close_tab", target)
        self._invalidate_catalog()
        try:
            self.last_url = await self.page.current_url()
        except Exception:
            self.last_url = str((info or {}).get("url") or self.last_url)
        active = str((info or {}).get("active") or "")
        step = self._record("close_tab", "ok", detail=f"closed {target}")
        self._capture_step({"action": "close_tab", "tab": target})
        return {"outcome": "ok", "closed": target, "tab": active,
                "url": self.last_url, "generation": self.generation,
                "step": step.to_dict()}

    # -- storage_state / named encrypted profiles ----------------------------

    async def export_storage_state(self) -> dict:
        """Return this session's allowlisted cookies/localStorage state."""
        self.touch()
        self._require_agent_control("export_storage_state")
        from backend.modules.browser_profiles import (
            ProfileError,
            filter_storage_state,
            summarize_storage_state,
            validate_storage_state,
        )
        try:
            raw = await self._call_optional("export_storage_state")
            clean = validate_storage_state(raw)
        except ProfileError as exc:
            raise SessionRefused("invalid_storage_state", str(exc)) from exc
        filtered, dropped = filter_storage_state(clean, self.allow_domains)
        summary = summarize_storage_state(filtered)
        detail = f"exported {summary['cookies']} cookie(s), {summary['origins']} origin(s)"
        if dropped:
            detail += f" (dropped {dropped} outside allowlist)"
        self._record("storage_state", "ok", detail=detail)
        return filtered

    async def import_storage_state(self, state: Any) -> dict:
        """Apply allowlisted cookies/localStorage to the live context."""
        self.touch()
        self._require_agent_control("import_storage_state")
        from backend.modules.browser_profiles import (
            ProfileError,
            filter_storage_state,
            summarize_storage_state,
            validate_storage_state,
        )
        try:
            clean = validate_storage_state(state)
            filtered, dropped = filter_storage_state(clean, self.allow_domains)
        except ProfileError as exc:
            raise SessionRefused("invalid_storage_state", str(exc)) from exc
        if (clean["cookies"] or clean["origins"]) and not (
                filtered["cookies"] or filtered["origins"]):
            raise SessionRefused(
                "blocked_domain",
                "storage_state has no cookies/origins inside the session allowlist",
            )
        info = await self._call_optional("import_storage_state", filtered) or {}
        self._invalidate_catalog()
        summary = summarize_storage_state(filtered)
        detail = f"imported {summary['cookies']} cookie(s), {summary['origins']} origin(s)"
        if dropped:
            detail += f" (dropped {dropped} outside allowlist)"
        self._record("storage_state", "ok", detail=detail)
        self._capture_step({"action": "storage_state", "op": "import",
                            "cookies": summary["cookies"],
                            "origins": summary["origins"]})
        return {"cookies": int(info.get("cookies", summary["cookies"]) or 0),
                "origins": int(info.get("origins", summary["origins"]) or 0),
                "dropped": dropped}

    async def save_profile(self, name: str) -> dict:
        """Encrypt and persist this session's allowlisted storage_state."""
        self.touch()
        self._require_agent_control("save_profile")
        from backend.modules.browser_profiles import (
            ProfileError,
            get_profile_store,
            summarize_storage_state,
        )
        state = await self.export_storage_state()
        try:
            info = get_profile_store().save(name, state)
        except ProfileError as exc:
            self._record("profile_save", "blocked", detail=str(exc)[:160])
            raise SessionRefused("invalid_profile", str(exc)) from exc
        summary = summarize_storage_state(state)
        self._record("profile_save", "ok",
                     detail=f"saved encrypted profile {info['name']} ({summary['cookies']} cookie(s), {summary['origins']} origin(s))")
        self._capture_step({"action": "profile_save", "name": info["name"]})
        return {"outcome": "ok", "name": info["name"], "encrypted": True,
                "cookies": summary["cookies"], "origins": summary["origins"]}

    async def load_profile(self, name: str) -> dict:
        """Decrypt a named profile and import its allowlisted state."""
        self.touch()
        self._require_agent_control("load_profile")
        from backend.modules.browser_profiles import (
            ProfileError,
            ProfileNotFound,
            get_profile_store,
        )
        try:
            state = get_profile_store().load(name)
        except ProfileNotFound as exc:
            raise SessionRefused("profile_not_found", str(exc)) from exc
        except ProfileError as exc:
            raise SessionRefused("invalid_profile", str(exc)) from exc
        summary = await self.import_storage_state(state)
        self._record("profile_load", "ok", detail=f"loaded profile {name}")
        self._capture_step({"action": "profile_load", "name": name})
        return {"outcome": "ok", "name": name, **summary}

    async def fallback_capture(self, key: str, *, vision: bool = False,
                               prompt: str = "") -> dict:
        """Capture a canvas/PDF fallback screenshot (+ optional vision analysis)."""
        target = (key or "").strip()
        if not target:
            raise SessionRefused("invalid_step", "fallback key is required")
        result = await self._call_optional(
            "fallback_capture", target, vision=bool(vision), prompt=prompt,
        )
        if not isinstance(result, dict):
            result = {"kind": "unknown", "key": target}
        has_vision = "vision" in result
        self._record(
            "fallback", "ok",
            detail=(f"{result.get('kind', 'fallback')} {target}"
                    + (" +vision" if has_vision else "")
                    + (f" vision_error={result['vision_error'][:80]}"
                       if result.get("vision_error") else "")),
        )
        self._capture_step({"action": "fallback", "key": target,
                            "vision": bool(has_vision)})
        return result

    async def _emit_event(self, event: str, data: dict) -> None:
        """Best-effort publish onto the Greenwich session event bus.

        Emission never fails a navigation or an action: a telemetry outage must
        not break the browser. Subscribers are per-session SSE queues.
        """
        try:
            from backend.engine_runtime import manager as _manager
            await _manager.emit_session_event(self.id, event, data)
        except Exception:
            log.debug("session event emit failed (%s)", event, exc_info=True)

    async def _page_title(self) -> str:
        """Page title for ``nav:domcontentloaded`` ("" when unavailable)."""
        try:
            return str(await self._call_optional("evaluate", "() => document.title") or "")[:120]
        except Exception:
            return ""

    async def _read_state(self) -> dict:
        """Fetch + scrub the current page state and refresh the catalog.

        Does *not* append a receipt — internal re-observations between flow
        steps should not pollute the audited step log.
        """
        raw = await self.page.snapshot()
        # A fresh snapshot assigns new positional refs; bump before storing so
        # any request carrying an older generation is refused as stale_ref.
        self.generation += 1
        elements = []
        for element in (raw.get("elements") or [])[:MAX_ELEMENTS]:
            raw_states = element.get("states")
            scrubbed_states = None
            if isinstance(raw_states, dict):
                scrubbed_states = {
                    str(k): (self._scrub(v) if isinstance(v, str) else v)
                    for k, v in raw_states.items()
                }
            elements.append({
                "ref": element.get("ref"),
                "tag": element.get("tag"),
                "role": element.get("role"),
                "type": element.get("type"),
                "name": self._scrub(element.get("name") or ""),
                "href": self._scrub(element.get("href") or ""),
                "value": self._scrub(element.get("value") or ""),
                "visible": element.get("visible", True),
                "disabled": bool(element.get("disabled", False)),
                "checked": element.get("checked"),
                # Only present when the element is not in the top document:
                # an agent must know a ref lives in an iframe (or a shadow root)
                # before it decides a click "did nothing".
                **({"frame": element["frame"], "frame_url": element.get("frame_url", "")}
                   if element.get("frame") else {}),
                **({"shadow": True} if element.get("shadow") else {}),
                **({"states": scrubbed_states} if scrubbed_states else {}),
                **({"cdp": True, "backend_node_id": element["backend_node_id"]}
                   if element.get("cdp") else {}),
                "risk": classify_risk(
                    element.get("name") or "", element.get("href") or "",
                ),
            })
        self.catalog = {e["ref"]: e for e in elements if e.get("ref")}
        text = self._scrub((raw.get("text") or "")[:MAX_TEXT_CHARS])
        self.last_url = raw.get("url") or self.last_url
        # Computed accessibility tree (ARIA roles/states/labels + structure).
        from backend.modules.browser_ax import build_catalog_ax, scrub_ax

        ax = None
        ax_fn = getattr(self.page, "accessibility_snapshot", None)
        if callable(ax_fn):
            try:
                candidate = ax_fn()
                if inspect.isawaitable(candidate):
                    candidate = await candidate
                if isinstance(candidate, dict) and candidate.get("tree") is not None:
                    ax = candidate
            except Exception:
                log.debug("accessibility_snapshot failed; using catalog fallback",
                          exc_info=True)
        if ax is None:
            ax = build_catalog_ax(elements)
        ax = scrub_ax(ax, self._scrub)
        state = {
            "url": self.last_url,
            "title": self._scrub(raw.get("title") or ""),
            "text": text,
            "elements": elements,
            "count": len(elements),
            "generation": self.generation,
            "ax": ax,
            "ax_tree": (ax or {}).get("text", ""),
        }
        if raw.get("frames"):
            state["frames"] = raw["frames"]
        if raw.get("tabs") is not None:
            state["tabs"] = raw["tabs"]
        if raw.get("fallbacks"):
            state["fallbacks"] = raw["fallbacks"]
        if raw.get("pdf"):
            state["pdf"] = raw["pdf"]
        return state

    async def snapshot(self, *, compact: bool = False, delta: bool = False,
                       observe: Optional[dict] = None) -> dict:
        """Perceive the page, optionally projected down to a token budget.

        The full state is what ``act`` resolves refs against and what the
        evidence bundle records, so it stays the default. ``compact``
        returns the same page through :func:`compact_observation` — column
        rows instead of dicts, a relevance filter and a hard token ceiling
        — for a caller that only needs to *read* the page rather than act
        on every row. ``delta`` additionally reports only what moved since
        the previous observation, which is the question a caller actually
        has right after a mutating step.
        """
        previous = list(self.catalog.values())
        state = await self._read_state()
        self._record("snapshot", "ok", url=self.last_url,
                     detail=f"{state['count']} elements")
        if not compact and not delta:
            return state
        options = dict(observe or {})
        unknown = sorted(set(options) - _OBSERVE_OPTIONS)
        if unknown:
            raise SessionRefused(
                "invalid_observation",
                f"unknown observe option(s): {', '.join(unknown)}; "
                f"expected any of {', '.join(sorted(_OBSERVE_OPTIONS))}",
            )
        if delta:
            # An absent previous catalog must stay None. Diffing against an
            # empty list would report the whole page as "added" instead of
            # listing its rows, which is the opposite of a delta.
            options.setdefault("changed_since", previous or None)
        return compact_observation(state, **options)

    def _scrub_value(self, value):
        """Recursively PII-scrub a bounded JSON value from a page tool."""
        if isinstance(value, str):
            return self._scrub(value)
        if isinstance(value, list):
            return [self._scrub_value(v) for v in value[:100]]
        if isinstance(value, dict):
            return {
                str(k)[:200]: self._scrub_value(v)
                for k, v in list(value.items())[:100]
            }
        return value

    async def _webmcp_list(self, *, timeout: Optional[int] = None) -> dict:
        fn = getattr(self.page, "webmcp_tools", None)
        if not callable(fn):
            return {
                "supported": False, "count": 0, "tools": [], "errors": [],
            }
        wait_ms = max(100, min(self._step_timeout_ms(timeout), 30000))
        raw = await self._call_optional("webmcp_tools", timeout_ms=wait_ms)
        tools = []
        for tool in (raw or {}).get("tools") or []:
            cleaned = self._scrub_value(tool)
            cleaned["frame_url"] = self._scrub(str(cleaned.get("frame_url") or ""))
            cleaned["untrusted"] = True
            tools.append(cleaned)
        return {
            "supported": bool((raw or {}).get("supported")),
            "count": len(tools),
            "tools": tools,
            "errors": self._scrub_value((raw or {}).get("errors") or []),
        }

    async def webmcp_tools(self, *, timeout: Optional[int] = None) -> dict:
        """List page-declared WebMCP tools (untrusted; bounded/scrubbed)."""
        self.touch()
        result = await self._webmcp_list(timeout=timeout)
        self._record("webmcp_list", "ok", detail=f"{result['count']} tool(s)")
        return result

    async def webmcp_call(self, name: str, arguments: Optional[dict] = None,
                          *, approve: bool = False,
                          timeout: Optional[int] = None,
                          approval_token: str = "") -> dict:
        """Execute one page-declared WebMCP tool under session rails."""
        self.touch()
        self._require_agent_control("webmcp_call")
        from backend.modules.browser_webmcp import (
            validate_webmcp_arguments,
            validate_webmcp_name,
        )

        ok, message = validate_webmcp_name(name)
        if not ok:
            self._record("webmcp_call", "blocked", ref=str(name)[:80],
                         detail=message)
            raise SessionRefused("invalid_tool_name", message)
        raw_args = arguments if arguments is not None else {}
        ok, message = validate_webmcp_arguments(raw_args)
        if not ok:
            self._record("webmcp_call", "blocked", ref=name, detail=message)
            raise SessionRefused("invalid_arguments", message)
        args = dict(raw_args)
        try:
            self._enforce_mandate("webmcp_call", capability="webmcp")
        except SessionRefused as refusal:
            self._record(
                "webmcp_call", "blocked", ref=name,
                detail=(refusal.detail or refusal.reason)[:160],
            )
            raise
        listed = await self._webmcp_list(timeout=timeout)
        tool = next(
            (t for t in listed["tools"] if t.get("name") == name), None,
        )
        if tool is None:
            detail = (
                "page did not register this WebMCP tool (snapshot/act via DOM "
                "remains available)"
            )
            self._record("webmcp_call", "blocked", ref=name, detail=detail)
            raise SessionRefused("unknown_tool", f"{name!r}: {detail}")
        annotations = tool.get("annotations") or {}
        needs_approval = (
            self.require_approval
            or bool(annotations.get("consequential"))
        )
        operation = webmcp_operation(
            page_url=self.last_url, name=name, arguments=args,
        )
        if approval_token or signed_approvals_required():
            try:
                effective_approve = self._resolve_operation_approval(
                    "webmcp_call", approve, approval_token, operation,
                    ref=name,
                )
            except SessionRefused:
                self._set_pending_approval(
                    "webmcp_call", operation, ref=name,
                    detail=self._approval_hint(),
                )
                raise
        else:
            effective_approve = bool(approve)
        if needs_approval and not effective_approve:
            reason = (
                "page marks this tool consequential"
                if annotations.get("consequential")
                else "session requires approval for page tools"
            )
            if signed_approvals_required() and not approval_token:
                reason = (
                    "page tools need a signed operator approval token in "
                    "signed-approval mode (approve=true is disabled)"
                )
            self._record("webmcp_call", "blocked", ref=name, detail=reason)
            self._set_pending_approval(
                "webmcp_call", operation, ref=name, detail=reason,
            )
            raise SessionRefused(
                "approval_required", f"WebMCP tool {name!r}: {reason}",
            )
        fn = getattr(self.page, "webmcp_call", None)
        if not callable(fn):
            self._record("webmcp_call", "blocked", ref=name,
                         detail="adapter does not support WebMCP")
            raise SessionRefused(
                "unsupported_action", "page adapter does not support WebMCP",
            )
        wait_ms = max(100, min(self._step_timeout_ms(timeout), 60000))
        try:
            raw = await self._call_optional(
                "webmcp_call", name, args, timeout_ms=wait_ms,
            )
        except SessionRefused as refusal:
            self._record("webmcp_call", "blocked", ref=name,
                         detail=(refusal.detail or refusal.reason)[:160])
            raise
        except Exception as exc:  # noqa: BLE001 - adapter error is a refusal
            detail = f"WebMCP tool {name!r} failed: {str(exc)[:160]}"
            self._record("webmcp_call", "blocked", ref=name, detail=detail)
            raise SessionRefused("webmcp_error", detail) from exc
        result = self._scrub_value((raw or {}).get("result") or {})
        frame_url = self._scrub(str((raw or {}).get("frame_url") or ""))
        is_error = bool(isinstance(result, dict) and result.get("isError"))
        outcome = "error" if is_error else "ok"
        digest_src = json.dumps(result, sort_keys=True, default=str)
        digest = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:12]
        self._record(
            "webmcp_call", outcome, ref=name,
            detail=(
                f"WebMCP tool {name}; annotations="
                f"{','.join(sorted(annotations)) or 'none'}; digest={digest}"
            ),
        )
        if outcome == "ok":
            self._clear_pending_approval()
        return {
            "outcome": outcome,
            "name": name,
            "annotations": annotations,
            "frame_url": frame_url,
            "result": result,
            "untrusted": True,
        }

    @_record_action_outcome
    async def act(self, action: str, ref: str, *, text: str = "",
                  approve: bool = False, selector: str = "",
                  files: Optional[list] = None, dialog: Any = "",
                  timeout: Optional[int] = None, value: str = "",
                  key: str = "", tab: str = "", url: str = "",
                  approval_token: str = "",
                  generation: Optional[int] = None, **extra) -> dict:
        """One primitive action, with the rails.

        ``dialog`` answers the native dialog this action raises (``"accept"`` /
        ``"dismiss"`` / ``{"accept": true, "text": "…"}`` for ``prompt()``),
        which is what makes a ``confirm()``-guarded button testable in one call
        instead of an arm-then-click race.

        ``timeout`` is this action's wait budget in ms. It used to be accepted
        by the flow runner and then dropped, so a step written with
        ``"timeout": 1500`` to fail fast still burned the full 10s -- the wrong
        trade for a negative assertion ("this must not appear"). It is now
        honoured on every dispatch path below.

        Catalog-ref verbs: ``click``, ``type`` (``text``), ``select`` (option
        ``value`` or ``text``), ``press`` (``key`` or ``text``, default Enter),
        ``check``/``uncheck``, ``hover``, and ``upload``. Every one re-checks
        live ref identity, runs the risk/approval gate and writes a receipt and
        captured-step entry. For ``select`` the chosen option is part of the
        risk check; for ``press`` the key name is.
        """
        self.touch()
        if action not in _ACT_ACTIONS:
            raise SessionRefused("unknown_action", f"unsupported action: {action}")
        self._require_agent_control(action)
        self._require_generation(generation, action=action, ref=ref or selector)
        self._enforce_mandate(action, url=url, ref=ref or selector)
        approve = self._resolve_approval(
            action, approve, approval_token, ref=ref, selector=selector,
            text=text, value=value, key=key, files=files, dialog=dialog,
            tab=tab, url=url, extra=extra,
        )
        if dialog:
            await self.arm_dialog(dialog)
        wait_ms = self._step_timeout_ms(timeout)
        if action == "upload":
            return await self.upload_files(
                ref, files or [], approve=approve, selector=selector,
                timeout=wait_ms, _approval_resolved=True,
            )
        if selector and not ref:
            return await self.act_selector(action, selector, text=text,
                                           approve=approve, timeout=wait_ms,
                                           value=value, key=key,
                                           _approval_resolved=True, **extra)
        if action == "new_tab":
            return await self.new_tab(url or text)
        if action == "switch_tab":
            return await self.switch_tab(tab or text or value)
        if action == "close_tab":
            return await self.close_tab(tab or text or value)
        if action == "press" and not ref:
            # Global key press (no catalog ref): Escape to dismiss a dialog,
            # Tab to move focus, or Enter to submit the focused control.
            pressed_key = key or text or "Enter"
            risk = classify_risk(pressed_key)
            if risk and not approve:
                self._record(
                    action, "blocked",
                    detail=(
                        f"approval required (risky key: {risk!r}); "
                        f"{self._approval_hint()}"
                    ),
                )
                raise SessionRefused(
                    "approval_required",
                    f"pressing {pressed_key!r} looks irreversible ({risk!r}); "
                    f"{self._approval_hint()}",
                )
            if self.require_approval and not approve:
                self._record(action, "blocked",
                             detail=f"session requires approval; {self._approval_hint()}")
                raise SessionRefused(
                    "approval_required",
                    f"session requires approval for input actions; {self._approval_hint()}",
                )
            if not self.last_url:
                try:
                    self.last_url = await self.page.current_url()
                except Exception:
                    log.debug("current_url unavailable before global press",
                              exc_info=True)
            before_url = self.last_url
            await self._call_optional("press", "", pressed_key, timeout_ms=wait_ms)
            await self._settle_navigation(action, "", before_url)
            step = self._record(action, "ok", detail=f"pressed {pressed_key[:40]}")
            self._capture_step({"action": "press", "key": pressed_key, "target": "page"})
            return {"outcome": "ok", "url": self.last_url,
                    "generation": self.generation, "step": step.to_dict()}

        element = self.catalog.get(ref)
        if element is None:
            raise SessionRefused(
                "unknown_ref", f"{ref} is not in the current snapshot — snapshot again",
            )
        # The catalog is a claim about the DOM at snapshot time. Re-check the
        # live identity immediately before dispatch so a page that moved the
        # ref (or a positional reuse after mutation) cannot redirect an
        # approved action onto a different element.
        is_cdp_ref = bool(element.get("cdp")) or element.get("backend_node_id") is not None
        original_name = (element.get("name") or "").strip()
        if is_cdp_ref:
            # Closed-shadow refs cannot be resolved from page JS; validate via
            # CDP DOM.describeNode + Accessibility.getPartialAXTree.
            live = None
            live_fn = getattr(self.page, "cdp_describe_ref", None)
            if callable(live_fn):
                try:
                    live = live_fn(ref)
                    if inspect.isawaitable(live):
                        live = await live
                except Exception:
                    live = None
            if not isinstance(live, dict):
                self._record(action, "blocked", ref=ref,
                             detail="CDP ref no longer resolves in the live page")
                raise SessionRefused(
                    "stale_ref",
                    f"{ref} no longer resolves (closed shadow root) — snapshot again",
                )
            live_name = (live.get("name") or "").strip()
            if (str(live.get("tag") or "").lower() != str(element.get("tag") or "").lower()
                    or live_name != original_name):
                self._record(action, "blocked", ref=ref,
                             detail="CDP ref identity changed since snapshot")
                raise SessionRefused(
                    "stale_ref",
                    f"{ref} now points at a different closed-shadow element — snapshot again",
                )
        else:
            describe = getattr(self.page, "describe_ref", None)
            if callable(describe):
                try:
                    live = await describe(ref)
                except Exception:
                    live = None
                if not isinstance(live, dict):
                    self._record(action, "blocked", ref=ref,
                                 detail="ref no longer resolves in the live page")
                    raise SessionRefused(
                        "stale_ref",
                        f"{ref} no longer resolves — snapshot again",
                    )
                live_name = (live.get("name") or "").strip()
                if (live.get("tag") != element.get("tag")
                        or live_name != original_name):
                    self._record(action, "blocked", ref=ref,
                                 detail="ref identity changed since snapshot")
                    raise SessionRefused(
                        "stale_ref",
                        f"{ref} now points at a different element — snapshot again",
                    )

        # Per-verb target/value validation before any risk or dispatch work.
        selected_value = value or text
        pressed_key = key or text or "Enter"
        tag = (element.get("tag") or "").lower()
        role = (element.get("role") or "").lower()
        eltype = (element.get("type") or "").lower()
        to = extra.get("to") if extra.get("to") is not None else extra.get("end")
        dx = float(extra.get("dx", 0) or 0)
        dy = float(extra.get("dy", 0) or 0)
        gsteps = int(extra.get("steps", 20) or 20)
        gbutton = str(extra.get("button") or "left").lower()
        gmodifiers = extra.get("modifiers") or []
        gpress = bool(extra.get("press", True))
        slider_raw = value if value not in ("", None) else text
        if action == "select":
            if not (tag == "select" or role == "combobox"):
                self._record(action, "blocked", ref=ref,
                             detail=f"select requires a select/combobox, got <{tag}>")
                raise SessionRefused(
                    "invalid_target",
                    f"select requires a <select> element, got <{tag}>",
                )
            if not selected_value.strip():
                self._record(action, "blocked", ref=ref,
                             detail="select requires a value")
                raise SessionRefused("invalid_step",
                                     "select requires a non-empty option value")
        elif action in ("check", "uncheck"):
            is_toggle = ((tag == "input" and eltype in ("checkbox", "radio"))
                         or role in ("checkbox", "radio", "switch"))
            if not is_toggle:
                self._record(action, "blocked", ref=ref,
                             detail=f"{action} requires checkbox/radio, got <{tag}>")
                raise SessionRefused(
                    "invalid_target",
                    f"{action} requires a checkbox or radio, got <{tag}>",
                )
        elif action == "drag":
            if not isinstance(to, dict) or not (
                    {"x", "y"} & set(to) or {"dx", "dy"} & set(to)):
                self._record(action, "blocked", ref=ref,
                             detail="drag requires a 'to' destination ({x,y} or {dx,dy})")
                raise SessionRefused(
                    "invalid_step",
                    "drag requires a 'to' destination ({x,y} or {dx,dy})",
                )
            if gbutton not in ("left", "right", "middle"):
                raise SessionRefused("invalid_step",
                                     f"button must be left/right/middle, got {gbutton!r}")
        elif action == "set_range":
            if not (tag == "input" and eltype == "range"):
                self._record(action, "blocked", ref=ref,
                             detail=f"set_range requires <input type=range>, got <{tag}>")
                raise SessionRefused(
                    "invalid_target",
                    f"set_range requires an <input type=range>, got <{tag}>",
                )
            if str(slider_raw).strip() == "":
                self._record(action, "blocked", ref=ref,
                             detail="set_range requires a value")
                raise SessionRefused("invalid_step", "set_range requires a value")
            try:
                slider_value = float(str(slider_raw))
            except (TypeError, ValueError):
                self._record(action, "blocked", ref=ref,
                             detail="set_range value must be numeric")
                raise SessionRefused("invalid_step", "set_range value must be numeric")

        risk_parts = [element.get("name") or "", element.get("href") or ""]
        if action == "select":
            risk_parts.append(selected_value)
        elif action == "press":
            risk_parts.append(pressed_key)
        risk = None if action in ("hover", "wheel") else classify_risk(*risk_parts)
        if risk and not approve:
            self._record(
                action, "blocked", ref=ref,
                detail=(
                    f"approval required (risky element: {risk!r}); "
                    f"{self._approval_hint()}"
                ),
            )
            raise SessionRefused(
                "approval_required",
                f"element looks irreversible ({risk!r}); {self._approval_hint()}",
            )
        if action == "drag" and not approve:
            self._record(
                action, "blocked", ref=ref,
                detail=(
                    "pointer drag requires approval; "
                    f"{self._approval_hint()}"
                ),
            )
            raise SessionRefused(
                "approval_required",
                "pointer drag dispatches raw pointer movement the risk classifier "
                f"cannot see; {self._approval_hint()}",
            )
        # Hover/wheel are non-mutating; session-wide approval gates apply to
        # actions that change page/form state or issue unclassified gestures.
        if action not in ("hover", "wheel") and self.require_approval and not approve:
            self._record(
                action, "blocked", ref=ref,
                detail=f"session requires approval; {self._approval_hint()}",
            )
            raise SessionRefused(
                "approval_required",
                f"session requires approval for input actions; {self._approval_hint()}",
            )

        if action in ("click", "dblclick"):
            self._guard_click_target(ref)  # may raise blocked_domain / unknown_ref

        before_url = self.last_url
        if is_cdp_ref:
            if action == "click":
                await self._call_optional("cdp_dispatch", ref, "click",
                                          timeout_ms=wait_ms)
            elif action == "type":
                await self._call_optional("cdp_dispatch", ref, "type",
                                          text=text, timeout_ms=wait_ms)
                if extra.get("press_enter"):
                    await self._call_optional(
                        "cdp_dispatch", ref, "press", key="Enter",
                        timeout_ms=wait_ms,
                    )
            elif action == "select":
                await self._call_optional("cdp_dispatch", ref, "select",
                                          text=selected_value, timeout_ms=wait_ms)
            elif action == "press":
                await self._call_optional("cdp_dispatch", ref, "press",
                                          key=pressed_key, timeout_ms=wait_ms)
            elif action in ("check", "uncheck"):
                await self._call_optional("cdp_dispatch", ref, action,
                                          timeout_ms=wait_ms)
            elif action in ("hover", "dblclick"):
                await self._call_optional("cdp_dispatch", ref, action,
                                          timeout_ms=wait_ms)
            else:
                raise SessionRefused(
                    "unsupported_action",
                    f"{action!r} is not supported on a CDP-pierced closed-shadow ref",
                )
        elif action == "click":
            # Routed through _call_optional so an adapter whose click() predates
            # the timeout keyword still works (test doubles, older adapters).
            await self._call_optional("click", ref, timeout_ms=wait_ms)
        elif action == "type":
            await self._call_optional("type_text", ref, text, timeout_ms=wait_ms)
            if extra.get("press_enter"):
                await self._call_optional("press", ref, "Enter", timeout_ms=wait_ms)
        elif action == "select":
            await self._call_optional("select_option", ref, selected_value,
                                      timeout_ms=wait_ms)
        elif action == "press":
            await self._call_optional("press", ref, pressed_key, timeout_ms=wait_ms)
        elif action in ("check", "uncheck"):
            await self._call_optional("check", ref, action == "check",
                                      timeout_ms=wait_ms)
        elif action == "hover":
            await self._call_optional("hover", ref, timeout_ms=wait_ms)
        elif action == "dblclick":
            await self._call_optional("dblclick", ref, timeout_ms=wait_ms)
        elif action == "drag":
            await self._call_optional("drag_ref", ref, to, steps=gsteps,
                                      button=gbutton, modifiers=gmodifiers,
                                      timeout_ms=wait_ms)
        elif action == "wheel":
            await self._call_optional("wheel_ref", ref, dx=dx, dy=dy,
                                      timeout_ms=wait_ms)
        elif action == "set_range":
            await self._call_optional("set_range_ref", ref, slider_value,
                                      press=gpress, steps=gsteps,
                                      timeout_ms=wait_ms)
        else:
            raise SessionRefused("target_required", f"'{action}' needs a selector")
        await self._settle_navigation(action, ref, before_url)

        if action == "type" and text:
            detail = f"{len(text)} characters (redacted)"
        elif action == "select":
            detail = f"selected {self._scrub(selected_value)[:60]}"
        elif action == "press":
            detail = f"pressed {pressed_key[:40]}"
        elif action == "dblclick":
            detail = "double-clicked"
        elif action == "drag":
            detail = f"dragged to {to}"
        elif action == "wheel":
            detail = f"wheeled dx={dx:g} dy={dy:g}"
        elif action == "set_range":
            detail = f"set range to {slider_value:g}"
        elif action in ("check", "uncheck", "hover"):
            detail = action
        else:
            detail = ""
        step = self._record(action, "ok", ref=ref, detail=detail)
        target = element.get("name") or ref
        if action == "click":
            self._capture_step({"action": "click", "target": target, "ref": ref})
        elif action == "type":
            name = (element.get("name") or "").lower()
            if eltype == "password" or "password" in name:
                recorded_value = "{{password}}"
            elif eltype == "email" or "email" in name:
                recorded_value = "{{email}}"
            else:
                recorded_value = self._scrub(text)
            self._capture_step({
                "action": "type", "target": target, "ref": ref,
                "value": recorded_value,
            })
        elif action == "select":
            self._capture_step({
                "action": "select", "target": target, "ref": ref,
                "value": self._scrub(selected_value),
            })
        elif action == "press":
            self._capture_step({
                "action": "press", "target": target, "ref": ref,
                "key": pressed_key,
            })
        elif action == "dblclick":
            self._capture_step({"action": "dblclick", "target": target, "ref": ref})
        elif action == "drag":
            self._capture_step({
                "action": "drag", "target": target, "ref": ref, "to": to,
                "steps": gsteps, "button": gbutton,
                **({"modifiers": gmodifiers} if gmodifiers else {}),
            })
        elif action == "wheel":
            self._capture_step({
                "action": "wheel", "target": target, "ref": ref,
                "dx": dx, "dy": dy,
            })
        elif action == "set_range":
            self._capture_step({
                "action": "set_range", "target": target, "ref": ref,
                "value": slider_value,
            })
        elif action in ("check", "uncheck", "hover"):
            self._capture_step({"action": action, "target": target, "ref": ref})
        return {"outcome": "ok", "url": self.last_url,
                "generation": self.generation, "step": step.to_dict()}

    async def _settle_navigation(self, action: str, ref: str, before_url: str) -> None:
        """Post-action URL check: revert disallowed landings, else adopt."""
        after_url = await self.page.current_url()
        if after_url == before_url:
            return
        if not self._url_allowed_after_nav(after_url):
            await self.page.goto("about:blank")
            self.last_url = "about:blank"
            self._invalidate_catalog()
            self._record(action, "reverted", ref=ref, url=after_url,
                         detail=f"navigation to {host_of(after_url)} blocked; reverted")
            raise SessionRefused(
                "blocked_domain",
                f"action navigated to {host_of(after_url)} (outside allowlist); reverted",
            )
        self.last_url = after_url
        self._invalidate_catalog()

    @_record_action_outcome
    async def act_selector(self, action: str, selector: str, *, text: str = "",
                           value: str = "", key: str = "",
                           approve: bool = False, timeout: Optional[int] = None,
                           approval_token: str = "",
                           _approval_resolved: bool = False,
                           **extra) -> dict:
        """Dispatch a primitive by CSS/XPath selector (bypasses the catalog).

        Selectors address elements the snapshot never catalogs, so the risk
        classifier cannot see them — every selector action always requires
        explicit approval. Supports click/type/select/press/check/uncheck/
        hover/dblclick/drag/wheel/set_range.
        """
        if action not in ("click", "type", "select", "press", "check",
                          "uncheck", "hover", "dblclick", "drag", "wheel",
                          "set_range"):
            raise SessionRefused("unknown_action", f"unsupported action: {action}")
        self._require_agent_control(action)
        if not _approval_resolved:
            self._enforce_mandate(action, ref=selector or "")
        if not _approval_resolved:
            approve = self._resolve_approval(
                action, approve, approval_token, selector=selector,
                text=text, value=value, key=key, extra=extra,
            )
        if not (selector or "").strip():
            raise SessionRefused("invalid_step", "selector is empty")
        if not approve:
            self._record(
                action, "blocked",
                detail=f"selector actions require approval; {self._approval_hint()}",
            )
            raise SessionRefused(
                "approval_required",
                "selector actions address unclassified elements; "
                f"{self._approval_hint()}",
            )
        if action == "select" and not (value or text).strip():
            raise SessionRefused("invalid_step", "select requires a non-empty option value")
        selected_value = value or text
        pressed_key = key or text or "Enter"
        to = extra.get("to") if extra.get("to") is not None else extra.get("end")
        dx = float(extra.get("dx", 0) or 0)
        dy = float(extra.get("dy", 0) or 0)
        gsteps = int(extra.get("steps", 20) or 20)
        gbutton = str(extra.get("button") or "left").lower()
        gmodifiers = extra.get("modifiers") or []
        gpress = bool(extra.get("press", True))
        slider_raw = value if value not in ("", None) else text
        slider_value = 0.0
        if action == "drag":
            if not isinstance(to, dict) or not (
                    {"x", "y"} & set(to) or {"dx", "dy"} & set(to)):
                raise SessionRefused(
                    "invalid_step",
                    "drag requires a 'to' destination ({x,y} or {dx,dy})",
                )
            if gbutton not in ("left", "right", "middle"):
                raise SessionRefused("invalid_step",
                                     f"button must be left/right/middle, got {gbutton!r}")
        elif action == "set_range":
            if str(slider_raw).strip() == "":
                raise SessionRefused("invalid_step", "set_range requires a value")
            try:
                slider_value = float(str(slider_raw))
            except (TypeError, ValueError):
                raise SessionRefused("invalid_step", "set_range value must be numeric")
        if not self.last_url:
            try:
                self.last_url = await self.page.current_url()
            except Exception:
                # A page that cannot report its URL (closed/crashed) is
                # handled by the step itself; keep going.
                log.debug("current_url unavailable; using last known url",
                          exc_info=True)
        wait_ms = self._step_timeout_ms(timeout)
        before_url = self.last_url
        if action == "click":
            await self._call_optional("click_selector", selector, timeout_ms=wait_ms)
        elif action == "type":
            await self._call_optional("fill_selector", selector, text,
                                      timeout_ms=wait_ms)
        elif action == "select":
            await self._call_optional("select_selector", selector, selected_value,
                                      timeout_ms=wait_ms)
        elif action == "press":
            await self._call_optional("press_selector", selector, pressed_key,
                                      timeout_ms=wait_ms)
        elif action in ("check", "uncheck"):
            await self._call_optional("check_selector", selector,
                                      action == "check", timeout_ms=wait_ms)
        elif action == "hover":
            await self._call_optional("hover_selector", selector, timeout_ms=wait_ms)
        elif action == "dblclick":
            await self._call_optional("dblclick_selector", selector, timeout_ms=wait_ms)
        elif action == "drag":
            await self._call_optional("drag_selector", selector, to, steps=gsteps,
                                      button=gbutton, modifiers=gmodifiers,
                                      timeout_ms=wait_ms)
        elif action == "wheel":
            await self._call_optional("wheel_selector", selector, dx=dx, dy=dy,
                                      timeout_ms=wait_ms)
        elif action == "set_range":
            await self._call_optional("set_range_value", selector, slider_value,
                                      press=gpress, steps=gsteps,
                                      timeout_ms=wait_ms)
        await self._settle_navigation(action, None, before_url)
        if action == "type" and text:
            detail = f"{selector[:60]} ← {len(text)} characters (redacted)"
        elif action == "select":
            detail = f"{selector[:60]} ← {self._scrub(selected_value)[:40]}"
        elif action == "press":
            detail = f"{selector[:60]} ← {pressed_key[:40]}"
        elif action == "drag":
            detail = f"dragged {selector[:60]} to {to}"
        elif action == "wheel":
            detail = f"wheeled dx={dx:g} dy={dy:g} at {selector[:60]}"
        elif action == "set_range":
            detail = f"{selector[:60]} ← {slider_value:g}"
        else:
            detail = selector[:60]
        step = self._record(action, "ok", detail=detail)
        captured: dict = {"action": action, "selector": selector}
        if action == "type":
            captured["value"] = self._scrub(text)
        elif action == "select":
            captured["value"] = self._scrub(selected_value)
        elif action == "press":
            captured["key"] = pressed_key
        elif action == "drag":
            captured["to"] = to
            captured["steps"] = gsteps
            captured["button"] = gbutton
        elif action == "wheel":
            captured["dx"] = dx
            captured["dy"] = dy
        elif action == "set_range":
            captured["value"] = slider_value
        self._capture_step(captured)
        return {"outcome": "ok", "url": self.last_url,
                "generation": self.generation, "step": step.to_dict()}

    @staticmethod
    def _step_timeout_ms(timeout: Optional[int]) -> int:
        """Clamp a step's requested budget into a sane range.

        A step that asks for 0 or a negative wait means "as soon as possible",
        not "never". Anything above the ceiling is treated as the ceiling so a
        typo cannot wedge a flow for an hour.
        """
        if timeout is None:
            return MAX_STEP_TIMEOUT_MS
        try:
            value = int(timeout)
        except (TypeError, ValueError):
            return MAX_STEP_TIMEOUT_MS
        if value <= 0:
            return 1
        return min(value, MAX_STEP_TIMEOUT_MS)

    # -- dialogs --------------------------------------------------------------

    async def arm_dialog(self, spec: Any) -> dict:
        """Decide how the *next* dialog raised by an action is answered.

        Nothing is armed by default, which means dialogs get dismissed (the
        Playwright default) and still land in telemetry — an agent that ignores
        ``confirm()`` learns it changed nothing instead of guessing.
        """
        accept, text = parse_dialog_spec(spec)
        await self._call_optional("arm_dialog", accept, text)
        self._record("dialog", "ok", detail=f"armed {'accept' if accept else 'dismiss'}")
        return {"armed": "accept" if accept else "dismiss",
                **({"text": text} if text else {})}

    # -- uploads --------------------------------------------------------------

    async def upload_files(self, ref: str, files: Any, *, approve: bool = False,
                           selector: str = "", chooser: Optional[bool] = None,
                           timeout: Optional[int] = None,
                           approval_token: str = "",
                           _approval_resolved: bool = False) -> dict:
        """Attach local files to a file input, or feed the picker a button opens.

        Uploads read from the engine's own disk and the risk classifier cannot
        see file contents, so they always need ``approve=true`` (or a signed
        approval token in signed-approval mode) plus a path that resolves
        inside the configured upload roots.
        """
        self._require_agent_control("upload")
        if not _approval_resolved:
            self._enforce_mandate(
                "upload", capability="upload", ref=ref or selector or "",
            )
        if not _approval_resolved:
            approve = self._resolve_approval(
                "upload", approve, approval_token, ref=ref,
                selector=selector, files=files,
            )
        if not approve:
            self._record(
                "upload", "blocked", ref=ref or None,
                detail=f"uploads require approval; {self._approval_hint()}",
            )
            self._commit_pending_candidate()
            raise SessionRefused(
                "approval_required",
                f"upload reads local files; {self._approval_hint()}",
            )
        paths = resolve_upload_paths(files)
        element = self.catalog.get(ref) if ref else None
        if element is None and not selector:
            raise SessionRefused("target_required", "upload needs a 'ref' or 'selector'")
        wants_input = chooser is False or (
            chooser is None and element is not None
            and (element.get("tag") or "").lower() == "input"
            and (element.get("type") or "").lower() == "file"
        )
        wait_ms = self._step_timeout_ms(timeout)
        if selector and not ref:
            info = await self._call_optional("set_input_files_selector", selector,
                                             paths, timeout_ms=wait_ms)
        elif wants_input:
            info = await self._call_optional("set_input_files", ref, paths,
                                             timeout_ms=wait_ms)
        else:
            info = await self._call_optional("upload_via_chooser", ref, paths,
                                             timeout_ms=wait_ms)
        info = info or {}
        names = [os.path.basename(p) for p in paths]
        mode = str(info.get("mode") or ("input" if wants_input else "chooser"))
        step = self._record("upload", "ok", ref=ref or None,
                            detail=f"{len(paths)} file(s) via {mode}")
        self._capture_step({
            "action": "upload",
            "target": (element or {}).get("name") or ref or selector,
            "files": names,
            **({"chooser": True} if mode == "chooser" else {}),
        })
        return {"outcome": "ok", "url": self.last_url, "uploaded": names,
                "mode": mode, "generation": self.generation,
                "step": step.to_dict()}

    # -- batched primitives ---------------------------------------------------

    async def act_many(self, actions: Any, *, approve: bool = False,
                       stop_on_error: bool = True,
                       generation: Optional[int] = None) -> dict:
        """Run up to :data:`MAX_BATCH_ACTS` primitives in one call.

        The primitive loop's cost is round trips, not the actions: N acts means
        N tool calls and, because refs go stale after any mutation, up to N
        re-observations. This keeps every per-action receipt and refusal (each
        act is still recorded and hash-chained) but pays one tool call, one
        response, and zero re-snapshots while refs stay valid. When the page
        navigates mid-batch, the result says ``reobserve: true`` so the agent
        re-observes once instead of guessing.
        """
        items = normalize_acts(actions)
        try:
            self._require_generation(generation, action="act_batch", ref="batch")
        except SessionRefused:
            self._record("act_batch", "blocked",
                         detail=f"stale_ref: generation {generation} != {self.generation}")
            raise
        before_tel = self._telemetry_counts()
        before_url = self.last_url
        results: list[dict] = []
        failed = 0
        stopped_at: Optional[int] = None
        for index, item in enumerate(items):
            action = str(item.get("action") or "").strip().lower()
            ref = str(item.get("ref") or "")
            entry: dict = {"i": index, "action": action or "?"}
            if ref:
                entry["ref"] = ref
            wants_approve = bool(item.get("approve", approve))
            try:
                if action in _ACT_ACTIONS:
                    gesture: dict = {
                        k: item[k] for k in (
                            "to", "end", "dx", "dy", "steps", "button",
                            "modifiers", "press", "x", "y",
                        ) if k in item
                    }
                    extra = await self.act(
                        action, ref,
                        text=str(item.get("text", "") or ""),
                        value=str(item.get("value", "") or ""),
                        key=str(item.get("key", "") or ""),
                        approve=wants_approve,
                        selector=str(item.get("selector") or ""),
                        files=item.get("files"),
                        dialog=item.get("dialog", ""),
                        timeout=item.get("timeout"),
                        approval_token=str(item.get("approval_token") or ""),
                        **gesture,
                    )
                else:
                    # Everything the flow runner understands (press, select,
                    # check, hover, wait, assert_*, navigate, download, …) is
                    # fair game in a batch too — with observe=False so the batch
                    # pays for one observation, not one per act.
                    step_token = str(item.get("approval_token") or "")
                    if step_token:
                        wants_approve = self._resolve_step_approval(
                            dict(item), True, step_token,
                        )
                    elif signed_approvals_required():
                        wants_approve = False
                    preapproved_token = None
                    try:
                        if step_token:
                            preapproved_token = _PREAPPROVED_STEP.set(True)
                        summary, extra = await self._run_step(
                            dict(item), approve=wants_approve, observe=False,
                        )
                    finally:
                        if preapproved_token is not None:
                            _PREAPPROVED_STEP.reset(preapproved_token)
                    entry["detail"] = summary
                entry["ok"] = True
                if extra.get("uploaded"):
                    entry["uploaded"] = extra["uploaded"]
                if extra.get("download"):
                    entry["download"] = extra["download"]
                if self.last_url != before_url:
                    entry["url"] = self.last_url
            except SessionRefused as refusal:
                entry["ok"] = False
                entry["reason"] = refusal.reason
                entry["error"] = (refusal.detail or refusal.reason)[:200]
                if refusal.candidates:
                    entry["candidates"] = refusal.candidates[:MAX_TARGET_CANDIDATES]
                failed += 1
            except Exception as exc:  # harness/page error, not a safety refusal
                entry["ok"] = False
                entry["reason"] = "harness_error"
                entry["error"] = str(exc)[:200]
                failed += 1
            results.append(entry)
            if failed and stop_on_error:
                stopped_at = index
                break
        deltas = {
            key: value - before_tel.get(key, 0)
            for key, value in self._telemetry_counts().items()
        }
        deltas = {key: value for key, value in deltas.items() if value}
        self._record(
            "act_batch", "ok" if not failed else "failed",
            detail=f"{len(results) - failed}/{len(items)} acts ok",
        )
        out: dict = {
            "ok": failed == 0,
            "count": len(results),
            "passed": len(results) - failed,
            "url": self.last_url,
            "generation": self.generation,
            "results": results,
        }
        if stopped_at is not None:
            out["stopped_at"] = stopped_at
        if self.last_url != before_url:
            out["reobserve"] = True
        if deltas:
            out["telemetry"] = deltas
        return out

    def telemetry_report(self, *, drain: bool = False) -> dict:
        """Read standing console/network/dialog telemetry — no re-snapshot.

        Lets a primitive loop answer "did anything break?" for a few dozen
        tokens instead of re-snapshotting the page to find out.
        """
        data = self._drain_telemetry() if drain else self._peek_telemetry()
        data.setdefault("dialogs", [])
        out: dict = {
            "session_id": self.id, "url": self.last_url,
            "supported": bool(data), **data,
        }
        made = getattr(self.page, "requests", None)
        if isinstance(made, list):
            out["requests_made"] = len(made)
        if drain:
            self._record("telemetry", "ok", detail="drained")
        return out

    def resolve_target(self, target: str) -> str:
        """Resolve a ref or a human-readable target to a catalog ref.

        Accepts ``@e3`` refs, exact names, role-prefixed names
        ("button Sign in"), and unique substrings. Ambiguity raises with a
        bounded candidate list so the agent can retry in one fewer round trip.
        """
        if not target or not str(target).strip():
            raise SessionRefused("target_required", "step needs a 'ref' or 'target'")
        t = str(target).strip()
        if t in self.catalog:
            return t
        if t.startswith("@e"):
            raise SessionRefused(
                "unknown_ref", f"{t} is not in the current snapshot — snapshot again",
            )
        low = t.lower()

        def match(pred) -> list[str]:
            return [r for r, e in self.catalog.items() if pred(e)]

        exact = match(lambda e: (e.get("name") or "").strip().lower() == low)
        if len(exact) == 1:
            return exact[0]

        parts = low.split(None, 1)
        if len(parts) == 2 and parts[0] in {
            "button", "link", "input", "select", "textarea", "tab", "checkbox", "a",
        }:
            role, rest = parts
            role_hits = match(
                lambda e: (e.get("role") or e.get("tag") or "").lower() == role
                and rest in (e.get("name") or "").lower()
            )
            if len(role_hits) == 1:
                return role_hits[0]

        contains = match(lambda e: low in (e.get("name") or "").lower())
        if len(contains) == 1:
            return contains[0]

        pool = exact or contains
        candidates = [
            {
                "ref": r, "tag": self.catalog[r].get("tag"),
                "role": self.catalog[r].get("role"),
                "name": (self.catalog[r].get("name") or "")[:60],
            }
            for r in pool[:MAX_TARGET_CANDIDATES]
        ]
        if candidates:
            raise SessionRefused(
                "target_ambiguous",
                f"{target!r} matched {len(pool)} elements; use a ref",
                candidates=candidates,
            )
        raise SessionRefused(
            "target_not_found",
            f"no element matches {target!r}",
            candidates=[
                {"ref": r, "name": (e.get("name") or "")[:50]}
                for r, e in list(self.catalog.items())[:MAX_TARGET_CANDIDATES]
            ],
        )

    async def _target(self, step: dict) -> str:
        if not self.catalog:
            await self._read_state()
        target = step.get("ref") or step.get("target") or step.get("name") or ""
        return self.resolve_target(target)

    # -- optional adapter capabilities --------------------------------------

    async def _call_optional(self, name: str, *args, **kwargs):
        fn = getattr(self.page, name, None)
        if fn is None:
            raise SessionRefused(
                "unsupported_action", f"page adapter does not support {name!r}",
            )
        from backend.modules.browser_page import (
            _accepted_keywords,
            _is_signature_error,
        )

        try:
            result = fn(*args, **kwargs)
        except TypeError as exc:
            # An adapter that predates a keyword we now pass (the timeout on
            # every click/fill, or a new pointer method's signature) should
            # degrade to the old call rather than fail the step as a typo. A
            # TypeError from *inside* the adapter is a real bug and re-raised.
            if not _is_signature_error(exc, fn, name):
                raise
            accepted = _accepted_keywords(fn)
            trimmed = {k: v for k, v in kwargs.items()
                       if k in accepted or not accepted}
            result = fn(*args, **trimmed)
        if inspect.isawaitable(result):
            result = await result
        return result

    def _drain_telemetry(self) -> dict:
        """Take everything buffered since the last drain.

        Synchronous like :meth:`_peek_telemetry` because callers are sync too,
        and because the drain must happen at the same instant as the peek that
        follows it. An async hook is resolved on a private loop.
        """
        drain = getattr(self.page, "drain_telemetry", None)
        if not callable(drain):
            return {}
        try:
            result = drain()
            if inspect.isawaitable(result):
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    return _run_isolated(result)
                return {}
            return result or {}
        except Exception:
            log.debug("drain_telemetry failed", exc_info=True)
            return {}

    def _peek_telemetry(self) -> dict:
        """Synchronous view of the buffers.

        Read from hot paths -- per-step attribution, assertions -- where
        awaiting would force the whole path async for no benefit. Tolerates a
        coroutine-returning double by closing it on a private loop.
        """
        peek = getattr(self.page, "peek_telemetry", None)
        if not callable(peek):
            return {}
        try:
            result = peek()
            if inspect.isawaitable(result):
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    return _run_isolated(result)
                # Inside a loop: a sync peek cannot wait on async work.
                return {}
            return result or {}
        except Exception:
            log.debug("peek_telemetry failed", exc_info=True)
            return {}

    async def _safe_state(self) -> dict:
        try:
            return await self._read_state()
        except Exception:
            return {"url": self.last_url, "title": "", "text": "",
                    "elements": [], "count": 0, "generation": self.generation}

    # -- declarative flow runner --------------------------------------------

    async def run_flow(
        self, steps, *, approve: bool = False, stop_on_failure: bool = False,
        observe: bool = True, network: Optional[dict] = None,
        freeze_animations: bool = True, resolve_sources: bool = False,
        settle_ms: int = 0, forbid_evaluate: bool = False,
        clock: Optional[dict] = None, throttle: Optional[dict] = None,
        coverage: bool = False, network_idle: bool = False,
        wait_network_idle_ms: int = 15000,
    ) -> dict:
        """Execute a declarative list of steps and return one compact report.

        This is the token-efficiency centrepiece: the agent describes the whole
        test once; the runner performs navigation, intent-based clicks/types,
        waits, assertions and re-observation internally, and hands back a
        pass/fail digest plus auto-collected console/network telemetry — no
        snapshot/act round trips per step.

        ``network`` installs request interception (mocks/fail/delay/offline),
        ``resolve_sources`` maps console errors through source maps, and each
        step carries the telemetry + DOM delta it caused.

        Determinism knobs (all optional, all reported back so a run states
        the conditions it executed under):

        ``clock``     — ``{"time": ..., "rate": 0}`` freezes/advances the
                        page clock (Playwright ``page.clock``).
        ``throttle``  — CDP network shaping (``{"offline": true}`` or
                        kbps/latency) so 3G / offline paths are testable.
        ``coverage``  — capture JS coverage and summarise used bytes per
                        script in the report (Chromium).
        ``network_idle`` — after every step, wait until the request count stops
                        changing before reading state. A dev server streaming
                        lazy chunks otherwise leaves the next step reading a
                        half-rendered page.
        """
        normalized = normalize_flow_steps(steps)
        results: list[dict] = []
        evaluated: list[dict] = []
        screenshots: list[dict] = []
        passed = failed = 0
        started = time.time()
        self._settle_ms = max(0, int(settle_ms or 0))
        self._forbid_evaluate = bool(forbid_evaluate)

        network_info: dict = {
            "rules": 0,
            "offline": False,
            "policy": bool(self.network_policy),
        }
        if network or self.network_policy is not None:
            network_info = await self._call_optional("setup_network", network or {}) or network_info
        determinism: dict = {}
        if clock:
            try:
                determinism["clock"] = await self._call_optional("install_clock", clock)
            except SessionRefused as exc:
                determinism["clock"] = {"skipped": exc.detail or "unsupported"}
        if throttle:
            try:
                determinism["throttle"] = await self._call_optional("set_throttle", throttle)
            except SessionRefused as exc:
                determinism["throttle"] = {"skipped": exc.detail or "unsupported"}
        coverage_info: dict = {}
        if coverage:
            try:
                await self._call_optional("start_coverage")
            except SessionRefused as exc:
                coverage_info = {"supported": False, "reason": exc.detail or "unsupported"}
        if freeze_animations:
            try:
                await self._call_optional("inject_css", DISABLE_ANIM_CSS)
            except SessionRefused:
                pass
        try:
            await self._call_optional("init_perf_observers")
        except SessionRefused:
            pass

        for i, step in enumerate(normalized, 1):
            t0 = time.time()
            action = (step.get("action") or "?").strip().lower()
            result: dict = {"i": i, "action": action, "status": "passed"}
            before_elements = list(self.catalog.values())
            before_tel = self._telemetry_counts()
            # Console output is attributed to the step running now, so a report
            # says *which* step produced an error rather than just that one did.
            begin = getattr(self.page, "begin_step", None)
            if callable(begin):
                begin(f"{i}:{action}")
            receipts_before = len(self.steps)
            try:
                step_token = str(step.get("approval_token") or "")
                if step_token:
                    step_approve = self._resolve_step_approval(
                        step, True, step_token,
                    )
                elif signed_approvals_required():
                    step_approve = False
                else:
                    step_approve = bool(step.get("approve", approve))
                preapproved_token = None
                if step_token:
                    preapproved_token = _PREAPPROVED_STEP.set(True)
                try:
                    detail, evidence = await self._run_step(
                        step, approve=step_approve, observe=observe,
                    )
                finally:
                    if preapproved_token is not None:
                        _PREAPPROVED_STEP.reset(preapproved_token)
                if len(self.steps) == receipts_before:
                    # Not every action family writes its own receipt (asserts,
                    # waits, downloads, …). Close that gap here so the chain
                    # covers every flow step, not just the ones that call act().
                    self._record(action, "ok",
                                 detail=f"step {i}: {str(detail or action)[:140]}")
                if detail:
                    result["detail"] = detail
                if evidence:
                    result.update(evidence)
                if evidence and evidence.get("evaluated") is not None:
                    evaluated.append({"i": i, "action": action,
                                      "value": evidence["evaluated"]})
                if evidence and evidence.get("screenshot_base64"):
                    screenshots.append({"i": i, "action": action,
                                        "bytes": evidence.get("screenshot_bytes", 0)})
                passed += 1
                self._clear_pending_approval()
            except SessionRefused as refusal:
                if refusal.reason in _PENDING_APPROVAL_REASONS:
                    if self.pending_approval is None:
                        self._set_pending_approval(
                            action, step_operation(step),
                            ref=str(step.get("ref") or ""),
                            selector=str(step.get("selector") or ""),
                            detail=self._approval_hint(),
                        )
                    else:
                        self._commit_pending_candidate()
                if len(self.steps) == receipts_before:
                    outcome = (
                        "blocked"
                        if refusal.reason in _FLOW_BLOCKED_REASONS
                        else "failed"
                    )
                    self._record(
                        action, outcome,
                        detail=(
                            f"step {i} ({refusal.reason}): "
                            f"{refusal.detail or refusal.reason}"
                        )[:200],
                    )
                result["status"] = classify_step_failure(refusal.reason)
                result["reason"] = refusal.reason
                result["error"] = refusal.detail or refusal.reason
                if refusal.candidates:
                    result["candidates"] = refusal.candidates
                # Why it failed, in the terms of the DOM: found at all, on
                # screen, actually clickable, or what is covering it. A
                # Playwright call log says "waiting for locator" which is not
                # an answer; an off-screen button at y=855 on an 844px viewport
                # is.
                if action in _DIAGNOSABLE_ACTIONS:
                    failure_cause = await self._diagnose(step, refusal)
                    if failure_cause:
                        result["failure_cause"] = failure_cause
                        if failure_cause.get("screenshot_base64"):
                            result["failure_screenshot_bytes"] = len(
                                failure_cause.pop("screenshot_base64"))
                failed += 1
            except Exception as exc:  # unexpected page/tool error
                if len(self.steps) == receipts_before:
                    self._record(
                        action, "failed",
                        detail=(
                            f"step {i} (harness_error): "
                            f"{type(exc).__name__}: {str(exc)[:140]}"
                        )[:200],
                    )
                result["status"] = "inconclusive"
                result["reason"] = "harness_error"
                result["error"] = str(exc)[:300]
                # A Playwright timeout is the common case here and it arrives as
                # a bare TimeoutError with a call log, so it needs the same
                # diagnosis a refusal would get.
                if action in _DIAGNOSABLE_ACTIONS:
                    failure_cause = await self._diagnose(
                        step, SessionRefused("page_error", str(exc)[:200]),
                    )
                    if failure_cause:
                        result["failure_cause"] = failure_cause
                        if failure_cause.get("screenshot_base64"):
                            result["failure_screenshot_bytes"] = len(
                                failure_cause.pop("screenshot_base64"))
                failed += 1

            if network_idle and result["status"] == "passed":
                await self._wait_network_quiet(timeout_ms=wait_network_idle_ms)

            # Console messages emitted while this step ran, with their source.
            end = getattr(self.page, "end_step", None)
            if callable(end):
                try:
                    owned = end() or []
                except Exception:
                    log.debug("end_step failed", exc_info=True)
                    owned = []
                if owned:
                    result["console"] = owned[:10]

            # Cause attribution: what did this step change / emit?
            cause = self._attribute(before_elements, before_tel)
            if cause:
                result["cause"] = cause
            result["ms"] = int((time.time() - t0) * 1000)
            results.append(result)
            if result["status"] != "passed" and stop_on_failure:
                break

        telemetry = self._drain_telemetry()
        state = await self._safe_state()
        report = {
            "ok": failed == 0,
            "status": classify_flow_status(results),
            "passed": passed,
            "failed": failed,
            "total": len(results),
            "steps": results,
            "evaluated": evaluated,
            "screenshots": screenshots,
            "console_errors": telemetry.get("console_errors", []),
            "console_warnings": telemetry.get("console_warnings", []),
            "failed_requests": telemetry.get("failed_requests", []),
            "bad_responses": telemetry.get("bad_responses", []),
            "dialogs": telemetry.get("dialogs", []),
            "final_url": state.get("url", self.last_url),
            "title": state.get("title", ""),
            "duration_ms": int((time.time() - started) * 1000),
        }
        if network:
            report["network"] = network_info
        if determinism:
            report["determinism"] = determinism
        if coverage:
            try:
                coverage_info = await self._call_optional("stop_coverage") or {}
            except SessionRefused as exc:
                coverage_info = {"supported": False, "reason": exc.detail or "unsupported"}
        if coverage_info:
            report["coverage"] = coverage_info
        report["network_policy"] = (
            self.network_policy.report() if self.network_policy is not None
            else {"enforced": False, "reason": "adapter_without_request_policy"}
        )
        report["diagnostics"] = summarize_flow_diagnostics(results, telemetry)
        # A worker that threw takes an in-browser computation with it while the
        # page still looks correct, so its failures are part of the report.
        worker_errors = None
        probe = getattr(self.page, "worker_errors", None)
        if callable(probe):
            try:
                worker_errors = probe()
            except Exception:
                log.debug("worker_errors probe failed", exc_info=True)
        if worker_errors:
            report["worker_errors"] = worker_errors
        if resolve_sources:
            report["console_errors_source"] = await self._resolve_sources(
                telemetry.get("console_errors_detail") or [],
            )
        report["uses_evaluate"] = any(
            (s.get("action") or "").lower() == "evaluate" for s in normalized
        )
        report["tokens_estimate"] = estimate_tokens(report)
        # The answer to "is this actually cheaper?": the same script driven as
        # MCP primitives costs one call per action plus a fresh page state
        # after every mutation that moves the DOM.
        primitive = estimate_primitive_cost(
            normalized,
            elements=len(self.catalog) or int(state.get("count") or 0),
            text_chars=len(str(state.get("text") or "")),
        )
        report["savings"] = {
            "steps": len(normalized),
            "flow_calls": 1,
            "primitive_calls": primitive["calls"],
            "calls_avoided": max(0, primitive["calls"] - 1),
            "flow_tokens": report["tokens_estimate"],
            "primitive_tokens": primitive["tokens"],
            "saved_tokens": max(0, primitive["tokens"] - report["tokens_estimate"]),
        }
        record_flow_savings(report["savings"])
        self._record(
            "run_flow", "ok" if report["ok"] else "failed",
            detail=f"{passed}/{len(results)} steps passed",
        )
        return report

    def _telemetry_counts(self) -> dict:
        t = self._peek_telemetry()
        return {
            "console_errors": len(t.get("console_errors") or []),
            "failed_requests": len(t.get("failed_requests") or []),
            "bad_responses": len(t.get("bad_responses") or []),
            "dialogs": len(t.get("dialogs") or []),
        }

    def _attribute(self, before_elements: list[dict], before_tel: dict) -> dict:
        """Summarise the telemetry + DOM changes a step caused."""
        cause: dict = {}
        tel = self._peek_telemetry()
        new_errors = (tel.get("console_errors") or [])[before_tel["console_errors"]:]
        new_failed = (tel.get("failed_requests") or [])[before_tel["failed_requests"]:]
        new_bad = (tel.get("bad_responses") or [])[before_tel["bad_responses"]:]
        new_dialogs = (tel.get("dialogs") or [])[before_tel.get("dialogs", 0):]
        if new_errors:
            cause["console_errors"] = [e[:160] for e in new_errors[:3]]
        if new_failed:
            cause["failed_requests"] = new_failed[:3]
        if new_bad:
            cause["bad_responses"] = new_bad[:3]
        if new_dialogs:
            cause["dialogs"] = [
                f"{d.get('type')}:{d.get('message', '')[:60]}"
                f"{'(accepted)' if d.get('accepted') else '(dismissed)'}"
                for d in new_dialogs[:3]
            ]
        dom = diff_elements(before_elements, list(self.catalog.values()))
        dom_small = {k: dom[k] for k in ("added", "removed", "changed") if dom.get(k)}
        if dom_small:
            dom_small["added_names"] = dom["added_names"]
            dom_small["removed_names"] = dom["removed_names"]
            cause["dom"] = dom_small
        return cause

    async def _resolve_sources(self, detail: list[dict]) -> list[dict]:
        """Map console-error locations through the page's source maps."""
        out: list[dict] = []
        for item in detail:
            location = item.get("location") or {}
            resolved = None
            url = location.get("url") or ""
            if url.startswith(("http://", "https://")):
                data = await self._get_source_map(url)
                if data is not None:
                    try:
                        resolved = data.lookup(
                            int(location.get("lineNumber", 0)) + 1,
                            int(location.get("columnNumber", 0)),
                        )
                    except Exception:
                        resolved = None
            entry = {"text": item.get("text", "")[:200], "location": location}
            if resolved:
                entry["source"] = resolved.get("source")
                entry["source_line"] = resolved.get("line")
            out.append(entry)
        return out

    async def _get_source_map(self, script_url: str) -> Optional[SourceMapData]:
        map_url = map_url_for(script_url)
        if map_url in self._source_maps:
            return self._source_maps[map_url]
        data: Optional[SourceMapData] = None
        try:
            raw = await self._call_optional("fetch_text", map_url)
            if raw:
                import json

                data = SourceMapData(json.loads(raw))
        except Exception:
            data = None
        self._source_maps[map_url] = data
        return data

    async def _run_step(self, step: dict, *, approve: bool, observe: bool):
        """Enforce the session mandate once, then dispatch the step."""
        action = str((step or {}).get("action") or "").strip().lower()
        capability = capability_for_action(action)
        token = None
        if capability and not _MANDATE_STEP_ACTIVE.get():
            target_url = ""
            if action in ("navigate", "api", "http", "request"):
                target_url = str(step.get("url") or step.get("value") or "")
            self._enforce_mandate(
                action, capability=capability, url=target_url,
                ref=str(step.get("ref") or ""),
            )
            token = _MANDATE_STEP_ACTIVE.set(True)
        try:
            return await self._run_step_inner(
                step, approve=approve, observe=observe,
            )
        finally:
            if token is not None:
                _MANDATE_STEP_ACTIVE.reset(token)

    async def _run_step_inner(self, step: dict, *, approve: bool, observe: bool):
        action = (step.get("action") or "").strip().lower()
        if not action:
            raise SessionRefused("invalid_step", "step is missing 'action'")
        if action in MUTATING_ACTIONS:
            self._require_agent_control(action)
        timeout = int(step.get("timeout", DEFAULT_STEP_TIMEOUT_MS))

        # A step can answer the dialog *it* raises. Arming has to happen before
        # the dispatch, and the answer is one-shot so it cannot leak downstream.
        if step.get("dialog") and action != "dialog":
            await self.arm_dialog(step["dialog"])

        result = await run_dialog_and_navigation(self, action, step, observe)
        if result is not None:
            return result
        result = await run_interaction(self, action, step, approve, observe)
        if result is not None:
            return result
        result = await run_pointer_step(self, action, step, approve, observe)
        if result is not None:
            return result
        result = await run_api_step(self, action, step, approve)
        if result is not None:
            return result
        result = await run_file_step(self, action, step, approve, observe)
        if result is not None:
            return result

        if action == "evaluate":
            script = step.get("script") or step.get("value") or ""
            if not script.strip():
                raise SessionRefused("invalid_step", "evaluate requires 'script'")
            if self._forbid_evaluate:
                raise SessionRefused(
                    "evaluate_forbidden",
                    "this flow forbids JS-dependent steps (forbid_evaluate)",
                )
            if not approve:
                self._record("evaluate", "blocked", detail="evaluate requires approve=true")
                raise SessionRefused(
                    "approval_required",
                    "evaluate runs arbitrary JS; re-send with approve=true",
                )
            try:
                result = await self._call_optional("eval_js", script)
            except Exception as exc:
                self._record("evaluate", "failed",
                             detail=f"{type(exc).__name__}: {str(exc)[:140]}")
                raise
            if observe:
                await self._read_state()
            # A step may override the session's scrubbing policy. `scrub: false`
            # is how a caller asserts on raw numbers ("max displacement
            # 0.1234") when the session was opened with scrubbing forced on for
            # a public host; `scrub: true` re-masks a local session's output so
            # a page that happens to echo an email does not leak it into the
            # report.
            text = self._scrub_step(str(result if result is not None else ""),
                                    step.get("scrub"))[:MAX_ASSERT_TEXT]
            self._record("evaluate", "ok", detail=f"evaluated {len(text)} char(s)")
            self._capture_step({"action": "evaluate", "script": script[:200]})
            return "evaluated", {"evaluated": text}

        if action in ("wait", "wait_for"):
            await self._run_wait(step, timeout, approve)
            await self._read_state()
            self._record(action, "ok", detail="wait condition satisfied")
            return "waited", {}

        if action == "screenshot":
            b64 = await self._call_optional("screenshot", bool(step.get("full_page", False)))
            self._record("screenshot", "ok", detail=f"captured {len(b64 or '')} char(s)")
            return "screenshot captured", {
                "screenshot_base64": b64,
                "screenshot_bytes": len(b64) * 3 // 4,
            }

        if action == "assert" or action.startswith("assert_"):
            state = await self._read_state()
            # The assertion vocabulary lives in browser_assertions; this class
            # keeps only the plumbing (read state, raise on failure).
            from backend.modules.browser_assertions import evaluate_assert

            passed, message = await evaluate_assert(self, step, state)
            self._record(action, "ok" if passed else "failed",
                         detail=str(message)[:MAX_ASSERT_TEXT])
            if not passed:
                raise SessionRefused("assertion_failed", message)
            return message, {}

        raise SessionRefused("unknown_action", f"unsupported action: {action}")

    @staticmethod
    def _is_adapter_timeout(exc: BaseException) -> bool:
        """True when *exc* is any adapter's "condition not met in time".

        Playwright raises its own ``TimeoutError`` class (a subclass of
        ``playwright.Error``, not the builtin), asyncio's is the builtin on
        3.11+, and scripted test adapters raise the builtin — match on both
        type and class name so all three classify identically.
        """
        return isinstance(exc, TimeoutError) or type(exc).__name__ == "TimeoutError"

    async def _run_wait(self, step: dict, timeout: int, approve: bool = False) -> None:
        # A timed-out wait is a *failed* step (reason wait_timeout), not an
        # inconclusive harness error: the url_contains branch already reported
        # that way, but js/selector/text waits arrived as a bare Playwright
        # TimeoutError and were classified inconclusive. A consumer gating on
        # status == "failed" then silently missed a real miss.
        try:
            await self._run_wait_inner(step, timeout, approve)
        except SessionRefused:
            raise
        except Exception as exc:
            if self._is_adapter_timeout(exc):
                raise SessionRefused(
                    "wait_timeout",
                    f"wait condition not met within {timeout}ms: "
                    f"{str(exc)[:200]}",
                ) from exc
            raise

    async def _run_wait_inner(self, step: dict, timeout: int, approve: bool = False) -> None:
        if step.get("js"):
            # A JS predicate is the escape hatch for "wait until the app is
            # actually ready" (a flag, a promise, a component state) — but it
            # runs script, so it carries evaluate's approval gate.
            if not approve:
                raise SessionRefused(
                    "approval_required",
                    "wait with a 'js' predicate runs script on the page; "
                    "re-send with approve=true",
                )
            await self._call_optional("wait_for_function", str(step["js"]), timeout)
            return
        if step.get("selector"):
            if _wants_visible(step):
                # Default changed: waiting for a selector to *exist* matched
                # nodes that were laid out but not shown, so a flow could resume
                # on a page whose visible content was still rendering. Only
                # `visible: false` opts back into existence. An adapter without
                # the visible-aware variant falls back to the loose check rather
                # than failing the step.
                await self._wait_optional_visible(
                    "wait_for_visible_selector", "wait_for_selector",
                    step["selector"], timeout,
                )
                return
            await self._call_optional("wait_for_selector", step["selector"], timeout)
            return
        if step.get("text"):
            if _wants_visible(step):
                await self._wait_optional_visible(
                    "wait_for_visible_text", "wait_for_text",
                    str(step["text"]), timeout,
                )
                return
            await self._call_optional("wait_for_text", step["text"], timeout)
            return
        if step.get("url_contains"):
            deadline = time.time() + timeout / 1000
            while time.time() < deadline:
                if step["url_contains"] in await self.page.current_url():
                    return
                await asyncio.sleep(0.1)
            raise SessionRefused(
                "wait_timeout",
                f"url never contained {step['url_contains']!r} "
                f"(now: {self.last_url or 'unknown'})",
            )
        if step.get("network_idle") or step.get("networkidle"):
            # The explicit "the app has stopped fetching" wait. Distinct from
            # the implicit per-step settle: a dev server streaming lazy chunks
            # keeps the request count climbing, so the next step would read a
            # half-rendered page.
            await self._wait_network_quiet(
                quiet_ms=int(step.get("quiet_ms", 600) or 600), timeout_ms=timeout,
            )
            return
        # No condition at all: still worth waiting for the page to go quiet, so
        # a bare "wait" behaves like the settle a caller expects rather than a
        # fixed sleep that races a lazy chunk.
        await self._wait_network_quiet(
            quiet_ms=int(step.get("quiet_ms", 600) or 600), timeout_ms=timeout,
        )

    async def _wait_optional_visible(self, visible_call: str, loose_call: str,
                                     target: str, timeout: int) -> None:
        """Prefer a visibility-aware wait; fall back if the adapter lacks one.

        A stricter default must not become a hard dependency: an adapter that
        only implements the loose wait should keep working (looser), rather than
        refuse the step outright.
        """
        try:
            await self._call_optional(visible_call, target, timeout)
        except SessionRefused as refusal:
            if refusal.reason != "unsupported_action":
                raise
            await self._call_optional(loose_call, target, timeout)

    async def _diagnose(self, step: dict, refusal: SessionRefused) -> dict:
        """Explain a failed interaction in the terms of the DOM.

        A Playwright call log tells you it waited for a locator. That is not the
        question anyone actually has when a flow goes red at 3am: *did the
        element exist, was it on screen, was something covering it, is it
        disabled?* A button at y=855 on an 844px-tall viewport is invisible and
        unclickable -- "waiting for locator" says nothing about that.

        Every probe is individually optional: diagnosis must never turn a clean
        failure into a different error, and must work on adapters that do not
        implement the probes.
        """
        out: dict = {}
        selector = (step.get("selector") or "").strip()
        if not selector:
            return out

        async def probe(name: str, *args, **kwargs):
            try:
                value = await self._call_optional(name, *args, **kwargs)
            except SessionRefused:
                return None
            except Exception:
                log.debug("diagnostic probe %s failed", name, exc_info=True)
                return None
            return value

        report = await probe("describe_selector", selector)
        if isinstance(report, dict) and report:
            out.update(report)
        else:
            # No rich probe: fall back to the cheap ones so the report is not
            # simply empty. ``None`` means "this adapter cannot answer" and is
            # kept distinct from a real falsy answer.
            found = await probe("count_selector", selector)
            visible = await probe("is_visible_selector", selector)
            out["found"] = None if found is None else int(found) > 0
            out["visible"] = visible
            out["probes_available"] = found is not None or visible is not None
        out["selector"] = selector
        out["refused_reason"] = refusal.reason

        # Three selector spellings the caller could use instead, ranked by how
        # likely they are to resolve. Cheap to compute and directly actionable.
        suggestions = await probe("suggest_selectors", selector)
        if suggestions:
            out["suggestions"] = suggestions

        try:
            shot = await self._call_optional("screenshot", False)
        except SessionRefused:
            shot = None
        except Exception:
            log.debug("failure screenshot failed", exc_info=True)
            shot = None
        if shot:
            out["screenshot_base64"] = shot
        return out

    async def capture_screenshot(self, full_page: bool = False) -> Optional[str]:
        """Current frame as base64 PNG (live-view / takeover source)."""
        self.touch()
        try:
            return await self._call_optional("screenshot", full_page)
        except SessionRefused:
            return None

    # -- Greenwich: AX-tree / act-by-ref / input / memory sync --------------
    async def focused_ref(self) -> str:
        """Ref of the focused element, or ``""`` when the adapter can't say."""
        try:
            return await self._call_optional("focused_ref") or ""
        except SessionRefused:
            return ""

    def ax_tree_text(self, state: Optional[dict] = None,
                     focused_ref: str = "") -> str:
        """Render the catalog as an LLM-optimised AX tree with integer @refs.

        Numbering must match what ``act_by_ax_ref`` indexes: that method walks
        ``self.catalog``, so ref-less elements are excluded here too — a tree
        that numbered them would hand the model an @N that resolves to a
        different element.

        ``focused_ref`` (optional) marks the element holding DOM focus, so the
        model knows where a keypress will land without guessing.
        """
        elements = (state or {}).get("elements")
        if elements is None:
            elements = list(self.catalog.values())
        else:
            elements = [e for e in elements if e.get("ref")]
        lines = ["[Root: document]"]
        for idx, el in enumerate(elements, 1):
            role = ax_role(el)
            name = (el.get("name") or el.get("value") or "")[:80]
            extra = ""
            if el.get("href"):
                extra = f' href="{str(el.get("href"))[:80]}"'
            if role in _AX_VALUE_ROLES and el.get("value"):
                extra += f' value="{str(el.get("value"))[:60]}"'
            if el.get("disabled"):
                extra += " (disabled)"
            if focused_ref and el.get("ref") == focused_ref:
                extra += " (focused)"
            if el.get("frame"):
                extra += f" [frame:{el.get('frame')}]"
            lines.append(f'  [@{idx}: {role} "{name}"{extra}]')
            el["_ax_ref"] = idx
        return "\n".join(lines)

    async def act_by_ax_ref(self, action: str, ref: int, text: str = "",
                            approve: bool = False, press_enter: bool = False,
                            approval_token: str = "") -> dict:
        """Dispatch click/type by integer AX-tree ref (1-based).

        ``press_enter`` submits the typed element through the same ``act``
        call (one receipt, one approval token), so it cannot bypass the
        signed-approval gate. An adapter without ``press`` reports
        ``press_enter: "unsupported"`` rather than pretending it fired.
        """
        try:
            idx = int(ref)
        except (TypeError, ValueError):
            raise SessionRefused("unknown_ref", f"ref must be an integer, got {ref!r}")
        elements = list(self.catalog.values())
        if idx < 1 or idx > len(elements):
            raise SessionRefused("unknown_ref", f"@{idx} out of range (1..{len(elements)}) — snapshot again")
        catalog_ref = elements[idx - 1].get("ref")
        extra = {"press_enter": True} if (action == "type" and press_enter) else {}
        return await self.act(
            action, catalog_ref, text=text, approve=approve,
            approval_token=approval_token, **extra,
        )

    async def send_input(self, kind: str, x: float = 0, y: float = 0,
                         delta_x: float = 0, delta_y: float = 0,
                         key: str = "", text: str = "") -> dict:
        """Coordinate-based input passthrough (SwiftUI live viewport)."""
        self.touch()
        kind_l = (kind or "").lower()
        input_cap = None
        if kind_l in ("type", "keydown", "keypress", "press"):
            input_cap = "type"
        elif kind_l == "click":
            input_cap = "click"
        if input_cap:
            try:
                self._enforce_mandate(
                    f"input:{kind_l}", capability=input_cap, url=self.last_url,
                )
            except SessionRefused as refusal:
                self._record(
                    "input", "blocked",
                    detail=(
                        f"{kind_l}: {refusal.detail or refusal.reason}"
                    )[:200],
                )
                raise
        if (
            signed_approvals_required()
            and not self.human_takeover
            and kind_l in ("click", "type", "keydown", "keypress", "press")
        ):
            reason = (
                "coordinate input requires an active human takeover in "
                "signed-approval mode"
            )
            self._record("input", "blocked", detail=f"{kind_l}: {reason}")
            raise SessionRefused("approval_required", reason)
        send = getattr(self.page, "send_input", None)
        if callable(send):
            try:
                result = await send(
                    kind, x=x, y=y, delta_x=delta_x, delta_y=delta_y,
                    key=key, text=text,
                )
                ok = bool((result or {}).get("ok", True)) if isinstance(result, dict) else True
                detail = f"{kind_l} at ({x:g},{y:g})"
                if key:
                    detail += f" key={key[:20]}"
                if text:
                    detail += f" chars={len(text)}"
                self._record("input", "ok" if ok else "failed", detail=detail)
                return result
            except Exception as e:
                self._record(
                    "input", "failed",
                    detail=f"{kind_l}: {type(e).__name__}: {str(e)[:120]}",
                )
                return {"ok": False, "error": str(e)[:200]}
        # Fake pages in tests have no mouse: emulate click/type via catalog.
        if kind_l == "click":
            await self._read_state()
            best = None
            for el in self.catalog.values():
                best = el
                break
            if best is None:
                return {"ok": False, "error": "no elements to click"}
            await self.act("click", best.get("ref", ""), approve=True)
            return {"ok": True, "type": "click", "x": x, "y": y}
        return {"ok": True, "type": kind_l, "x": x, "y": y, "emulated": True}

    async def capture_frame(self, quality: int = 80) -> Optional[str]:
        """One screencast frame as base64 JPEG (CDP captureScreenshot)."""
        self.touch()
        shot = getattr(self.page, "screencast_jpeg", None)
        if callable(shot):
            try:
                frame = await shot(quality=int(quality or 80))
                if frame:
                    return frame
            except Exception:
                log.debug("ignored failure", exc_info=True)
        return await self.capture_screenshot()

    async def start_screencast(self, on_frame, quality: int = 70,
                               every_nth_frame: int = 1) -> bool:
        """Begin a pushed ``Page.startScreencast`` stream (spec §2).

        ``on_frame`` is called with each base64 JPEG. False means the adapter
        cannot push frames (no CDP / fake page) and the caller should poll
        :meth:`capture_frame` instead.
        """
        self.touch()
        try:
            return bool(await self._call_optional(
                "start_screencast", on_frame,
                quality=int(quality or 70), every_nth_frame=int(every_nth_frame or 1),
            ))
        except SessionRefused:
            return False
        except Exception:
            log.debug("start_screencast failed", exc_info=True)
            return False

    async def stop_screencast(self) -> None:
        """Tear the pushed stream down (best effort, never raises)."""
        try:
            await self._call_optional("stop_screencast")
        except Exception:
            log.debug("stop_screencast failed", exc_info=True)

    async def sync_to_greenwich(self, title: str = "", clean_markdown: str = "",
                                url: str = "", citations: Optional[list] = None) -> dict:
        """Ingest this session's artifact into the Greenwich Memory Bridge.

        Endpoint resolution (spec path, then the deployed trajectory path) and
        the payload shape live in :mod:`backend.modules.greenwich_bridge`.
        """
        from backend.modules.greenwich_bridge import ingest_memory

        return await ingest_memory(
            title=title,
            clean_markdown=clean_markdown,
            url=url or self.last_url,
            citations=citations,
            metadata={"session_id": self.id,
                      "audit_score": self.greenwich_audit_score},
        )

    # -- action recording ----------------------------------------------------

    def start_recording(self) -> dict:
        self.recording = True
        self.recorded_steps = []
        return {"recording": True, "steps": 0}

    def stop_recording(self) -> dict:
        self.recording = False
        return {"recording": False, "steps": self.recorded_steps,
                "count": len(self.recorded_steps)}

    def _capture_step(self, step: dict) -> None:
        if self.recording:
            self.recorded_steps.append(step)

    async def _wait_network_quiet(self, quiet_ms: int = 600,
                                  timeout_ms: int = 15000) -> None:
        """Wait until the resource count stops changing for ``quiet_ms``.

        This is the hot-reload settle: a dev server injecting HMR modules
        keeps adding resources; waiting for quiet avoids reading a
        half-rebuilt page.
        """
        deadline = time.time() + timeout_ms / 1000
        last = -1
        stable_since = time.time()
        while time.time() < deadline:
            try:
                count = await self._call_optional("resource_count")
            except SessionRefused:
                return
            if count != last:
                last = count
                stable_since = time.time()
            elif (time.time() - stable_since) * 1000 >= quiet_ms:
                return
            await asyncio.sleep(0.1)

    def receipts(self) -> dict:
        """Full append-only receipt chain from genesis plus verification verdict."""
        steps = [s.to_dict() for s in self.steps]
        chain = verify_receipt_chain(steps)
        return {
            "session_id": self.id,
            "steps": steps,
            "count": len(steps),
            "merkle_root": chain["merkle_root"],
            "chain_head": chain["chain_head"],
            "chain_genesis": chain["genesis_hash"],
            "chain_valid": bool(chain["valid"]),
            "verified_from_genesis": bool(
                chain["valid"] and chain["checked"] == len(steps)
            ),
            "allow_domains": self.allow_domains,
            "human_takeover": self.human_takeover,
        }


# ---------------------------------------------------------------------------
# Service (session lifecycle)


# ---------------------------------------------------------------------------
# Service (session lifecycle)
# ---------------------------------------------------------------------------

# The session registry lives in browser_agent_service, which needs
# BrowserAgentSession from here — so it cannot be imported at module level.
# PEP 562 module __getattr__ resolves it on first use instead, which keeps
# `from backend.modules.browser_agent import BrowserAgentService` (used by the
# routes, the flow monitor, qa_cases and the tests) working without a cycle.
_LAZY_FROM_SERVICE = frozenset({
    "BrowserAgentService",
    "get_browser_agent_service",
    "reset_browser_agent_service",
})


def __getattr__(name: str):
    """Resolve the session-registry names from browser_agent_service."""
    if name in _LAZY_FROM_SERVICE:
        from backend.modules import browser_agent_service
        return getattr(browser_agent_service, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
