"""
Jambubrowser Engine
===================
Application factory — imports route modules and wires up middleware.

Routes have been split into domain modules under backend/routes/.
Shared runtime state lives in backend/engine_runtime.py.
"""

import asyncio
import gc
import logging
import os
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from backend import __version__

from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

# Ensure an event loop exists for this thread.  Python 3.9's asyncio.run()
# destroys the loop when it finishes (set_event_loop(None)), and some
# dependencies (FastAPI / Starlette internals) call get_event_loop() at
# module load time, so if engine.py is imported after asyncio.run() has
# been called — e.g. by a test that ran earlier in the suite — the import
# would crash with "There is no current event loop in thread 'MainThread'".
try:
    asyncio.get_event_loop()
except RuntimeError:
    asyncio.set_event_loop(asyncio.new_event_loop())

# Load .env before any environment-dependent import or config read.
# This ensures JAMBU_LLM_PROVIDER, MINIMAX_API_KEY, etc. are available
# when the engine is started directly (e.g. `python3 -m uvicorn ...`).
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
# Bundled-app fallback: the frozen sidecar (PyInstaller, see
# scripts/build_engine_sidecar.sh) has no checkout `.env` beside it, so also
# honour a user-level env file. load_dotenv never overrides already-set vars,
# so a checkout `.env` still wins in dev.
load_dotenv(Path.home() / ".jambubrowser" / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("jambu.engine")

# ---------------------------------------------------------------------------
# App lifecycle
# ---------------------------------------------------------------------------

_SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://localhost:8888/search")


async def start_subsystems() -> dict:
    """Bring up every long-lived subsystem and return the shutdown handles.

    Two rules, and they are the whole contract:

    * **optional subsystems are optional.** The simulation queue, the VPN tunnel
      and the remote MCP session manager all fail soft: a failure is logged and
      the engine starts without that feature. A misconfigured tunnel is not a
      reason the audit API should be unreachable.
    * **required wiring is not skipped.** The mission scheduler's research
      handler and the monitor schedulers are set up unconditionally, because
      without them those endpoints accept work that then fails at run time —
      a much worse failure mode than a startup error.

    Returns a dict of the handles `stop_subsystems` needs, rather than a tuple,
    so adding a subsystem does not silently unpair its cleanup.
    """
    from backend.core.database import init_db
    init_db()
    _warn_missing_runtime_deps()
    from backend.core.egress_isolation import startup_isolation_check

    isolation = startup_isolation_check()
    if isolation["mode"] != "off":
        log.info(
            "Kernel egress isolation active: mechanism=%s mode=%s loopback=%s",
            isolation["mechanism"], isolation["mode"],
            isolation["loopback_allowed"],
        )
    log.info("Jambubrowser Engine v%s started on port 8001", __version__)

    from backend.engine_runtime import safe_task, manager
    tasks = []

    async def memory_audit():
        """Every 10 minutes: collect garbage, then tell connected clients."""
        try:
            while True:
                await asyncio.sleep(600)
                gc.collect()
                try:
                    await manager.broadcast("all", "🧹 Periodic memory audit complete.")
                except Exception:
                    # A closed websocket cannot broadcast; the audit still
                    # ran, so this must not fail the sweep.
                    log.debug("memory-audit broadcast failed", exc_info=True)
        except asyncio.CancelledError:
            pass

    tasks.append(safe_task(memory_audit(), "memory_audit"))

    # Receipts webhook retry worker: drains durable archive webhook jobs.
    # Inert unless jobs exist (and can be disabled with
    # JAMBU_RECEIPTS_WEBHOOK_WORKER=0); a worker failure stays non-fatal.
    try:
        from backend.core.receipts_webhook import (
            run_webhook_retry_loop,
            webhook_retry_policy,
        )
        if webhook_retry_policy().get("worker_enabled"):
            tasks.append(safe_task(
                run_webhook_retry_loop(), "receipts_webhook_retry_worker",
            ))
    except Exception:
        log.warning("receipts webhook retry worker failed to start", exc_info=True)

    # Audit monitor scheduler: runs due recurring audits with regression
    # alerting. Starts after a short delay so engine startup isn't racy.
    from backend.modules.audit_monitor import get_monitor_scheduler
    tasks.append(safe_task(
        get_monitor_scheduler().run_loop(), "audit_monitor_scheduler",
    ))

    # Flow monitor scheduler: re-runs recurring agent test flows.
    from backend.modules.flow_monitor import get_flow_monitor_scheduler
    get_flow_monitor_scheduler().start()

    # Durable simulation queue: a FIFO worker that drains QUEUED rows written
    # by POST /simulation/submit?queued=1. Opt-in via JAMBU_SIM_QUEUE=1 (and
    # only meaningful when the decentralised routes are mounted). A worker
    # crash must not take the engine down, so failures are logged only.
    sim_worker = None
    try:
        if (
            os.environ.get("JAMBU_SIM_QUEUE") == "1"
            and os.environ.get("JAMBU_ENABLE_DECENTRALIZED") == "1"
        ):
            from backend.decentralized.simulation import SimulationWorker

            sim_worker = SimulationWorker()
            await sim_worker.start()
            log.info("Simulation worker started (durable queue)")
    except Exception:
        sim_worker = None
        log.warning("Simulation worker failed to start; continuing without it",
                    exc_info=True)

    # Dynamic VPN: bring the base tunnel up and start the pool health
    # sweeper. Entirely inert unless JAMBU_VPN_ENABLED is set. A misconfigured
    # tunnel must not take the whole engine down, so failures are logged and
    # surfaced via GET /vpn/status rather than raised here.
    try:
        from backend.core.vpn import get_vpn_manager
        vpn_manager = get_vpn_manager()
        if vpn_manager.active:
            await vpn_manager.start()
            log.info(
                "Dynamic VPN active (tunnel=%s, pool=%s endpoints)",
                vpn_manager.config.tunnel_kind.value,
                vpn_manager.pool.size,
            )
    except Exception:
        log.warning("Dynamic VPN failed to start; continuing without it",
                    exc_info=True)

    # Mission scheduler: register a research handler so missions can actually
    # execute when the loop is started (POST /mission/start-scheduler). Without
    # this every due mission failed with "no research handler".
    from backend.modules.missions import get_scheduler as get_mission_scheduler

    async def _mission_research(query: str) -> str:
        from backend.routes.research import _brain_only_research
        result = await _brain_only_research(query)
        return result.get("answer", "") or ""

    get_mission_scheduler().set_research_handler(_mission_research)

    # Remote MCP (Streamable HTTP) is mounted at /mcp; its session manager
    # needs to run for the lifetime of the app (Starlette does not run lifespans
    # of mounted sub-apps).
    from backend.mcp_http import current_session_manager

    mcp_session_stack = AsyncExitStack()
    try:
        await mcp_session_stack.enter_async_context(
            current_session_manager().run()
        )
    except Exception:
        log.warning("MCP session manager failed to start", exc_info=True)

    return {"tasks": tasks, "sim_worker": sim_worker,
            "mcp_session_stack": mcp_session_stack,
            "egress_isolation": isolation}


async def stop_subsystems(handles: dict) -> None:
    """Tear down what `start_subsystems` brought up.

    Every step is individually best-effort and every step logs. One broken
    subsystem must not prevent the rest from closing, or the process hangs on
    exit — and a silent `pass` here used to hide leaked browsers and stuck
    sessions entirely, which is exactly the class of bug you cannot debug after
    the fact.

    Order is not arbitrary: the MCP session manager closes last, because a
    mounted app may still be draining, and the VPN tunnel stops after the
    monitors so no monitor can start a fetch through a dying tunnel.
    """
    tasks = handles.get("tasks") or []
    sim_worker = handles.get("sim_worker")
    mcp_session_stack = handles.get("mcp_session_stack")

    for task in tasks:
        task.cancel()
    try:
        from backend.modules.audit_monitor import get_monitor_scheduler
        get_monitor_scheduler().stop()
    except Exception:
        log.debug("audit monitor scheduler already stopped or failed", exc_info=True)
    try:
        from backend.modules.flow_monitor import get_flow_monitor_scheduler
        await get_flow_monitor_scheduler().stop()
    except Exception:
        log.debug("flow monitor scheduler already stopped or failed", exc_info=True)
    if sim_worker is not None:
        try:
            await sim_worker.stop()
        except Exception:
            log.warning("simulation worker failed to stop cleanly", exc_info=True)

    # Dynamic VPN: stop the health sweeper and drop the tunnel interface so a
    # restart does not leave a stale one behind.
    try:
        from backend.core.vpn import get_vpn_manager
        vpn_manager = get_vpn_manager()
        if vpn_manager.active:
            await vpn_manager.stop()
    except Exception:
        log.warning("vpn tunnel failed to stop cleanly; interface may persist",
                    exc_info=True)

    for mod_name in ["browser", "missions", "shadow_browser", "risk_shield"]:
        try:
            mod = __import__(f"backend.modules.{mod_name}", fromlist=["cleanup"])
            if mod_name == "browser":
                await mod.cleanup_browser()
            elif mod_name == "missions":
                mod.get_scheduler().stop()
            elif mod_name == "shadow_browser":
                await mod.get_shadow_browser().close()
            elif mod_name == "risk_shield":
                await mod.get_shield().close()
        except Exception:
            # Per-module cleanup is noisy in normal shutdowns (already-closed
            # singletons), so this logs at debug and stays non-fatal.
            log.debug(f"{mod_name} cleanup skipped", exc_info=True)

    # Close the MCP session manager last (mounted app may still be draining).
    if mcp_session_stack is not None:
        try:
            await mcp_session_stack.aclose()
        except Exception:
            log.warning("mcp session manager failed to close cleanly", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Modern lifespan context manager — replaces deprecated on_event.

    A thin sequence: bring subsystems up, serve, tear them down. The two halves
    live in `start_subsystems` / `stop_subsystems`, which is what makes them
    readable — and readable, here, means a reviewer can confirm that every
    subsystem started is also stopped.
    """
    handles = await start_subsystems()
    try:
        yield
    finally:
        await stop_subsystems(handles)


# (The previous _shutdown_modules helper was removed because the bare
# `await _shutdown_modules(tasks)` line at module-asyncgen level was
# rejected by Python's parser. The awaits must live inside the for-body
# above, which is what the original code did.)


# ---------------------------------------------------------------------------
# App creation
# ---------------------------------------------------------------------------

app = FastAPI(title=f"Jambubrowser Engine v{__version__}", version=__version__, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:1420", "http://localhost:3000",
        "http://localhost:5173", "http://localhost:5174", "tauri://localhost",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=3600,
)


# ---------------------------------------------------------------------------
# Exception handlers
# ---------------------------------------------------------------------------


def _is_debug() -> bool:
    return os.environ.get("JAMBU_DEBUG", "false").lower() in ("true", "1", "yes")


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    log.error("Unhandled exception: %s", exc)
    from backend.core.request_id import get_request_id
    request_id = get_request_id(request.scope) if hasattr(request, "scope") else ""
    content = {
        "detail": "Internal server error",
        "path": request.url.path,
    }
    if request_id:
        content["request_id"] = request_id
    if _is_debug():
        content["error"] = str(exc)
    return JSONResponse(status_code=500, content=content)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    from backend.core.request_id import get_request_id
    request_id = get_request_id(request.scope) if hasattr(request, "scope") else ""
    content = {"detail": exc.detail, "path": request.url.path}
    if request_id:
        content["request_id"] = request_id
    # Preserve challenge/auxiliary headers (WWW-Authenticate, PAYMENT-REQUIRED…)
    return JSONResponse(
        status_code=exc.status_code, content=content, headers=exc.headers or None,
    )


# ---------------------------------------------------------------------------
# Rate limiter — per-endpoint limits
# ---------------------------------------------------------------------------

from backend.core.rate_limiter import RateLimitMiddleware, get_limiter
from backend.core.security_headers import SecurityHeadersMiddleware
from backend.core.body_size_limit import BodySizeLimitMiddleware
from backend.core.trusted_host import TrustedHostMiddleware
from backend.core.request_id import RequestIDMiddleware
from backend.core.request_timeout import RequestTimeoutMiddleware
from backend.core.access_log import AccessLogMiddleware

limiter = get_limiter()
# Heavy compute — tight limits
limiter.set_endpoint_limit("/research", 2.0, 5)
limiter.set_endpoint_limit("/scrape", 5.0, 10)
limiter.set_endpoint_limit("/exec", 5.0, 10)
limiter.set_endpoint_limit("/act", 5.0, 10)
limiter.set_endpoint_limit("/workflow", 3.0, 5)
# Browser automation
limiter.set_endpoint_limit("/login", 3.0, 6)
limiter.set_endpoint_limit("/discover_api", 3.0, 6)
# Vision / MLX — resource heavy
limiter.set_endpoint_limit("/vision", 10.0, 15)
limiter.set_endpoint_limit("/multimodal", 10.0, 15)
limiter.set_endpoint_limit("/mlx/generate", 5.0, 8)
# Knowledge / memory writes
limiter.set_endpoint_limit("/knowledge/ingest", 10.0, 20)
limiter.set_endpoint_limit("/memory/recall", 30.0, 50)
# Missions / scheduling
limiter.set_endpoint_limit("/mission", 10.0, 20)
limiter.set_endpoint_limit("/shield", 20.0, 30)
# All other POST endpoints — moderate default
limiter.set_endpoint_limit("default_post", 30.0, 60)

app.add_middleware(RateLimitMiddleware, limiter=limiter)
app.add_middleware(BodySizeLimitMiddleware, max_bytes=2 * 1024 * 1024)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(RequestTimeoutMiddleware, timeout_seconds=30.0, exclude_paths=[
    "/research", "/scrape", "/exec", "/act", "/workflow", "/v2/",
    "/mlx/", "/mission", "/knowledge/ingest", "/login", "/discover_api",
    "/audit/", "/proxy", "/sessions/recordings", "/dcm/", "/mcp", "/eval/", "/a2a",
    # Browser flows are bounded by their own per-step timeouts, not by this cap.
    # A 30s ceiling silently truncated exactly the flows that need waiting: a
    # heavy solve, a dev server still streaming lazy chunks, a viewport that
    # takes seconds to render. The client got a 504 with no step results at all,
    # which is the worst possible outcome -- no evidence of how far it got.
    "/browser/sessions/run", "/browser/sessions/matrix",
])
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(TrustedHostMiddleware)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(AccessLogMiddleware)

# x402 paywall: charges configured routes (audits, mesh inference) per call
# when JAMBU_X402_ENABLED=1. Disabled by default; API-key callers bypass it.
from backend.decentralized.x402 import X402Middleware, DEFAULT_PAID_ROUTES
app.add_middleware(X402Middleware, routes=DEFAULT_PAID_ROUTES)


# ---------------------------------------------------------------------------
# Import & register route modules
# ---------------------------------------------------------------------------

from backend.routes.system import router as system_router
from backend.routes.ws import router as ws_router
from backend.routes.research import router as research_router
from backend.routes.webdata import router as webdata_router
from backend.routes.browser import router as browser_router
from backend.routes.vault import router as vault_router
from backend.routes.knowledge import router as knowledge_router
from backend.routes.memory import router as memory_router
from backend.routes.local import router as local_router
from backend.routes.missions import router as missions_router
from backend.routes.tools import router as tools_router
from backend.routes.models import router as models_router
from backend.routes.goals import router as goals_router
from backend.routes.harness import router as harness_router
from backend.routes.plan_library import router as plan_library_router
from backend.routes.aegis import router as aegis_router
from backend.routes.v1 import router as v1_router
from backend.routes.v2 import router as v2_router
from backend.routes.multimodal import router as multimodal_router
from backend.routes.fingerprint import router as fingerprint_router
from backend.routes.media import router as media_router
from backend.routes.audit import router as audit_router
from backend.routes.audit_monitors import router as audit_monitors_router
from backend.routes.browser_control import (
    mandates_router as browser_mandates_router,
    webhook_router as browser_receipts_webhook_router,
    worm_router as browser_receipts_worm_router,
)
from backend.routes.browser_sessions import (
    profiles_router as browser_profiles_router,
    receipts_router as browser_receipts_router,
    router as browser_sessions_router,
)
from backend.routes.browser_desktop import (
    router as browser_desktop_router,
    yaadhum_router,
    swarm_router,
    memory_checkpoint_router,
)
from backend.routes.browser_macros import router as browser_macros_router
from backend.routes.flow_monitors import router as flow_monitors_router
from backend.routes.dev_servers import router as dev_servers_router
from backend.routes.eval_cert import router as eval_cert_router
from backend.routes.qa import router as qa_router

# Decentralized / crypto layer — gated behind JAMBU_ENABLE_DECENTRALIZED=1
from backend.decentralized.gate import is_enabled as _decentralized_enabled

if _decentralized_enabled():
    from backend.routes.decentralized.p2p import router as p2p_router
    from backend.routes.decentralized.consensus import router as consensus_router
    from backend.routes.decentralized.dcm import router as dcm_router
    from backend.routes.decentralized.meshpay import router as meshpay_router
    from backend.routes.decentralized.x402 import router as x402_router
    from backend.routes.decentralized.evidence import router as evidence_router
    from backend.routes.decentralized.a2a import router as a2a_router
    from backend.routes.decentralized.verification import router as verification_router
    from backend.routes.decentralized.simulation import router as simulation_router
from backend.mcp_http import (
    card_routes as mcp_card_routes,
    mcp_asgi_app,
    LazyMcpMount,
)
from backend.routes.api_keys import router as api_keys_router
from backend.routes.billing import router as billing_router
from backend.routes.teams import router as teams_router
from backend.routes.proxy import router as proxy_router
from backend.routes.vpn import router as vpn_router
from backend.routes.mcp import router as mcp_router

app.include_router(system_router)
app.include_router(ws_router)
app.include_router(research_router)
app.include_router(webdata_router)
app.include_router(browser_router)
app.include_router(vault_router)
app.include_router(knowledge_router)
app.include_router(memory_router)
app.include_router(local_router)
app.include_router(missions_router)
app.include_router(tools_router)
app.include_router(models_router)
app.include_router(goals_router)
app.include_router(harness_router)
app.include_router(plan_library_router)
app.include_router(aegis_router)
app.include_router(v1_router)
app.include_router(v2_router)
app.include_router(multimodal_router)
app.include_router(fingerprint_router)
app.include_router(media_router)
app.include_router(audit_router)
app.include_router(audit_monitors_router)
app.include_router(browser_sessions_router)
app.include_router(browser_profiles_router)
app.include_router(browser_receipts_router)
app.include_router(browser_receipts_webhook_router)
app.include_router(browser_receipts_worm_router)
app.include_router(browser_mandates_router)
app.include_router(browser_macros_router)
app.include_router(browser_desktop_router)
app.include_router(yaadhum_router)
app.include_router(swarm_router)
app.include_router(memory_checkpoint_router)
app.include_router(flow_monitors_router)
app.include_router(dev_servers_router)
app.include_router(eval_cert_router)
app.include_router(qa_router)

# Decentralized / crypto layer — only registered when enabled
if _decentralized_enabled():
    app.include_router(p2p_router)
    app.include_router(consensus_router)
    app.include_router(dcm_router)
    app.include_router(meshpay_router)
    app.include_router(x402_router)
    app.include_router(evidence_router)
    app.include_router(a2a_router)
    app.include_router(verification_router)
    app.include_router(simulation_router)
else:
    # When disabled the decentralized routers are simply not registered, so a
    # client hitting /dcm/*, /p2p/*, /x402/* … gets an opaque 404 and assumes
    # the feature is broken. Register a catch-all under each real prefix that
    # answers 501 with an actionable hint instead — "disabled, set the flag" is
    # a very different signal from "route does not exist".
    _decentralized_prefixes = (
        "/p2p", "/peer", "/peers", "/federated", "/federation",
        "/consensus", "/dcm", "/meshpay", "/x402", "/evidence",
        "/a2a", "/verification", "/simulation",
    )

    def _decentralized_disabled(path: str):
        async def _handler():
            raise HTTPException(
                status_code=501,
                detail=(
                    f"{path}* is part of the decentralized/crypto layer, which is "
                    "disabled. Set JAMBU_ENABLE_DECENTRALIZED=1 and restart the "
                    "engine to enable it (see docs/FEATURE_MAP.md)."
                ),
            )
        return _handler

    _disabled_router = APIRouter(tags=["decentralized"])
    for _prefix in _decentralized_prefixes:
        # Register the bare prefix and a wildcard below it so every real path
        # (/dcm/status, /p2p/query, …) resolves to the same 501 hint.
        _disabled_router.add_api_route(_prefix, _decentralized_disabled(_prefix),
                                       methods=["GET", "POST"])
        _disabled_router.add_api_route(f"{_prefix}/{{subpath:path}}",
                                       _decentralized_disabled(_prefix),
                                       methods=["GET", "POST"])
    app.include_router(_disabled_router)

# Remote MCP (Streamable HTTP) + public Server Card. The sub-app carries
# its own token auth; the engine's middleware stack still applies to it.
app.include_router(mcp_card_routes())
app.mount("/mcp", LazyMcpMount())
app.include_router(api_keys_router)
app.include_router(billing_router)
app.include_router(teams_router)
app.include_router(proxy_router)
app.include_router(vpn_router)
app.include_router(mcp_router)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)


# ---------------------------------------------------------------------------
# Runtime dep check (called from lifespan on startup)
# ---------------------------------------------------------------------------

def _warn_missing_runtime_deps() -> None:
    """Warn loudly (but don't crash) for missing optional deps that would
    otherwise 500 the first time a user calls the endpoint.

    Currently checked:
    - markdownify : required by /scrape and /act (returns 500 if missing)
    """
    for mod_name, import_path, what in (
        ("markdownify", "markdownify", "scrape + act (returns 500 if missing)"),
    ):
        try:
            __import__(import_path)
        except ImportError:
            log.warning(
                "MISSING DEP '%s' — required for: %s. "
                "Run: pip install %s",
                mod_name, what, mod_name,
            )
