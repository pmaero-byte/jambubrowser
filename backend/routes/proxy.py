"""
Web proxy endpoint — fetches remote pages server-side and returns them
without X-Frame-Options / CSP frame-ancestors so the frontend iframe can
display any site.

Resource URLs are rewritten to path-based proxy URLs (``/proxy/ORIGINAL_URL``)
so that JavaScript module ``import()`` and CSS ``url()`` resolve correctly:
relative paths stay within the proxy path tree rather than collapsing to the
server root (which would happen with query-param-based URLs).
"""

import logging
import re
import time
import urllib.parse
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

from backend.core.proxy_log import get_proxy_log
from backend.core.response_cache import CachedResponse, ResponseCache
from backend.core.security import is_safe_url
from backend.core.socks import make_async_client

log = logging.getLogger("jambu.proxy")
router = APIRouter(tags=["proxy"])

# Path prefix for proxy URLs.  All rewritten asset paths start with this,
# keeping relative module imports inside the path tree.
_PROXY_PREFIX = "/proxy/"

# Content types we pass through as raw bytes.
_PASSTHROUGH_PREFIXES = (
    "image/", "video/", "audio/", "font/",
    "application/pdf", "application/octet-stream",
)

# ── Proxy response cache ────────────────────────────────────────────────────

_proxy_cache: "ResponseCache | None" = None


def get_proxy_cache() -> ResponseCache:
    """Return the singleton proxy response cache (TTL 60 s, 50 MB budget)."""
    global _proxy_cache
    if _proxy_cache is None:
        _proxy_cache = ResponseCache(max_size_bytes=50 * 1024 * 1024, default_ttl=60)
    return _proxy_cache


@router.get("/proxy/{url:path}")
def build_proxy_headers(upstream_headers: dict) -> dict:
    """Decide the headers the proxied response is served with.

    Three jobs, in order:

    1. **Drop what would break the response.** ``content-encoding`` and
       ``content-length`` describe the *upstream* body, which this function may
       rewrite, and sending them with rewritten bytes produces a truncated or
       undecodable response.
    2. **Drop the iframe blockers.** ``X-Frame-Options`` and
       ``Content-Security-Policy`` from the target site would make the proxied
       page refuse to render inside our iframe — which is the entire reason
       this endpoint exists.
    3. **Set the permissive values explicitly**, because
       ``SecurityHeadersMiddleware`` only adds headers that are absent. If this
       did not set them, the app's own middleware would re-add
       ``X-Frame-Options: DENY`` and ``frame-ancestors 'none'`` and the proxy
       would appear broken with no error anywhere.

    That third point is the reason this is a function with a docstring and not
    three lines inline: it is a deliberate security decision that looks exactly
    like a mistake.
    """
    # Headers that describe the upstream body or block framing.
    blocklist = {"content-encoding", "content-length",
                 "x-frame-options", "content-security-policy"}
    headers = {k: v for k, v in upstream_headers.items()
               if k.lower() not in blocklist}

    headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    headers["Pragma"] = "no-cache"
    headers["Expires"] = "0"

    # See docstring point 3: these must be set, not merely absent.
    headers["X-Frame-Options"] = "SAMEORIGIN"
    headers["Content-Security-Policy"] = (
        "default-src * 'unsafe-inline' data: blob:; "
        "script-src * 'unsafe-inline' 'unsafe-eval'; "
        "style-src * 'unsafe-inline' blob:; "
        "img-src * data: blob:; "
        "connect-src *; "
        "font-src * data: blob:; "
        "frame-src *; "
        "frame-ancestors *"
    )
    return headers


def rewrite_body(body: bytes, content_type: str, upstream_url: str):
    """Rewrite a body for same-origin embedding, or hand it back untouched.

    HTML gets a ``<base>`` tag and rewritten resource URLs; CSS gets its
    ``url()`` references rewritten. Everything else — images, fonts, JSON — is
    returned as-is, because rewriting it would corrupt it for no benefit.

    Returns bytes, so the caller has one type to deal with.
    """
    if content_type.startswith(_PASSTHROUGH_PREFIXES):
        return body
    text = body.decode("utf-8", errors="replace")
    if "text/html" in content_type:
        text = _rewrite_html(text, upstream_url)
    elif "text/css" in content_type:
        text = _rewrite_css(text, upstream_url)
    return text.encode("utf-8")

async def web_proxy(url: str, request: Request):
    """Fetch the upstream *url* and serve it stripped of iframe blockers.

    The upstream URL comes from the path after ``/proxy/`` so the path tree is
    preserved, which is what makes relative module and CSS URLs resolve through
    the rewrite helpers below.

    Three steps, each in its own function: validate and reconstruct the URL,
    fetch (with the response cache and the transport-failure mapping), then
    build the response headers and rewrite the body. The header policy in
    particular is documented in `build_proxy_headers` because it looks like a
    mistake and is not.
    """
    if not url or not url.strip():
        raise HTTPException(400, "Missing URL in path (use /proxy/{url})")

    # Reconstruct the full upstream URL: path from route + any leftover query
    # params on the proxy request that aren't proxy-internal ones.
    upstream_url = url
    # Forward query params that are NOT consumed by the proxy itself.
    own_params = {"_cb"}  # cache-bust — consumed here, not forwarded
    extra_params = {k: v for k, v in request.query_params.items()
                    if k not in own_params}
    if extra_params:
        qs = urllib.parse.urlencode(extra_params, doseq=True)
        upstream_url = upstream_url + "?" + qs

    if not is_safe_url(upstream_url):
        raise HTTPException(400, "Blocked or invalid URL")

    resp_body, resp_content_type, resp_status, resp_headers = \
        await fetch_upstream(upstream_url)

    headers = build_proxy_headers(resp_headers)
    body = rewrite_body(resp_body, resp_content_type, upstream_url)

    return Response(
        content=body,
        status_code=resp_status,
        headers=headers,
        media_type=resp_content_type,
    )


async def fetch_upstream(upstream_url: str):
    """Fetch an upstream URL through the cache.

    Returns ``(body, content_type, status, headers)``.

    Two things happen here that the route should not have to know about. The
    proxy log is written for **every** outcome, hit or miss, success or
    failure, because a proxy whose hit rate you cannot see is a proxy you
    cannot tune. And transport failures become HTTP codes rather than bubbling
    as httpx exceptions, because the caller is a route and the client deserves
    a 502 or a 504 rather than a stack trace.
    """
    cache = get_proxy_cache()
    proxy_log = get_proxy_log()
    started = time.monotonic()

    cached = cache.get(upstream_url)
    if cached is not None:
        log.debug("proxy cache hit for %s (%d bytes)", upstream_url,
                  len(cached.body))
        proxy_log.record(
            upstream_url,
            status_code=cached.status_code,
            cache_hit=True,
            duration_ms=(time.monotonic() - started) * 1000,
            content_length=len(cached.body),
            content_type=cached.content_type,
        )
        return (cached.body, cached.content_type, cached.status_code,
                cached.headers)


    try:
        async with make_async_client(
            follow_redirects=True,
            timeout=30.0,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
            },
        ) as client:
            upstream = await client.get(upstream_url)

        body = upstream.content
        content_type = upstream.headers.get("content-type", "").lower()
        # Snapshot headers as a plain dict so they're serialisable.
        headers = dict(upstream.headers)

        cache.set(upstream_url, CachedResponse(
            body=body,
            content_type=content_type,
            status_code=upstream.status_code,
            headers=headers,
        ))
        log.debug("proxy cache miss + store for %s (%d bytes)", upstream_url,
                  len(body))
        proxy_log.record(
            upstream_url,
            status_code=upstream.status_code,
            cache_hit=False,
            duration_ms=(time.monotonic() - started) * 1000,
            content_length=len(body),
            content_type=content_type,
        )
        return body, content_type, upstream.status_code, headers

    except httpx.TimeoutException:
        proxy_log.record(
            upstream_url,
            status_code=504,
            cache_hit=False,
            duration_ms=(time.monotonic() - started) * 1000,
            content_length=0,
            error="upstream_timeout",
        )
        raise HTTPException(504, f"Upstream timeout fetching {upstream_url}")
    except httpx.ConnectError:
        proxy_log.record(
            upstream_url,
            status_code=502,
            cache_hit=False,
            duration_ms=(time.monotonic() - started) * 1000,
            content_length=0,
            error="connect_error",
        )
        raise HTTPException(502, f"Could not connect to {upstream_url}")
    except Exception as exc:
        duration_ms = (time.monotonic() - started) * 1000
        log.error("proxy error for %s: %s", upstream_url, exc)
        proxy_log.record(
            upstream_url,
            status_code=502,
            cache_hit=False,
            duration_ms=duration_ms,
            content_length=0,
            error=str(exc),
        )
        raise HTTPException(502, f"Proxy error: {exc}")


# ── URL rewriting helpers ────────────────────────────────────────────────


def _rewrite_html(html: str, original_url: str) -> str:
    """Prepare HTML for same-origin iframe embedding:
    1. Inject ``<base href="original_url">`` for CSS url() / JS fetch().
    2. Rewrite src / href / srcset to path-based proxy URLs.
    3. Inject script shim to fix SPA router path and modulepreload URLs.
    4. Inject devtools instrumentation script (performance, console, network).
    """
    html = _inject_base_tag(html, original_url)
    html = _rewrite_resource_urls(html, original_url)
    html = _inject_spa_shim(html, original_url)
    html = _inject_devtools_script(html, original_url)
    return html


def _proxy_url(url_str: str, base: str) -> str:
    """Wrap a URL in the path-based proxy prefix; resolve relatives first."""
    url_str = url_str.strip()
    if not url_str or url_str.startswith(("data:", "javascript:", "mailto:", "tel:", "#")):
        return url_str
    if _PROXY_PREFIX in url_str:
        return url_str
    if url_str.startswith("//"):
        url_str = "https:" + url_str
    if not url_str.startswith(("http://", "https://")):
        url_str = urljoin(base, url_str)
    return _PROXY_PREFIX + url_str


def _rewrite_resource_urls(html: str, original_url: str) -> str:
    """Rewrite src / href / srcset to path-based proxy URLs."""
    parsed = urlparse(original_url)
    base = original_url.rstrip("/") + "/" if not parsed.path.endswith("/") else original_url

    def _replace_src_href(m):
        before = m.group(1)
        attr = m.group(2)
        quote = m.group(3)
        val = m.group(4)
        return f'{before}{attr}={quote}{_proxy_url(val, base)}{quote}'

    html = re.sub(
        r'(^|[\s>])(src|href)=(["\'])(.*?)\3',
        _replace_src_href,
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    def _replace_srcset(m):
        before = m.group(1)
        quote = m.group(2)
        value = m.group(3)
        tokens = []
        for token in value.split(","):
            token = token.strip()
            if token:
                parts = token.split(None, 1)
                if parts:
                    parts[0] = _proxy_url(parts[0], base)
                tokens.append(" ".join(parts))
        return f'{before}srcset={quote}{", ".join(tokens)}{quote}'

    html = re.sub(
        r'(^|[\s>])srcset=(["\'])(.*?)\2',
        _replace_srcset,
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    return html


def _inject_base_tag(html: str, original_url: str) -> str:
    """Insert ``<base href="original_url">`` right after <head>."""
    parsed = urlparse(original_url)
    base = original_url.rstrip("/") + "/" if not parsed.path.endswith("/") else original_url

    base_tag = f'<base href="{base}">'

    head_match = re.search(r"<head[^>]*>", html, re.IGNORECASE)
    if head_match:
        pos = head_match.end()
        return html[:pos] + base_tag + html[pos:]

    body_match = re.search(r"<body[^>]*>", html, re.IGNORECASE)
    if body_match:
        return html[:body_match.start()] + "<head>" + base_tag + "</head>" + html[body_match.start():]

    return "<head>" + base_tag + "</head>" + html


def _rewrite_css(css: str, css_url: str) -> str:
    """Rewrite url() / @import inside CSS to path-based proxy URLs."""
    css_dir = css_url.rsplit("/", 1)[0] + "/" if "/" in css_url else css_url + "/"

    def _proxy_css_url(url_str: str) -> str:
        url_str = url_str.strip().strip("\"'")
        if not url_str or url_str.startswith(("data:", "#")):
            return url_str
        if url_str.startswith(("http://", "https://")):
            return _proxy_url(url_str, css_dir)
        resolved = urljoin(css_dir, url_str)
        return _proxy_url(resolved, css_dir)

    css = re.sub(
        r'url\(\s*([^\s"\'()]+)\s*\)'
        r'|url\(\s*\'([^\']+)\'\s*\)'
        r'|url\(\s*"([^"]+)"\s*\)',
        lambda m: f'url({_proxy_css_url(m.group(1) or m.group(2) or m.group(3))})',
        css,
    )

    css = re.sub(
        r"""@import\s+['"]([^'"]+)['"]""",
        lambda m: f'@import "{_proxy_css_url(m.group(1))}"',
        css,
    )

    return css


# ── DevTools instrumentation ──────────────────────────────────────────────

_DEVTOOLS_SCRIPT = """
<script>
(function(){
  var TARGET = window.parent;
  if (!TARGET) return;
  var SRC = 'jambu-devtools';
  function send(type, data) {
    try { TARGET.postMessage({ source: SRC, type: type, data: data }, '*'); } catch(e) {}
  }

  /* ── Navigation Timing (on load) ── */
  function captureNavTiming() {
    try {
      var p = performance.getEntriesByType('navigation')[0];
      if (!p) return;
      send('perf:navigation', {
        url: location.href,
        domContentLoaded: p.domContentLoadedEventEnd,
        load: p.loadEventEnd,
        domInteractive: p.domInteractive,
        ttfb: p.responseStart - p.requestStart,
        redirectTime: p.redirectEnd - p.redirectStart,
        dnsTime: p.domainLookupEnd - p.domainLookupStart,
        tcpTime: p.connectEnd - p.connectStart,
        requestTime: p.responseEnd - p.requestStart,
        responseTime: p.responseEnd - p.responseStart,
        transferSize: p.transferSize,
        encodedBodySize: p.encodedBodySize,
        decodedBodySize: p.decodedBodySize,
        type: p.type,
      });
    } catch(e) {}
  }
  if (document.readyState === 'complete') { captureNavTiming(); }
  else { window.addEventListener('load', captureNavTiming); }

  /* ── PerformanceObserver ── */
  try {
    var ro = new PerformanceObserver(function(list) {
      for (var i = 0; i < list.getEntries().length; i++) {
        var e = list.getEntries()[i];
        if (e.entryType === 'largest-contentful-paint') {
          send('perf:lcp', { renderTime: e.renderTime, loadTime: e.loadTime, size: e.size, id: e.id, url: e.url });
        } else if (e.entryType === 'first-contentful-paint') {
          send('perf:fcp', { startTime: e.startTime });
        } else if (e.entryType === 'layout-shift') {
          send('perf:cls', { value: e.value, sources: (e.sources || []).length, hadRecentInput: e.hadRecentInput });
        } else if (e.entryType === 'longtask') {
          send('perf:longtask', { duration: e.duration, startTime: e.startTime, name: e.name });
        }
      }
    });
    ro.observe({ type: 'largest-contentful-paint', buffered: true });
    ro.observe({ type: 'first-contentful-paint', buffered: true });
    ro.observe({ type: 'layout-shift', buffered: true });
    ro.observe({ type: 'longtask', buffered: true });
  } catch(e) {}

  /* ── Resource Timing (network requests via PerformanceObserver) ── */
  try {
    var netObs = new PerformanceObserver(function(list) {
      for (var i = 0; i < list.getEntries().length; i++) {
        var e = list.getEntries()[i];
        send('perf:resource', {
          name: e.name,
          initiatorType: e.initiatorType,
          startTime: e.startTime,
          duration: e.duration,
          dnsStart: e.domainLookupStart,
          dnsEnd: e.domainLookupEnd,
          connectStart: e.connectStart,
          connectEnd: e.connectEnd,
          ttfb: e.responseStart - e.requestStart,
          responseStart: e.responseStart,
          responseEnd: e.responseEnd,
          transferSize: e.transferSize,
          encodedBodySize: e.encodedBodySize,
          decodedBodySize: e.decodedBodySize,
          nextHopProtocol: e.nextHopProtocol,
        });
      }
    });
    netObs.observe({ type: 'resource', buffered: true });
  } catch(e) {}

  try {
    var navObs = new PerformanceObserver(function(list) {
      for (var i = 0; i < list.getEntries().length; i++) {
        var e = list.getEntries()[i];
        send('perf:navigation', {
          url: location.href,
          domContentLoaded: e.domContentLoadedEventEnd,
          load: e.loadEventEnd,
          domInteractive: e.domInteractive,
          ttfb: e.responseStart - e.requestStart,
          dnsTime: e.domainLookupEnd - e.domainLookupStart,
          tcpTime: e.connectEnd - e.connectStart,
          transferSize: e.transferSize,
          decodedBodySize: e.decodedBodySize,
          type: e.type,
        });
      }
    });
    navObs.observe({ type: 'navigation', buffered: true });
  } catch(e) {}

  /* ── Console interception ── */
  (function() {
    var levels = ['log','info','warn','error','debug'];
    for (var i = 0; i < levels.length; i++) {
      (function(lvl) {
        var orig = console[lvl];
        console[lvl] = function() {
          var args = [];
          for (var j = 0; j < arguments.length; j++) {
            try { args.push(typeof arguments[j] === 'object' ? JSON.stringify(arguments[j], null, 2) : String(arguments[j])); }
            catch(e) { args.push(String(arguments[j])); }
          }
          send('console', { level: lvl, message: args.join(' '), timestamp: Date.now() });
          return orig.apply(console, arguments);
        };
      })(levels[i]);
    }
  })();

  /* ── JS Errors ── */
  window.addEventListener('error', function(e) {
    send('error', { message: e.message, filename: e.filename, lineno: e.lineno, colno: e.colno, source: 'onerror' });
  }, true);
  window.addEventListener('unhandledrejection', function(e) {
    send('error', { message: String(e.reason || 'Unknown'), source: 'unhandledrejection', timestamp: Date.now() });
  }, true);
})();
</script>"""


def _inject_devtools_script(html: str, original_url: str) -> str:
    """Inject the devtools instrumentation script before </body>."""
    body_close = re.search(r"</body>", html, re.IGNORECASE)
    if body_close:
        return html[:body_close.start()] + _DEVTOOLS_SCRIPT + html[body_close.start():]
    # Fallback: append before end of html
    html_close = re.search(r"</html>", html, re.IGNORECASE)
    if html_close:
        return html[:html_close.start()] + _DEVTOOLS_SCRIPT + html[html_close.start():]
    return html + _DEVTOOLS_SCRIPT


def _inject_spa_shim(html: str, original_url: str) -> str:
    """Inject a script that fixes SPA router path and modulepreload URLs.

    Two problems solved:

    1. **SPA router 404** — React Router / Vue Router reads
       ``window.location.pathname``, which is ``/proxy/https://original/``
       instead of ``/``.  We call ``history.replaceState`` *before* the SPA
       module loads so the SPA sees ``/`` as the initial route.

    2. **Root-relative modulepreload 404s** — Vite's ``__vitePreload`` helper
       creates ``<link rel="modulepreload" href="/assets/chunk.js">`` which
       resolves to the server origin (``localhost:8001``) instead of going
       through the proxy.  We intercept ``document.createElement('link')`` and
       prefix root-relative ``href`` values with the proxy base.

    3. **Dynamic import discovery** — SPA routing / lazy loading that does
       ``new URL('/assets/', location.origin)`` or hard-coded ``"/assets/"``
       in chunk-loaders gets its base patched at the Navigator API level.
    """
    parsed = urllib.parse.urlparse(original_url)
    base = original_url.rstrip("/") + "/" if not parsed.path.endswith("/") else original_url
    # Proxy path root for this origin (e.g. "/proxy/https://astrogenesis.net")
    proxy_root = _PROXY_PREFIX + original_url.rstrip("/")

    shim = f"""<script>
(function(){{
  var PR = "{proxy_root}";

  /*
   * 1. Fix SPA router — make it see "/" instead of the proxy-prefixed path,
   *    so React Router / Vue Router renders the home route, not a 404.
   *    history.replaceState only changes the URL bar — does NOT reload the
   *    page or affect the proxy content already loaded.
   */
  history.replaceState(history.state, '', '/');

  /*
   * 2. Fix root-relative link hrefs (modulepreload, stylesheet, etc.) that
   *    Vite's __vitePreload creates with href="/assets/...".  These resolve
   *    to the server origin (localhost:8001) instead of through the proxy.
   *
   *    We intercept .appendChild / .insertBefore on <head> and fix the href
   *    property right before the element enters the DOM.  This catches the
   *    actual href property set by Vite (link.href = value), which bypasses
   *    setAttribute interception.
   */
  function fixHref(el) {{
    try {{
      var u = new URL(el.href);
      if (u.origin === location.origin && !u.pathname.startsWith('/proxy/') && u.pathname.indexOf(PR) === -1) {{
        el.href = PR + u.pathname + u.search + u.hash;
      }}
    }} catch(e){{}}
  }}
  var _a = document.head.appendChild.bind(document.head);
  document.head.appendChild = function(el) {{
    if (el.tagName === 'LINK') fixHref(el);
    return _a(el);
  }};
  var _i = document.head.insertBefore.bind(document.head);
  document.head.insertBefore = function(el, ref) {{
    if (el.tagName === 'LINK') fixHref(el);
    return _i(el, ref);
  }};

  /*
   * 3. Property-descriptor patches for Image.src and Link.href.
   *    React sets img.src (= property assignment) which bypases
   *    both setAttribute and createElement interception.
   */
  var _imgSrc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  Object.defineProperty(HTMLImageElement.prototype, 'src', {{
    get: function() {{ return _imgSrc.get.call(this); }},
    set: function(val) {{
      if (typeof val === 'string' && val.charAt(0) === '/' && val.charAt(1) !== '/' && val.indexOf('/proxy/') === -1) {{
        val = PR + val;
      }}
      _imgSrc.set.call(this, val);
    }},
    configurable: true
  }});

  /*
   * 4. createElement shim — patch setAttribute on every JS-created
   *    element.  Catches setAttribute('src'/'href', '/root/rel') calls
   *    that the (captured) prototype patch may miss.
   */
  function fixURL(val) {{
    return (typeof val === 'string' && val.charAt(0) === '/' && val.charAt(1) !== '/' && val.indexOf('/proxy/') === -1) ? PR + val : val;
  }}
  var _ce = document.createElement.bind(document);
  document.createElement = function(tag, opts) {{
    var el = _ce(tag, opts);
    var _sa = el.setAttribute.bind(el);
    el.setAttribute = function(name, val) {{
      if (name === 'src' || name === 'href') val = fixURL(val);
      return _sa(name, val);
    }};
    return el;
  }};
}})();
</script>"""

    # Inject before </head> (right before the first <script module> or at the
    # end of <head>), so the shim runs before the SPA bundle.
    head_close = re.search(r"</head>", html, re.IGNORECASE)
    if head_close:
        return html[:head_close.start()] + shim + html[head_close.start():]

    # Fallback: inject before first script or </body>
    body_close = re.search(r"</body>", html, re.IGNORECASE)
    if body_close:
        return html[:body_close.start()] + shim + html[body_close.start():]

    return shim + html


# ---------------------------------------------------------------------------
# DevTools — proxy request log query API
# ---------------------------------------------------------------------------


@router.get("/devtools/proxy-log")
async def devtools_proxy_log(limit: int = 50):
    """Return the most recent proxy request log entries (newest last).

    Used by the DevTools panel to show what the browser proxy has been
    fetching, whether each request was served from the response cache,
    and how long the upstream round-trip took.
    """
    if limit < 1 or limit > 500:
        raise HTTPException(400, "limit must be between 1 and 500")
    log_ = get_proxy_log()
    entries = log_.recent(limit=limit)
    return {
        "entries": [e.to_dict() for e in entries],
        "count": len(entries),
        "stats": log_.stats(),
    }


@router.delete("/devtools/proxy-log")
async def devtools_proxy_log_clear():
    """Clear the proxy request log. Returns the number of entries dropped."""
    cleared = get_proxy_log().clear()
    return {"cleared": cleared}
