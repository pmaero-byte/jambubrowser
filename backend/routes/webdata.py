"""
Web-data API (v1) — map, crawl, scrape, extract
===============================================

A Firecrawl-shaped surface for agents, with two deliberate differences:

* **Every page carries a fetch receipt** — content hash, timestamp, status, and
  what was stripped on the way in. A hosted scraping API returns text; this
  returns text *and* a verifiable record of what was fetched.
* **Extraction goes through the quarantine boundary.** A caller-supplied schema
  is validated and enforced, so the returned data is typed fields rather than
  prose that could carry an instruction into the caller's own agent.

Runs entirely locally: the transport is the engine's own HTTP client, subject to
the same SSRF guard as the rest of the product.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from pydantic import Field as PField

from backend.core.api_guard import require_api_key
from backend.core.security import is_public_url
from backend.modules.webgraph import (
    CrawlConfig,
    crawl,
    discover_urls,
    normalize_url,
)

log = logging.getLogger("jambu.webdata")

# Every route on this surface is behind the key guard: it fetches arbitrary
# URLs and can spend model budget. See backend/core/api_guard.py for the policy.
router = APIRouter(tags=["webdata"], dependencies=[Depends(require_api_key)])

_USER_AGENT = "JambuBrowser/3.4 (+webgraph; local)"


def _webdata_cache():
    """Process-wide response cache for fetched pages (bounded, TTL'd)."""
    global _CACHE
    if _CACHE is None:
        from backend.core.response_cache import ResponseCache

        _CACHE = ResponseCache(max_size_bytes=32 * 1024 * 1024, default_ttl=300.0)
    return _CACHE


_CACHE = None


async def _http_fetch(url: str, max_age: float = 0.0):
    """Plain-HTTP transport for map/crawl. Returns ``(status, body)``.

    ``max_age`` > 0 serves a cached copy when one is fresh enough, which is what
    makes repeated crawls of the same site cheap. ``0`` always goes to the
    network — stale data is worse than a slow answer when the point is to
    observe the current state.

    A PDF response is converted to text here rather than returned as bytes: the
    surface promises text, and decoding a PDF's bytes as text yields noise that
    looks like a page with content.
    """
    cache = _webdata_cache()
    if max_age > 0:
        hit = cache.get(url)
        if hit is not None:
            return hit.status_code, hit.body.decode("utf-8", "replace")

    try:
        from backend.core.socks import make_async_client
    except ImportError:  # pragma: no cover
        import httpx
        make_async_client = httpx.AsyncClient

    async with make_async_client(timeout=20.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": _USER_AGENT})
        status = resp.status_code
        content_type = resp.headers.get("content-type", "")

        from backend.modules.pdf import looks_like_pdf

        is_pdf = looks_like_pdf(url, content_type)
        text = _pdf_to_text(url, resp.content) if is_pdf else resp.text

    if status == 200 and max_age > 0:
        try:
            from backend.core.response_cache import CachedResponse

            cache.set(
                url,
                CachedResponse(
                    body=text.encode("utf-8", "replace"),
                    content_type="text/markdown" if is_pdf else content_type,
                    status_code=status,
                ),
                ttl=max_age,
            )
        except Exception:  # a cache failure must never fail the fetch
            log.debug("web-data cache set failed", exc_info=True)
    return status, text


async def _fetch_page(url: str, render: str, max_age: float) -> Dict[str, object]:
    """Fetch through the render policy, with injectable transports."""
    from backend.modules.fetcher import fetch_page

    return await fetch_page(
        url, render=render, max_age=max_age,
        http_get=_http_fetch, browser_get=_browser_fetch,
    )


def _pdf_to_text(url: str, data: bytes) -> str:
    """Convert PDF bytes to markdown-ish text, reporting failures honestly.

    A PDF that cannot be read comes back as an explanatory note rather than an
    empty string — an empty page and an unreadable page are different facts and
    the caller should be able to tell them apart.
    """
    try:
        from backend.modules.pdf import extract

        result = extract(data)
    except Exception as e:  # noqa: BLE001 — a bad PDF is not a request failure
        log.info("PDF extraction failed for %s: %r", url, e)
        return f"[PDF: could not be read — {type(e).__name__}]"

    header_bits = [f"pages={result.pages}", f"read={result.pages_read}"]
    if result.truncated:
        header_bits.append("truncated")
    if result.encrypted:
        header_bits.append("encrypted")
    # A plain-text marker, not an HTML comment: the untrusted-content guard
    # strips comments before this text reaches a caller, so a comment header
    # silently disappeared.
    header = f"[PDF document — {', '.join(header_bits)}]\n"

    if result.text:
        return header + result.text
    if result.no_text_layer:
        return header + "[PDF: no text layer found — this looks like a scanned document]"
    detail = "; ".join(result.problems) or "no extractable text"
    return header + f"[PDF: no text extracted — {detail}]"


def _make_fetch(render: str, max_age: float):
    """Bind a render policy and cache policy to the transport for one request."""

    async def fetch(url: str):
        result = await _fetch_page(url, render, max_age)
        return result["status"], result["body"]

    return fetch


async def _browser_fetch(url: str):
    """Render a page with the engine's own browser. Returns HTML or None.

    Separate from ``_http_fetch`` so tests (and deployments without Playwright)
    can exercise the escalation policy without a browser.
    """
    from backend.modules.fetcher import _default_browser_get

    return await _default_browser_get(url)


def _cache_stats():
    s = _webdata_cache().stats()
    return {
        "entries": s.entries,
        "bytes_used": s.bytes_used,
        "bytes_budget": s.bytes_budget,
        "hits": s.hits,
        "misses": s.misses,
        "hit_rate": round(s.hit_rate, 4),
        "evictions": s.evictions,
        "expirations": s.expirations,
    }


@router.get("/v1/cache/stats")
async def cache_stats():
    """Fetch-cache health. `max_age > 0` on the other routes uses this cache."""
    return _cache_stats()


# ---------------------------------------------------------------------------
# batch
# ---------------------------------------------------------------------------

class BatchRequest(BaseModel):
    urls: List[str] = PField(..., min_length=1, max_length=500)
    max_age: float = PField(0, ge=0, le=604800)
    max_chars: int = PField(20000, ge=0, le=200000)
    render: str = PField("auto", pattern="^(never|auto|always)$")


@router.post("/v1/batch")
async def batch_scrape(req: BatchRequest):
    """Scrape a fixed list of URLs concurrently. Returns a job id immediately."""
    from backend.modules.crawl_jobs import get_crawl_jobs

    seeds = []
    for raw in req.urls:
        seeds.append(_guard(raw))

    job = get_crawl_jobs().submit_batch(
        seeds, _make_fetch(req.render, req.max_age), max_chars=req.max_chars
    )
    return {
        "success": True,
        "id": job.id,
        "total": job.total,
        "status": job.status.value,
        "poll": f"/v1/batch/{job.id}",
    }


@router.get("/v1/batch/{job_id}")
async def batch_status(job_id: str, include_pages: bool = True):
    from backend.modules.crawl_jobs import get_crawl_jobs

    job = get_crawl_jobs().get(job_id)
    if job is None or getattr(job, "urls", None) is None:
        raise HTTPException(status_code=404, detail="unknown or expired batch job")
    return {"success": True, **job.to_dict(include_pages=include_pages)}


@router.delete("/v1/batch/{job_id}")
async def batch_cancel(job_id: str):
    from backend.modules.crawl_jobs import get_crawl_jobs

    job = get_crawl_jobs().cancel(job_id)
    if job is None or getattr(job, "urls", None) is None:
        raise HTTPException(status_code=404, detail="unknown or expired batch job")
    return {"success": True, "id": job.id, "status": job.status.value}


# ---------------------------------------------------------------------------
# change tracking
# ---------------------------------------------------------------------------

class CheckRequest(BaseModel):
    url: str
    max_age: float = PField(0, ge=0, le=604800)
    render: str = PField("auto", pattern="^(never|auto|always)$")
    include_diff: bool = True


@router.post("/v1/changes/check")
async def check_change(req: CheckRequest):
    """Fetch a URL and report whether it changed since the last check.

    The first check for a URL is recorded but not reported as a change — there
    is nothing to compare against, and alerting on it would fire once per new URL.
    """
    seed = _guard(req.url)
    fetched = await _fetch_page(seed, req.render, req.max_age)
    status, body = fetched["status"], fetched["body"]

    from backend.core.untrusted import sanitize_untrusted
    from backend.modules.changes import record_check

    cleaned = sanitize_untrusted(body or "", max_chars=200000)
    decision = record_check(seed, cleaned.text)
    return {
        "success": status == 200,
        "http_status": status,
        "transport": fetched["transport"],
        "rendered": fetched["rendered"],
        **({"note": fetched["note"]} if fetched.get("note") else {}),
        "markers": cleaned.injection_markers,
        **decision.to_dict(include_diff=req.include_diff),
    }


@router.get("/v1/changes")
async def list_changes(url: Optional[str] = None, limit: int = 50):
    """Watched URLs (newest checked first), or the change log for one URL."""
    from backend.modules.changes import list_watched, recent_changes

    if url:
        return {"success": True, "url": url, "changes": recent_changes(url, limit=limit)}
    return {"success": True, "watched": list_watched(limit=limit)}


class ForgetRequest(BaseModel):
    url: str


@router.delete("/v1/changes")
async def forget_change(req: ForgetRequest):
    """Stop tracking a URL and drop its snapshot and history."""
    from backend.modules.changes import forget
    from backend.modules.webgraph import normalize_url

    seed = normalize_url(req.url) or req.url
    return {"success": True, "url": seed, "forgotten": forget(seed)}


@router.delete("/v1/cache")
async def cache_clear():
    """Drop every cached page."""
    _webdata_cache().clear()
    return {"success": True, "cleared": True}


def _guard(url: str) -> str:
    """SSRF-check and normalise an inbound URL.

    Uses :func:`is_public_url`, not ``is_safe_url``: the local-workspace
    relaxation (which permits loopback so Greenwich can preview local EPUB/PDF
    output) must not let a scraping endpoint reach this engine's own services.
    """
    clean = normalize_url(url)
    if not clean or not is_public_url(clean):
        raise HTTPException(
            status_code=400,
            detail="unsafe or unsupported URL (private, loopback and non-HTTP targets are refused)",
        )
    return clean


# ---------------------------------------------------------------------------
# map
# ---------------------------------------------------------------------------

class MapRequest(BaseModel):
    url: str
    limit: int = PField(500, ge=1, le=10000)
    use_sitemap: bool = True
    same_domain: bool = True
    allow_subdomains: bool = False
    max_age: float = PField(0, ge=0, le=604800)
    render: str = PField("auto", pattern="^(never|auto|always)$")


@router.post("/v1/map")
async def map_site(req: MapRequest):
    """Discover the URLs of a site (sitemaps + the seed's own links)."""
    seed = _guard(req.url)
    out = await discover_urls(
        seed,
        _make_fetch(req.render, req.max_age),
        limit=req.limit,
        use_sitemap=req.use_sitemap,
        same_domain=req.same_domain,
        allow_subdomains=req.allow_subdomains,
    )
    out["success"] = "error" not in out
    return out


# ---------------------------------------------------------------------------
# crawl
# ---------------------------------------------------------------------------

class CrawlRequest(BaseModel):
    url: str
    max_depth: int = PField(2, ge=0, le=5)
    page_limit: int = PField(25, ge=1, le=500)
    same_domain: bool = True
    allow_subdomains: bool = False
    include_patterns: List[str] = []
    exclude_patterns: List[str] = []
    respect_robots: bool = True
    use_sitemap: bool = False
    max_age: float = PField(0, ge=0, le=604800)
    sync: bool = False
    render: str = PField("auto", pattern="^(never|auto|always)$")


@router.post("/v1/crawl")
async def crawl_site(req: CrawlRequest):
    """Start a crawl.

    Returns a job id immediately and runs the crawl in the background — at a few
    hundred pages this takes minutes, which is not a request/response shape. Poll
    `GET /v1/crawl/{id}`. Set `sync=true` only for small jobs where blocking is
    acceptable (the result is returned inline).
    """
    seed = _guard(req.url)
    cfg = CrawlConfig(
        max_depth=req.max_depth,
        page_limit=req.page_limit,
        same_domain=req.same_domain,
        allow_subdomains=req.allow_subdomains,
        include_patterns=tuple(req.include_patterns),
        exclude_patterns=tuple(req.exclude_patterns),
        respect_robots=req.respect_robots,
        use_sitemap=req.use_sitemap,
    )
    fetch = _make_fetch(req.render, req.max_age)

    if req.sync:
        result = await crawl(seed, fetch, cfg)
        return {
            "success": True,
            "sync": True,
            "url": result.seed,
            "status": "cancelled" if result.cancelled else "completed",
            "count": result.count,
            "truncated": result.truncated,
            "skipped_robots": result.skipped_robots,
            "errors": result.errors,
            "data": [
                {
                    "url": p.url,
                    "depth": p.depth,
                    "status": p.status,
                    "markdown": p.text,
                    "receipt": p.receipt.to_dict(),
                }
                for p in result.pages
            ],
        }

    from backend.modules.crawl_jobs import get_crawl_jobs

    job = get_crawl_jobs().submit(seed, fetch, cfg)
    return {
        "success": True,
        "sync": False,
        "id": job.id,
        "url": job.seed,
        "status": job.status.value,
        "poll": f"/v1/crawl/{job.id}",
    }


@router.get("/v1/crawl/{job_id}")
async def crawl_status(job_id: str, include_pages: bool = True):
    """Poll a crawl job. Results expire `JAMBU_CRAWL_RESULT_TTL` after it ends."""
    from backend.modules.crawl_jobs import get_crawl_jobs

    job = get_crawl_jobs().get(job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail="unknown or expired crawl job (results are not kept forever)",
        )
    return {"success": True, **job.to_dict(include_pages=include_pages)}


@router.delete("/v1/crawl/{job_id}")
async def crawl_cancel(job_id: str):
    """Request cancellation. Cooperative — it takes effect between pages."""
    from backend.modules.crawl_jobs import get_crawl_jobs

    job = get_crawl_jobs().cancel(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown or expired crawl job")
    return {"success": True, "id": job.id, "status": job.status.value}


@router.get("/v1/crawl")
async def crawl_list():
    """Recent crawl jobs (newest first)."""
    from backend.modules.crawl_jobs import get_crawl_jobs

    jobs = get_crawl_jobs().list_jobs()
    return {
        "success": True,
        "count": len(jobs),
        "jobs": [j.to_dict(include_pages=False) for j in jobs],
    }


# ---------------------------------------------------------------------------
# scrape
# ---------------------------------------------------------------------------

class ScrapeRequest(BaseModel):
    url: str
    formats: List[str] = ["markdown"]
    max_chars: int = PField(20000, ge=0, le=200000)
    max_age: float = PField(0, ge=0, le=604800)
    render: str = PField("auto", pattern="^(never|auto|always)$")


@router.post("/v1/scrape")
async def scrape_one(req: ScrapeRequest):
    """Fetch one URL. Always returns a receipt, even on a non-200."""
    seed = _guard(req.url)
    fetched = await _fetch_page(seed, req.render, req.max_age)
    status, body = fetched["status"], fetched["body"]

    from backend.core.untrusted import sanitize_untrusted
    from backend.modules.webgraph import extract_links, make_receipt

    cleaned = sanitize_untrusted(body or "", max_chars=req.max_chars)
    receipt = make_receipt(seed, status, body or "", cleaned)

    out: Dict[str, Any] = {
        "success": status == 200,
        "url": seed,
        "transport": fetched["transport"],
        "rendered": fetched["rendered"],
        "receipt": receipt.to_dict(),
    }
    if fetched.get("note"):
        out["note"] = fetched["note"]
    if "markdown" in req.formats:
        out["markdown"] = cleaned.text
    if "html" in req.formats:
        out["html"] = body or ""
    if "links" in req.formats:
        out["links"] = extract_links(body or "", seed)
    return out


# ---------------------------------------------------------------------------
# extract — caller-supplied schema, quarantined
# ---------------------------------------------------------------------------

_ALLOWED_FIELD_TYPES = {"str", "int", "float", "bool", "list[str]", "enum"}


class FieldSpec(BaseModel):
    name: str
    type: str = "str"
    role: str = "content"
    max_chars: int = PField(300, ge=1, le=5000)
    max_items: int = PField(20, ge=1, le=100)
    choices: List[str] = []
    description: str = ""


class ExtractRequest(BaseModel):
    url: str
    fields: List[FieldSpec]
    max_chars: int = PField(8000, ge=100, le=100000)
    max_age: float = PField(0, ge=0, le=604800)
    render: str = PField("auto", pattern="^(never|auto|always)$")


def build_schema(name: str, specs: List[FieldSpec]):
    """Build a validated ExtractionSchema from caller input.

    Every rule is enforced by ``Field``/``validate_structure`` — a caller cannot
    smuggle a free-text control field or a recursive structure through the API.
    """
    from backend.core.quarantine import ExtractionSchema, Field

    if not specs:
        raise HTTPException(status_code=400, detail="at least one field is required")
    if len(specs) > 25:
        raise HTTPException(status_code=400, detail="too many fields (max 25)")
    fields = []
    for s in specs:
        if s.type not in _ALLOWED_FIELD_TYPES:
            raise HTTPException(
                status_code=400,
                detail=f"field {s.name!r}: unsupported type {s.type!r}",
            )
        try:
            fields.append(
                Field(
                    name=s.name,
                    type=s.type,
                    max_chars=s.max_chars,
                    max_items=s.max_items,
                    choices=tuple(s.choices),
                    description=s.description,
                    role=s.role,
                )
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"field {s.name!r}: {e}") from e
    schema = ExtractionSchema(name, fields)
    try:
        schema.validate_structure()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return schema


@router.post("/v1/extract")
async def extract_structured(req: ExtractRequest):
    """Extract a caller-defined schema from one URL, through the quarantine.

    The page text never reaches the caller as prose: it is extracted into typed
    fields by a tool-less model, and undeclared fields are rejected.
    """
    seed = _guard(req.url)
    schema = build_schema("caller_extract", req.fields)

    fetched = await _fetch_page(seed, req.render, req.max_age)
    status, body = fetched["status"], fetched["body"]

    from backend.core.observations import registry_chat
    from backend.core.quarantine import quarantine_extract
    from backend.core.untrusted import sanitize_untrusted
    from backend.modules.webgraph import make_receipt

    cleaned = sanitize_untrusted(body or "", max_chars=50000)
    receipt = make_receipt(seed, status, body or "", cleaned)

    result = await quarantine_extract(
        cleaned.text, schema, registry_chat, max_chars=req.max_chars
    )
    return {
        "success": result.ok,
        "url": seed,
        "data": result.data,
        "schema": schema.name,
        "problems": result.problems,
        "injection_markers": result.injection_markers,
        "receipt": receipt.to_dict(),
    }


# ---------------------------------------------------------------------------
# web extract — deterministic zero-LLM page → cloud-LLM context
# ---------------------------------------------------------------------------
#
# The third v1 surface, mirroring the Node design that never landed in this
# repo: fetch a page and return clean Markdown, the pruned AX tree, PII and
# injection reports, token savings and a SHA-256 digest — with **no model
# call anywhere** (``llm_dependencies: "none"`` in every payload). It exists
# for external cloud models that do their own reasoning and just need a
# fast, safe, token-cheap way to *read* the web.

_WEB_BATCH_MAX = 5


class WebExtractRequest(BaseModel):
    # Optional on purpose: a missing URL must be a 400 with our detail, not
    # FastAPI's 422, because that is the contract the Node spec promised.
    url: Optional[str] = None
    scrub_pii: bool = True
    max_tokens: Optional[int] = None
    # "auto" is the default: static pages stay on deterministic zero-browser
    # HTTP, while JS-shell pages escalate to the real browser automatically.
    render: str = PField("auto", pattern="^(never|auto|always)$")
    # Opt-in article mode: isolate <main>/<article> and prune boilerplate.
    main_only: bool = False
    # Markdown link verbosity: inline (default), reference (dedup) or plain.
    link_style: str = PField("inline", pattern="^(inline|reference|plain)$")


class WebBatchExtractRequest(BaseModel):
    urls: Optional[List[str]] = None
    scrub_pii: bool = True
    max_tokens: Optional[int] = None
    render: str = PField("auto", pattern="^(never|auto|always)$")
    main_only: bool = False
    link_style: str = PField("inline", pattern="^(inline|reference|plain)$")


def _validate_max_tokens(max_tokens: Optional[int]) -> None:
    if max_tokens is not None and max_tokens < 1:
        raise HTTPException(status_code=400, detail="max_tokens must be a positive integer")


async def _web_extract_one(url_raw: str, scrub_pii_flag: bool,
                           max_tokens: Optional[int], render: str,
                           main_only: bool = False,
                           link_style: str = "inline") -> Dict[str, Any]:
    """Guard, fetch and extract one URL. Raises HTTPException / fetch errors."""
    seed = _guard(url_raw)
    fetched = await _fetch_page(seed, render, 0.0)
    status, body = fetched["status"], fetched["body"]

    from backend.modules.web_extract import extract_web_page

    result = extract_web_page(
        body or "", seed,
        scrub_pii=scrub_pii_flag, max_tokens=max_tokens, final_url=seed,
        main_only=main_only, link_style=link_style,
    )
    result.update({
        "success": status == 200,
        "http_status": status,
        "transport": fetched["transport"],
        "rendered": fetched["rendered"],
    })
    if fetched.get("note"):
        result["note"] = fetched["note"]
    return result


def _map_fetch_error(exc: Exception) -> HTTPException:
    """Transport/egress failures → HTTP, without leaking a stack trace."""
    from backend.core.egress import EgressBlocked

    if isinstance(exc, EgressBlocked):
        return HTTPException(status_code=403, detail=f"egress blocked: {exc}")
    return HTTPException(
        status_code=502, detail=f"fetch failed ({type(exc).__name__})")


@router.post("/v1/web/extract")
async def web_extract(req: WebExtractRequest):
    """Fetch one URL and return its deterministic StructuredPageExtract.

    Zero-LLM: clean Markdown, AX ``@ref`` tree, headings/links/forms/tables/
    JSON-LD, PII redaction report, prompt-injection findings, token savings
    and a SHA-256 digest of the returned Markdown.
    """
    if not req.url or not req.url.strip():
        raise HTTPException(status_code=400, detail="url is required")
    _validate_max_tokens(req.max_tokens)
    try:
        return await _web_extract_one(
            req.url, req.scrub_pii, req.max_tokens, req.render,
            main_only=req.main_only, link_style=req.link_style,
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — boundary mapping, see _map_fetch_error
        raise _map_fetch_error(exc) from exc


@router.post("/v1/web/batch")
async def web_batch_extract(req: WebBatchExtractRequest):
    """Extract up to 5 URLs in parallel; one bad URL never fails the batch."""
    if not req.urls:
        raise HTTPException(status_code=400, detail="urls is required (1-5 URLs)")
    if len(req.urls) > _WEB_BATCH_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"at most {_WEB_BATCH_MAX} URLs per batch (got {len(req.urls)})",
        )
    _validate_max_tokens(req.max_tokens)

    async def _one(raw: str) -> Dict[str, Any]:
        try:
            result = await _web_extract_one(
                raw, req.scrub_pii, req.max_tokens, req.render,
                main_only=req.main_only, link_style=req.link_style,
            )
            return {"ok": True, "url": raw, "result": result}
        except HTTPException as exc:
            return {"ok": False, "url": raw, "error": exc.detail,
                    "status_code": exc.status_code}
        except Exception as exc:  # noqa: BLE001 — per-URL isolation is the contract
            mapped = _map_fetch_error(exc)
            return {"ok": False, "url": raw, "error": mapped.detail,
                    "status_code": mapped.status_code}

    results = await asyncio.gather(*(_one(u) for u in req.urls))
    succeeded = sum(1 for r in results if r["ok"])
    return {
        "success": succeeded == len(results),
        "count": len(results),
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "results": results,
        "llm_dependencies": "none",
    }


@router.get("/v1/web/tool-schema")
async def web_tool_schema(request: Request):
    """Ready-to-paste OpenAI / Anthropic / MCP tool definitions.

    Pre-populated with this server's live origin so a cloud model (or an MCP
    client) can call the extract endpoints without hand-editing URLs.
    """
    origin = f"{request.url.scheme}://{request.url.netloc}"
    extract_params: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "format": "uri",
                    "description": "Public http(s) URL to fetch and extract."},
            "scrub_pii": {"type": "boolean", "default": True,
                          "description": "Redact emails, phones, SSNs, cards and common API keys/tokens."},
            "max_tokens": {"type": "integer", "minimum": 1,
                           "description": "Optional cap on returned Markdown tokens; omit for the full page."},
            "render": {"type": "string", "enum": ["never", "auto", "always"],
                       "default": "auto",
                       "description": "Fetch policy: auto (HTTP, escalate shell pages to the browser), never, or always."},
            "main_only": {"type": "boolean", "default": False,
                          "description": "Opt-in article mode: isolate <main>/<article> and prune link-dense boilerplate."},
            "link_style": {"type": "string", "enum": ["inline", "reference", "plain"],
                           "default": "inline",
                           "description": "inline Markdown links (default), dedup reference-style, or plain link text only."},
        },
        "required": ["url"],
        "additionalProperties": False,
    }
    batch_params: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "urls": {"type": "array", "items": {"type": "string", "format": "uri"},
                     "minItems": 1, "maxItems": _WEB_BATCH_MAX,
                     "description": "Public URLs to extract in parallel (max 5)."},
            "scrub_pii": {"type": "boolean", "default": True},
            "max_tokens": {"type": "integer", "minimum": 1},
            "render": {"type": "string", "enum": ["never", "auto", "always"],
                       "default": "auto"},
            "main_only": {"type": "boolean", "default": False},
            "link_style": {"type": "string", "enum": ["inline", "reference", "plain"],
                           "default": "inline"},
        },
        "required": ["urls"],
        "additionalProperties": False,
    }
    extract_desc = (
        "Fetch a web page and return deterministic, zero-LLM context for a "
        "cloud model: clean Markdown, a pruned accessibility tree with @refs, "
        "headings/links/forms/tables/JSON-LD, a PII redaction report, "
        "prompt-injection findings, token savings vs the raw HTML, and a "
        "SHA-256 digest of the returned Markdown."
    )
    batch_desc = (
        "Extract up to 5 web pages in parallel with the same deterministic "
        "zero-LLM extraction as jambubrowser_extract_web_page. Each result "
        "is isolated: a blocked or failed URL reports its own error."
    )

    def _openai(name: str, desc: str, params: Dict[str, Any]) -> Dict[str, Any]:
        return {"type": "function",
                "function": {"name": name, "description": desc, "parameters": params}}

    def _anthropic(name: str, desc: str, params: Dict[str, Any]) -> Dict[str, Any]:
        return {"name": name, "description": desc, "input_schema": params}

    def _mcp(name: str, desc: str, params: Dict[str, Any]) -> Dict[str, Any]:
        return {"name": name, "description": desc, "inputSchema": params}

    extract_tool = "jambubrowser_extract_web_page"
    batch_tool = "jambubrowser_extract_web_pages_batch"
    return {
        "llm_dependencies": "none",
        "origin": origin,
        "endpoints": {
            "extract": {"method": "POST", "url": f"{origin}/v1/web/extract"},
            "batch": {"method": "POST", "url": f"{origin}/v1/web/batch"},
            "tool_schema": {"method": "GET", "url": f"{origin}/v1/web/tool-schema"},
        },
        "openai_tools": [
            _openai(extract_tool, extract_desc, extract_params),
            _openai(batch_tool, batch_desc, batch_params),
        ],
        "anthropic_tools": [
            _anthropic(extract_tool, extract_desc, extract_params),
            _anthropic(batch_tool, batch_desc, batch_params),
        ],
        "mcp_tools": [
            _mcp(extract_tool, extract_desc, extract_params),
            _mcp(batch_tool, batch_desc, batch_params),
        ],
    }
