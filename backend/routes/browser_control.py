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
mandates_router = APIRouter(prefix="/browser/mandates", tags=["browser-mandates"])


def _require_admin_key(request: Request) -> None:
    """Fail-closed operator auth for mandate create/revoke."""
    import hmac
    import os

    admin_key = (os.environ.get("JAMBU_ADMIN_API_KEY") or "").strip()
    presented = request.headers.get("x-admin-api-key", "")
    if not admin_key:
        raise HTTPException(
            status_code=403,
            detail=(
                "operator admin actions are disabled: set JAMBU_ADMIN_API_KEY "
                "and send it in the X-Admin-Api-Key header"
            ),
        )
    if not presented or not hmac.compare_digest(presented, admin_key):
        raise HTTPException(status_code=403, detail="invalid admin key")


@webhook_router.get("/status")
async def receipts_webhook_status():
    """Webhook configuration state (no secrets), retry policy and queue counts."""
    from backend.core.receipts_webhook import (
        WebhookConfigError,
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


@webhook_router.post("/process")
async def process_receipt_webhook_jobs(limit: int = 20):
    """Drain currently-due webhook retry jobs immediately (ops/test hook)."""
    from backend.core.receipts_webhook import process_due_webhook_jobs

    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be 1..200")
    summary = await process_due_webhook_jobs(limit=limit)
    if summary.get("config_error"):
        raise HTTPException(status_code=503, detail=summary["config_error"])
    return summary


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
    return mandate


@mandates_router.post("/{mandate_id}/revoke")
async def revoke_browser_mandate(mandate_id: int, request: Request):
    """Revoke a mandate immediately (admin-key protected)."""
    from backend.core import browser_mandates as bm

    _require_admin_key(request)
    mandate = bm.revoke_mandate(mandate_id)
    if mandate is None:
        raise HTTPException(status_code=404, detail="browser mandate not found")
    return mandate
