"""Workflow-memory routes: inspect, record, replay and prune flow macros.

Kept in its own router (rather than ``browser_sessions.py``) so the session
routes stay under the code-health file-length threshold.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.modules.browser_agent_errors import SessionRefused

router = APIRouter(prefix="/browser/macros", tags=["browser-macros"])


class ObserveRequest(BaseModel):
    """Record the outcome of a flow observed for an origin + goal."""

    url: str
    goal: str
    steps: list[dict] = Field(default_factory=list)
    inputs: dict = Field(default_factory=dict)
    success: bool = True
    source: str = "planned"


class ReplayRequest(BaseModel):
    """Replay the admitted macro for an origin + goal in a fresh session."""

    url: str
    goal: str
    inputs: dict = Field(default_factory=dict)
    local: bool = False
    network_mode: Optional[str] = None
    approve: bool = False
    stop_on_failure: bool = True
    network: Optional[dict] = None


class OutcomeRequest(BaseModel):
    """Manually record a success/failure against an existing macro."""

    success: bool
    detail: str = ""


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


def _invalid(message: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"reason": "invalid_argument", "message": message},
    )


@router.get("")
async def list_macros(
    origin: str = "",
    status: str = "",
    limit: int = Query(50, ge=1, le=200),
):
    """List stored workflow macros (summaries) with optional filters."""
    from backend.modules.flow_macros import get_flow_macro_library

    try:
        rows = get_flow_macro_library().list(origin=origin, status=status, limit=limit)
    except ValueError as exc:
        raise _invalid(str(exc))
    return {"count": len(rows), "macros": rows}


@router.get("/match")
async def match_macro(url: str, goal: str):
    """Preview which admitted macro would serve an origin + goal."""
    from backend.modules.flow_macros import get_flow_macro_library

    library = get_flow_macro_library()
    try:
        entry = library.match(url, goal)
    except ValueError as exc:
        raise _invalid(str(exc))
    return {
        "matched": entry is not None,
        "macro": library.summary(entry) if entry is not None else None,
    }


@router.get("/{macro_id}")
async def get_macro(macro_id: str):
    """Fetch one macro including its parameterised steps."""
    from backend.modules.flow_macros import get_flow_macro_library

    entry = get_flow_macro_library().get(macro_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="no such macro")
    return entry


@router.delete("/{macro_id}")
async def delete_macro(macro_id: str):
    """Delete a macro."""
    from backend.modules.flow_macros import get_flow_macro_library

    if not get_flow_macro_library().remove(macro_id):
        raise HTTPException(status_code=404, detail="no such macro")
    return {"removed": True, "id": macro_id}


@router.post("/observe")
async def observe_macro(req: ObserveRequest):
    """Record a flow outcome; successful flows become candidate/admitted macros."""
    from backend.modules.flow_macros import get_flow_macro_library

    library = get_flow_macro_library()
    if not req.success:
        try:
            entry = library.record_outcome_for(req.url, req.goal, False)
        except ValueError as exc:
            raise _invalid(str(exc))
        if entry is None:
            return {"recorded": False, "reason": "no_macro"}
        return {"recorded": True, "macro": library.summary(entry)}
    try:
        entry = library.observe(
            req.url, req.goal, req.steps, req.inputs,
            success=True, source=req.source,
        )
    except ValueError as exc:
        raise _invalid(str(exc))
    return {"recorded": True, "macro": library.summary(entry)}


@router.post("/{macro_id}/outcome")
async def record_macro_outcome(macro_id: str, req: OutcomeRequest):
    """Manually record a success/failure outcome for a macro."""
    from backend.modules.flow_macros import get_flow_macro_library

    library = get_flow_macro_library()
    entry = library.record_outcome(macro_id, req.success, req.detail)
    if entry is None:
        raise HTTPException(status_code=404, detail="no such macro")
    return {"recorded": True, "macro": library.summary(entry)}


@router.post("/replay")
async def replay_macro(req: ReplayRequest):
    """Replay the admitted macro for origin+goal; failures are drift evidence.

    Missing placeholders and policy blocks do not count against the macro:
    only a flow that actually executed and failed increments its failure
    streak. A drifted replay sets ``fallback: true`` so the caller can replan
    and record a new version.
    """
    from backend.modules.browser_agent import get_browser_agent_service
    from backend.modules.flow_macros import get_flow_macro_library, render_steps

    library = get_flow_macro_library()
    try:
        macro = library.match(req.url, req.goal)
    except ValueError as exc:
        raise _invalid(str(exc))
    if macro is None:
        return {"matched": False}
    steps, missing = render_steps(macro.get("steps") or [], req.inputs or {})
    if missing:
        return {
            "matched": True,
            "executed": False,
            "missing_inputs": missing,
            "macro": library.summary(macro),
            "fallback": False,
            "drift": False,
        }
    try:
        report = await get_browser_agent_service().run_test(
            url=req.url,
            steps=steps,
            local=req.local,
            approve=req.approve,
            stop_on_failure=req.stop_on_failure,
            network=req.network,
            network_mode=req.network_mode,
        )
    except SessionRefused as refusal:
        raise _refusal_to_http(refusal)
    status = str(
        report.get("status") or ("passed" if report.get("ok") else "failed")
    ).lower()
    ok = bool(report.get("ok")) and status == "passed"
    drift = False
    updated = None
    if ok:
        updated = library.record_outcome(macro["id"], True)
    elif status == "blocked":
        # Approval/domain blocks are policy pauses, not macro drift.
        updated = None
    else:
        drift = True
        updated = library.record_outcome(macro["id"], False)
    current = updated if updated is not None else macro
    return {
        "matched": True,
        "executed": True,
        "ok": ok,
        "status": status,
        "drift": drift,
        "fallback": drift,
        "macro": library.summary(current),
        "report": report,
    }
