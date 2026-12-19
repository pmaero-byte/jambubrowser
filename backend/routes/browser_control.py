"""Browser governance routes: receipts webhook queue and team mandates.

Extracted from ``browser_sessions.py`` to keep that module under the
code-health file-length threshold.
"""
from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

webhook_router = APIRouter(
    prefix="/browser/receipts/webhook", tags=["browser-receipts"],
)
worm_router = APIRouter(
    prefix="/browser/receipts/worm", tags=["browser-receipts"],
)
mandates_router = APIRouter(prefix="/browser/mandates", tags=["browser-mandates"])


def _is_admin_request(request: Request) -> bool:
    """True only when JAMBU_ADMIN_API_KEY is set and the header matches."""
    import hmac
    import os

    admin_key = (os.environ.get("JAMBU_ADMIN_API_KEY") or "").strip()
    presented = request.headers.get("x-admin-api-key", "")
    return bool(admin_key) and bool(presented) and hmac.compare_digest(
        presented, admin_key,
    )


def _raw_actor(request: Request) -> str:
    return (request.headers.get("x-jambu-actor") or "").strip().lower()


def _raw_actor_token(request: Request) -> str:
    return (request.headers.get("x-jambu-actor-token") or "").strip()


def _resolve_request_actor(request: Request) -> Optional[str]:
    """Resolve signed token (default) or asserted actor header."""
    from backend.core.mandate_actor_auth import ActorAuthError, resolve_actor

    try:
        return resolve_actor(
            actor=_raw_actor(request), actor_token=_raw_actor_token(request),
        )
    except ActorAuthError as exc:
        raise HTTPException(
            status_code=401,
            detail={"reason": exc.reason, "message": exc.message},
        )


def _require_admin_key(request: Request) -> None:
    """Fail-closed operator auth for mandate creation."""
    import os

    admin_key = (os.environ.get("JAMBU_ADMIN_API_KEY") or "").strip()
    if not admin_key:
        raise HTTPException(
            status_code=403,
            detail=(
                "operator admin actions are disabled: set JAMBU_ADMIN_API_KEY "
                "and send it in the X-Admin-Api-Key header"
            ),
        )
    if not _is_admin_request(request):
        raise HTTPException(status_code=403, detail="invalid admin key")


def _authorize_mandate_action(request: Request, mandate_id: int, permission: str) -> str:
    """Admin key break-glass or signed/asserted actor role with *permission*."""
    if _is_admin_request(request):
        try:
            actor = _resolve_request_actor(request) or ""
        except HTTPException:
            actor = ""
        return actor or "admin"
    actor = _resolve_request_actor(request)
    if not actor:
        raise HTTPException(
            status_code=403,
            detail={
                "reason": "mandate_rbac_required",
                "message": "send X-Admin-Api-Key or a mandate actor credential",
            },
        )
    from backend.core.browser_mandates import MandateError, check_mandate_permission

    try:
        check_mandate_permission(mandate_id, actor, permission)
    except MandateError as exc:
        raise HTTPException(
            status_code=404 if exc.reason == "mandate_not_found" else 403,
            detail={"reason": exc.reason, "message": exc.message},
        )
    return actor


@webhook_router.get("/status")
async def receipts_webhook_status():
    """Webhook configuration state (no secrets), retry policy and queue counts."""
    from backend.core.receipts_webhook import (
        WebhookConfigError,
        webhook_attempt_stats,
        webhook_config,
        webhook_queue_stats,
        webhook_retry_policy,
    )

    configured = False
    error = None
    try:
        configured = webhook_config() is not None
    except WebhookConfigError as exc:
        error = str(exc)
    return {
        "configured": configured,
        "error": error,
        "policy": webhook_retry_policy(),
        "queue": webhook_queue_stats(),
        "attempts": webhook_attempt_stats(),
    }


@webhook_router.get("/jobs")
async def list_receipt_webhook_jobs(
    status: str = "", limit: int = 100, archive_id: Optional[int] = None,
):
    """List durable webhook retry/dead-letter jobs newest-first."""
    from backend.core.receipts_webhook import (
        JOB_STATUSES,
        list_webhook_jobs,
        webhook_queue_stats,
    )

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be 1..200")
    status_l = (status or "").strip().lower()
    if status_l and status_l not in JOB_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"status must be one of {', '.join(JOB_STATUSES)}",
        )
    jobs = list_webhook_jobs(
        status=status_l, limit=limit, archive_id=archive_id,
    )
    return {"jobs": jobs, "count": len(jobs), "queue": webhook_queue_stats()}


@webhook_router.post("/jobs/{job_id}/retry")
async def retry_receipt_webhook_job(job_id: int):
    """Reset one webhook job (including dead-letter) and attempt it now."""
    from backend.core.receipts_webhook import (
        WebhookConfigError,
        get_webhook_job,
        push_archive_webhook,
        reset_webhook_job,
        webhook_config,
    )

    job = get_webhook_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="webhook job not found")
    try:
        config = webhook_config()
    except WebhookConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if config is None:
        raise HTTPException(
            status_code=409,
            detail={"reason": "webhook_not_configured",
                    "message": "JAMBU_RECEIPTS_WEBHOOK_URL is not configured"},
        )
    reset = reset_webhook_job(job_id)
    if reset is None:
        raise HTTPException(status_code=404, detail="webhook job not found")
    try:
        result = await push_archive_webhook(int(reset["archive_id"]), force=True)
    except LookupError:
        raise HTTPException(status_code=404, detail="receipt archive not found")
    except WebhookConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if result.get("skipped"):
        raise HTTPException(
            status_code=409,
            detail={"reason": "webhook_not_configured",
                    "message": result.get("reason")},
        )
    if not result.get("delivered"):
        raise HTTPException(
            status_code=502,
            detail={
                "reason": "webhook_failed", "error": result.get("error"),
                "http_status": result.get("http_status"),
                "archive_id": reset["archive_id"], "job_id": job_id,
            },
        )
    result["job"] = get_webhook_job(job_id)
    return result


@webhook_router.delete("/jobs/{job_id}")
async def delete_receipt_webhook_job(job_id: int):
    """Delete one webhook retry/dead-letter job row."""
    from backend.core.receipts_webhook import delete_webhook_job

    if not delete_webhook_job(job_id):
        raise HTTPException(status_code=404, detail="webhook job not found")
    return {"deleted": True, "job_id": job_id}


@webhook_router.get("/attempts")
async def list_receipt_webhook_attempts(
    archive_id: Optional[int] = None, job_id: Optional[int] = None,
    status: str = "", limit: int = 100,
):
    """List per-attempt webhook delivery audit rows newest-first."""
    from backend.core.receipts_webhook import (
        ATTEMPT_STATUSES,
        list_webhook_attempts,
        webhook_attempt_stats,
    )

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be 1..200")
    status_l = (status or "").strip().lower()
    if status_l and status_l not in ATTEMPT_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"status must be one of {', '.join(ATTEMPT_STATUSES)}",
        )
    rows = list_webhook_attempts(
        archive_id=archive_id, job_id=job_id, status=status_l, limit=limit,
    )
    return {
        "attempts": rows,
        "count": len(rows),
        "stats": webhook_attempt_stats(),
    }


@webhook_router.post("/process")
async def process_receipt_webhook_jobs(
    limit: int = 20, worker_id: str = "", lease_seconds: Optional[float] = None,
):
    """Drain currently-due webhook retry jobs immediately (ops/test hook)."""
    from backend.core.receipts_webhook import process_due_webhook_jobs

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be 1..200")
    if lease_seconds is not None and (lease_seconds < 1 or lease_seconds > 3600):
        raise HTTPException(status_code=422, detail="lease_seconds must be 1..3600")
    summary = await process_due_webhook_jobs(
        limit=limit, worker_id=(worker_id.strip() or None),
        lease_seconds=lease_seconds,
    )
    if summary.get("config_error"):
        raise HTTPException(status_code=503, detail=summary["config_error"])
    return summary


@worm_router.get("/status")
async def receipts_worm_status():
    """WORM ledger enablement, integrity counts and configured directory."""
    from backend.core.receipts_worm import worm_status

    return worm_status()


@worm_router.get("/records")
async def list_receipts_worm_records(
    record_type: str = "", limit: int = 100, verify: bool = True,
):
    """List immutable WORM archive/attempt records (metadata + verification)."""
    from backend.core.receipts_worm import WormError, list_worm_records, worm_backend

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be 1..200")
    kind = (record_type or "").strip().lower()
    if kind and kind not in ("archive", "webhook_attempt"):
        raise HTTPException(
            status_code=422,
            detail="record_type must be 'archive' or 'webhook_attempt'",
        )
    try:
        enabled = worm_backend() is not None
        rows = list_worm_records(kind, limit=limit, verify=verify)
    except WormError as exc:
        raise HTTPException(
            status_code=503,
            detail={"reason": "worm_unavailable", "message": str(exc)},
        )
    return {
        "records": rows,
        "count": len(rows),
        "enabled": enabled,
    }


@worm_router.post("/archives/{archive_id}")
async def seal_receipt_archive_worm(archive_id: int):
    """Write (or idempotently re-verify) one archived snapshot to WORM."""
    from backend.core.receipts_archive import get_receipt_archive
    from backend.core.receipts_worm import (
        WormError,
        worm_backend,
        worm_status,
        write_archive_record,
    )

    try:
        backend = worm_backend()
    except WormError as exc:
        raise HTTPException(
            status_code=503,
            detail={"reason": "worm_unavailable", "message": str(exc)},
        )
    if backend is None:
        raise HTTPException(
            status_code=409,
            detail={"reason": "worm_not_configured",
                    "message": "no receipt WORM backend is configured"},
        )
    archive = get_receipt_archive(archive_id)
    if archive is None:
        raise HTTPException(status_code=404, detail="receipt archive not found")
    try:
        record = write_archive_record(archive)
    except WormError as exc:
        raise HTTPException(
            status_code=503,
            detail={"reason": "worm_write_failed", "message": str(exc)},
        )
    return {"record": record, "status": worm_status()}


class MandateMemberInput(BaseModel):
    """One member role to seed/manage on a mandate."""

    email: str
    role: str = "operator"


class ActorTokenRequest(BaseModel):
    """Mint a signed actor token for mandate RBAC (admin key required)."""

    email: str
    ttl_seconds: Optional[int] = None


class ActorKeyRequest(BaseModel):
    """Provision a persistent per-user Ed25519 actor key (admin key required)."""

    email: str
    kid: Optional[str] = None


class MandateCreateRequest(BaseModel):
    """Create a capability-scoped team mandate (admin key required)."""

    name: str
    origins: list[str]
    capabilities: list[str] = ["navigate", "click", "type"]
    team_id: Optional[int] = None
    max_actions: int = 25
    require_approval: bool = True
    expires_at: Optional[float] = None
    ttl_seconds: Optional[int] = None
    note: str = ""
    created_by: str = "operator"
    members: list[MandateMemberInput] = []


@mandates_router.get("/actor-auth/status")
async def mandate_actor_auth_status():
    """Report actor-auth mode, secret readiness and token header (no secret)."""
    from backend.core.mandate_actor_auth import actor_auth_status

    return actor_auth_status()


@mandates_router.post("/actor-tokens")
async def issue_mandate_actor_token(req: ActorTokenRequest, request: Request):
    """Mint a short-lived signed actor token (admin-key protected)."""
    from backend.core.mandate_actor_auth import (
        MAX_ACTOR_TTL,
        ActorAuthError,
        issue_actor_token_for_mode,
    )

    _require_admin_key(request)
    if req.ttl_seconds is not None and (
        req.ttl_seconds < 1 or req.ttl_seconds > MAX_ACTOR_TTL
    ):
        raise HTTPException(
            status_code=422,
            detail=f"ttl_seconds must be 1..{MAX_ACTOR_TTL}",
        )
    try:
        return issue_actor_token_for_mode(
            req.email, ttl_seconds=req.ttl_seconds,
        )
    except ActorAuthError as exc:
        status = (
            422 if exc.reason in ("mandate_actor_invalid", "mandate_actor_key_not_found")
            else 503
        )
        raise HTTPException(
            status_code=status,
            detail={"reason": exc.reason, "message": exc.message},
        )


@mandates_router.post("/actor-keys")
async def provision_mandate_actor_key(req: ActorKeyRequest, request: Request):
    """Create/persist a per-user Ed25519 key in JAMBU_MANDATE_ACTOR_KEYS_FILE."""
    from backend.core.mandate_actor_auth import (
        ActorAuthError,
        actor_auth_mode,
        provision_ed25519_actor_key,
    )

    _require_admin_key(request)
    if actor_auth_mode() != "ed25519":
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "mandate_actor_mode_mismatch",
                "message": "actor-auth mode must be ed25519 to provision Ed25519 keys",
            },
        )
    try:
        return provision_ed25519_actor_key(req.email, kid=req.kid)
    except ActorAuthError as exc:
        status = 422 if exc.reason == "mandate_actor_invalid" else 503
        raise HTTPException(
            status_code=status,
            detail={"reason": exc.reason, "message": exc.message},
        )


@mandates_router.get("")
async def list_browser_mandates(
    team_id: Optional[int] = None, include_revoked: bool = False,
    limit: int = 100,
):
    """List capability-scoped browser mandates (newest first)."""
    from backend.core import browser_mandates as bm

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be 1..200")
    rows = bm.list_mandates(
        team_id=team_id, include_revoked=include_revoked, limit=limit,
    )
    for row in rows:
        row["member_count"] = len(bm.list_mandate_members(row["id"]))
    return {"mandates": rows, "count": len(rows)}


@mandates_router.post("")
async def create_browser_mandate(req: MandateCreateRequest, request: Request):
    """Create a team mandate (admin-key protected, validates origins/caps)."""
    from backend.core import browser_mandates as bm

    _require_admin_key(request)
    expires_at = req.expires_at
    if req.ttl_seconds is not None:
        if req.ttl_seconds < 1 or req.ttl_seconds > 365 * 86400:
            raise HTTPException(
                status_code=422,
                detail="ttl_seconds must be between 1 and 31536000",
            )
        expires_at = time.time() + req.ttl_seconds
    try:
        return bm.create_mandate(
            req.name, req.origins, req.capabilities,
            team_id=req.team_id, created_by=req.created_by,
            max_actions=req.max_actions,
            require_approval=req.require_approval,
            expires_at=expires_at, note=req.note,
            members=req.members,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@mandates_router.get("/{mandate_id}")
async def get_browser_mandate(mandate_id: int):
    """Fetch one mandate with live status/budget counters."""
    from backend.core import browser_mandates as bm

    mandate = bm.get_mandate(mandate_id)
    if mandate is None:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    mandate["members"] = bm.list_mandate_members(mandate_id)
    return mandate


@mandates_router.post("/{mandate_id}/revoke")
async def revoke_browser_mandate(mandate_id: int, request: Request):
    """Revoke a mandate (admin key or member role with ``revoke``)."""
    from backend.core import browser_mandates as bm

    if bm.get_mandate(mandate_id) is None:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    _authorize_mandate_action(request, mandate_id, "revoke")
    mandate = bm.revoke_mandate(mandate_id)
    if mandate is None:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    return mandate


@mandates_router.get("/{mandate_id}/members")
async def list_browser_mandate_members(mandate_id: int):
    """List per-member RBAC roles for one mandate."""
    from backend.core import browser_mandates as bm

    if bm.get_mandate(mandate_id) is None:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    members = bm.list_mandate_members(mandate_id)
    return {
        "mandate_id": mandate_id,
        "members": members,
        "count": len(members),
        "legacy_open": len(members) == 0,
        "roles": {
            role: sorted(bm.ROLE_PERMISSIONS[role])
            for role in bm.MANDATE_ROLES
        },
    }


@mandates_router.post("/{mandate_id}/members")
async def add_browser_mandate_member(
    mandate_id: int, req: MandateMemberInput, request: Request,
):
    """Add/update a mandate member (admin key or ``manage`` role)."""
    from backend.core import browser_mandates as bm

    if bm.get_mandate(mandate_id) is None:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    actor = _authorize_mandate_action(request, mandate_id, "manage")
    try:
        member = bm.add_mandate_member(
            mandate_id, req.email, req.role, added_by=actor,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    except ValueError as exc:
        status = 409 if str(exc).startswith("mandate must keep") else 422
        raise HTTPException(status_code=status, detail=str(exc))
    return {"mandate_id": mandate_id, "member": member}


@mandates_router.delete("/{mandate_id}/members/{email}")
async def remove_browser_mandate_member(
    mandate_id: int, email: str, request: Request,
):
    """Remove one mandate member (admin key or ``manage`` role)."""
    from backend.core import browser_mandates as bm

    if bm.get_mandate(mandate_id) is None:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    _authorize_mandate_action(request, mandate_id, "manage")
    try:
        removed = bm.remove_mandate_member(mandate_id, email)
    except ValueError as exc:
        status = 409 if str(exc).startswith("cannot remove the last owner") else 422
        raise HTTPException(status_code=status, detail=str(exc))
    if not removed:
        raise HTTPException(status_code=404, detail="mandate member not found")
    return {"removed": True, "mandate_id": mandate_id, "email": email.lower()}
