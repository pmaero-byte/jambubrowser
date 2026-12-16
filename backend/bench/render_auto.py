"""Hermetic fixtures and runner for the ``render=auto`` SPA benchmark.

Serves a static article control and a JavaScript-only SPA shell on a loopback
HTTP server, then compares ``render=never|auto|always`` through the real
fetcher + deterministic extractor. Quality is whether the case's required
content marker appears in the extracted Markdown; latency is measured around
both fetch and extraction. No external network is used.
"""
from __future__ import annotations

import logging
import statistics
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Sequence

log = logging.getLogger("jambu.bench.render_auto")

HTTP_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}

_SPA_FILLER = "/* client bundle boundary */\n" + ("// hydration payload\n" * 60)

SPA_SHELL = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>SPA Fixture</title></head>
<body>
<div id="root"></div>
<script>{_SPA_FILLER}
(function () {{
  var root = document.getElementById("root");
  var article = document.createElement("article");
  var h1 = document.createElement("h1");
  h1.textContent = "Rendered SPA Report";
  var p = document.createElement("p");
  p.textContent = "Recovered JavaScript-rendered code: SPA-CODE-42. "
    + "This paragraph only exists after client-side hydration; it is long "
    + "enough to prove that the browser executed the page script before extraction.";
  article.appendChild(h1);
  article.appendChild(p);
  root.appendChild(article);
}})();
</script>
</body></html>
"""

SPA_MARKER = "SPA-CODE-42"
SPA_TITLE_MARKER = "Rendered SPA Report"

STATIC_ARTICLE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Static Article</title></head>
<body><main><article>
<h1>Static Article Control</h1>
<p>This static article contains enough genuine prose to be readable without a
browser. Its grader marker is STATIC-GRADE-9. The fetcher's auto policy should
leave this page on the deterministic HTTP path and never launch Chromium for it.</p>
<p>Additional prose ensures the readable-text threshold is comfortably crossed,
so looks_js_shell reports false and repeated extraction stays cheap.</p>
</article></main></body></html>
"""

STATIC_MARKER = "STATIC-GRADE-9"

SHADOW_TEMPLATE_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Shadow Panel</title></head>
<body>
<main>
<h1>Shadow Panel Host</h1>
<template shadowrootmode="open">
  <p>Declarative shadow DOM notice: SHADOW-VISIBLE-7. This paragraph is rendered
  inside the host's shadow root, so static extraction exposes it while skipping
  inert template elements that are never rendered.</p>
  <button type="button">Approve shadow action</button>
</template>
<template><p>INERT-TEMPLATE-SECRET should never be extracted.</p></template>
</main>
</body></html>
"""

SHADOW_MARKER = "SHADOW-VISIBLE-7"

PAGES = {
    "/static": ("static_article", STATIC_ARTICLE, STATIC_MARKER),
    "/spa": ("spa_shell", SPA_SHELL, SPA_MARKER),
    "/shadow": ("shadow_template", SHADOW_TEMPLATE_PAGE, SHADOW_MARKER),
}


class RenderFixtureServer:
    """Tiny loopback HTTP server for the render benchmark/tests."""

    def __init__(self) -> None:
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.base_url = ""

    def start(self) -> "RenderFixtureServer":
        pages = PAGES

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - stdlib naming
                path = self.path.split("?", 1)[0]
                entry = pages.get(path)
                if entry is None:
                    body = b"<h1>Not found</h1>"
                    self.send_response(404)
                else:
                    body = entry[1].encode("utf-8")
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                for key, value in HTTP_HEADERS.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):  # noqa: A002
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address[:2]
        self.base_url = f"http://{host}:{port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def __enter__(self) -> "RenderFixtureServer":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def _percentile(samples: Sequence[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(float(ordered[idx]), 1)


async def run_render_benchmark(
    *,
    iterations: int = 3,
    modes: Sequence[str] = ("never", "auto", "always"),
    cases: Sequence[str] = ("static_article", "spa_shell"),
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Measure fetch+extract latency and marker recovery per mode/case."""
    from backend.modules.browser import close_shared_browser
    from backend.modules.fetcher import fetch_page
    from backend.modules.web_extract import extract_web_page

    selected_paths = [p for p, (name, _h, _m) in PAGES.items() if name in cases]
    if not selected_paths:
        raise ValueError("no matching benchmark cases")
    server = RenderFixtureServer().start()
    rows: List[Dict[str, Any]] = []
    started = time.perf_counter()
    try:
        for path in selected_paths:
            case_name, _html, marker = PAGES[path]
            url = server.url(path)
            for mode in modes:
                samples: List[float] = []
                last: Dict[str, Any] = {}
                for i in range(max(1, int(iterations))):
                    t0 = time.perf_counter()
                    fetched = await fetch_page(url, render=mode)
                    extracted = extract_web_page(
                        fetched.get("body") or "", url, scrub_pii=False,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    samples.append(elapsed_ms)
                    markdown = str(extracted.get("markdown") or "")
                    last = {
                        "transport": fetched.get("transport"),
                        "rendered": bool(fetched.get("rendered")),
                        "marker_found": marker in markdown,
                        "title_found": (
                            SPA_TITLE_MARKER in markdown
                            if case_name == "spa_shell" else True
                        ),
                        "markdown_tokens": extracted.get("tokens", {}).get("markdown"),
                        "note": fetched.get("note") or "",
                    }
                row = {
                    "case": case_name, "mode": mode, "url": path,
                    "iterations": len(samples),
                    "latency_ms_p50": _percentile(samples, 50),
                    "latency_ms_p95": _percentile(samples, 95),
                    "latency_ms_mean": round(statistics.mean(samples), 1),
                    **last,
                }
                rows.append(row)
                if progress is not None:
                    progress(row)
    finally:
        try:
            await close_shared_browser()
        except Exception:  # noqa: BLE001 - teardown is best-effort
            log.debug("shared browser close failed after render benchmark", exc_info=True)
        server.stop()
    total_ms = round((time.perf_counter() - started) * 1000.0, 1)
    return {
        "mode": "render_benchmark",
        "iterations": max(1, int(iterations)),
        "cases": rows,
        "summary": {
            "rows": len(rows),
            "total_ms": total_ms,
            "quality_full": sum(1 for r in rows if r["marker_found"]),
            "auto_static_http": any(
                r["case"] == "static_article" and r["mode"] == "auto"
                and r["transport"] == "http" and not r["rendered"]
                for r in rows
            ),
            "auto_spa_browser": any(
                r["case"] == "spa_shell" and r["mode"] == "auto"
                and r["transport"] == "browser" and r["rendered"]
                and r["marker_found"]
                for r in rows
            ),
        },
    }


def format_report(report: Dict[str, Any]) -> str:
    lines = [
        "# render=auto SPA benchmark (local loopback harness)",
        "",
    ]
    rows = report.get("cases") or []
    if rows:
        lines.append(
            "| Case | Mode | Transport | Rendered | Marker | Tokens | p50 ms | p95 ms |"
        )
        lines.append("|---|---|---|---|---|---|---|---|")
        for r in rows:
            lines.append(
                f"| {r['case']} | {r['mode']} | {r['transport']} | "
                f"{'yes' if r['rendered'] else 'no'} | "
                f"{'✓' if r['marker_found'] else '✗'} | "
                f"{r['markdown_tokens']} | {r['latency_ms_p50']} | "
                f"{r['latency_ms_p95']} |"
            )
    summary = report.get("summary") or {}
    lines.extend([
        "",
        f"- rows: {summary.get('rows', 0)} · total: {summary.get('total_ms', 0)} ms",
        f"- static `auto` stayed on HTTP: {summary.get('auto_static_http')}",
        f"- SPA `auto` rendered + marker recovered: {summary.get('auto_spa_browser')}",
    ])
    return "\n".join(lines)
