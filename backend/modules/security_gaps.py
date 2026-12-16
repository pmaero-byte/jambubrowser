"""Deterministic security-gap report for an agent-driven browser session.

The scanner is intentionally *not* an LLM. It reads the page the agent is
already looking at, the response headers it already received, and — when
explicitly enabled — a short list of same-origin paths that commonly expose
development artifacts. The output is a structured list of gaps with evidence
and remediation, so a local web-app test can say what is open without asking a
model to guess.

It is not a penetration test. It does not exploit a finding, submit a form,
guess credentials, or probe another origin. Every active request is a GET,
same-origin, and bounded to a fixed path list.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin, urlparse

log = logging.getLogger("jambu.security_gaps")

SEVERITY_WEIGHT = {"critical": 30, "high": 15, "medium": 7, "low": 3, "info": 0}
SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")


@dataclass
class Gap:
    id: str
    severity: str
    title: str
    evidence: str
    remediation: str
    category: str = "web"
    confidence: str = "high"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "severity": self.severity,
            "title": self.title,
            "evidence": self.evidence,
            "remediation": self.remediation,
            "category": self.category,
            "confidence": self.confidence,
        }


@dataclass
class Report:
    url: str = ""
    mode: str = ""
    probe: bool = False
    gaps: list[Gap] = field(default_factory=list)
    openings: list[dict] = field(default_factory=list)
    checked: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def add(self, gap: Gap) -> None:
        if any(existing.id == gap.id for existing in self.gaps):
            return
        self.gaps.append(gap)

    def to_dict(self) -> dict:
        counts = {s: 0 for s in SEVERITY_ORDER}
        for gap in self.gaps:
            counts[gap.severity] = counts.get(gap.severity, 0) + 1
        penalty = sum(SEVERITY_WEIGHT.get(g.severity, 0) for g in self.gaps)
        score = max(0, min(100, 100 - penalty))
        if score >= 90:
            grade = "A"
        elif score >= 80:
            grade = "B"
        elif score >= 70:
            grade = "C"
        elif score >= 60:
            grade = "D"
        else:
            grade = "F"
        gaps = sorted(
            self.gaps,
            key=lambda g: (SEVERITY_ORDER.index(g.severity)
                           if g.severity in SEVERITY_ORDER else 99, g.id),
        )
        return {
            "url": self.url,
            "network_mode": self.mode,
            "probe": self.probe,
            "score": score,
            "grade": grade,
            "counts": counts,
            "gaps": [g.to_dict() for g in gaps],
            "openings": self.openings,
            "checked": self.checked,
            "errors": self.errors,
            "disclaimer": (
                "Deterministic, non-exploiting checks. A finding is a gap to "
                "review, not proof of exploitability; a clean report is not a "
                "security guarantee."
            ),
        }


# ---------------------------------------------------------------------------
# Passive header checks
# ---------------------------------------------------------------------------

def _header_gaps(headers: dict, url: str, report: Report) -> None:
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    https = urlparse(url).scheme == "https"

    csp = h.get("content-security-policy", "")
    if not csp:
        report.add(Gap(
            "csp.missing", "high", "No Content-Security-Policy",
            "The document response has no Content-Security-Policy header.",
            "Add a restrictive CSP (default-src 'self'; object-src 'none'; "
            "base-uri 'self'; frame-ancestors 'none') and test it against the app.",
            "headers",
        ))
        if "x-frame-options" not in h:
            report.add(Gap(
                "clickjacking.missing", "medium",
                "No clickjacking protection",
                "Neither CSP frame-ancestors nor X-Frame-Options is present.",
                "Set frame-ancestors 'none' (or X-Frame-Options: DENY).",
                "headers",
            ))
    else:
        if "unsafe-inline" in csp or "unsafe-eval" in csp:
            report.add(Gap(
                "csp.unsafe", "medium",
                "CSP allows unsafe-inline or unsafe-eval",
                "The CSP contains 'unsafe-inline' or 'unsafe-eval'.",
                "Remove unsafe directives; use nonces or hashes for inline scripts.",
                "headers",
            ))
        if "frame-ancestors" not in csp and "x-frame-options" not in h:
            report.add(Gap(
                "clickjacking.missing", "medium",
                "No clickjacking protection",
                "Neither CSP frame-ancestors nor X-Frame-Options is present.",
                "Set frame-ancestors 'none' (or X-Frame-Options: DENY).",
                "headers",
            ))

    if https and "strict-transport-security" not in h:
        report.add(Gap(
            "hsts.missing", "medium", "No HSTS header",
            "An HTTPS response has no Strict-Transport-Security header.",
            "Add Strict-Transport-Security: max-age=31536000; includeSubDomains.",
            "headers",
        ))
    elif "strict-transport-security" in h:
        hsts = h["strict-transport-security"].lower()
        try:
            max_age = int(hsts.split("max-age=")[1].split(";")[0].strip())
        except (IndexError, ValueError):
            max_age = 0
        if max_age < 15552000:
            report.add(Gap(
                "hsts.short", "low", "HSTS max-age is short",
                f"Strict-Transport-Security max-age is {max_age} seconds.",
                "Use max-age=31536000 (one year) once HTTPS is stable.",
                "headers",
            ))

    if "x-content-type-options" not in h:
        report.add(Gap(
            "nosniff.missing", "low", "No X-Content-Type-Options",
            "The document response has no X-Content-Type-Options header.",
            "Add X-Content-Type-Options: nosniff.",
            "headers",
        ))
    if "referrer-policy" not in h:
        report.add(Gap(
            "referrer.missing", "low", "No Referrer-Policy",
            "The document response has no Referrer-Policy header.",
            "Add Referrer-Policy: strict-origin-when-cross-origin (or stricter).",
            "headers",
        ))
    if "permissions-policy" not in h:
        report.add(Gap(
            "permissions.missing", "low", "No Permissions-Policy",
            "The document response has no Permissions-Policy header.",
            "Disable unused capabilities (camera, microphone, geolocation) explicitly.",
            "headers",
        ))

    acao = h.get("access-control-allow-origin", "")
    acac = h.get("access-control-allow-credentials", "").lower()
    if acao == "*" and acac == "true":
        report.add(Gap(
            "cors.wildcard_credentials", "high",
            "CORS allows any origin with credentials",
            "Access-Control-Allow-Origin: * with Allow-Credentials: true.",
            "Echo only an allowlisted origin and never combine '*' with credentials.",
            "headers",
        ))
    elif acao == "*":
        report.add(Gap(
            "cors.wildcard", "low", "CORS allows any origin",
            "Access-Control-Allow-Origin: * on the document response.",
            "Restrict CORS to the origins that need it if the response carries data.",
            "headers",
        ))

    for header in ("server", "x-powered-by"):
        if h.get(header):
            report.add(Gap(
                f"disclosure.{header}", "info", f"Technology disclosure in {header}",
                f"{header}: {h[header][:80]}",
                "Remove or minimise version-revealing headers at the proxy.",
                "headers",
            ))


def _cookie_gaps(cookies: list[dict], url: str, report: Report) -> None:
    https = urlparse(url).scheme == "https"
    for cookie in cookies or []:
        name = str(cookie.get("name") or "")
        if not name:
            continue
        if https and not cookie.get("secure"):
            report.add(Gap(
                f"cookie.{name}.secure", "medium",
                f"Cookie '{name}' is not Secure",
                f"Cookie {name!r} is sent without the Secure flag on an HTTPS app.",
                "Set Secure on session cookies.",
                "cookies",
            ))
        if not cookie.get("httpOnly"):
            report.add(Gap(
                f"cookie.{name}.httponly", "low",
                f"Cookie '{name}' is readable by JavaScript",
                f"Cookie {name!r} does not set HttpOnly.",
                "Set HttpOnly on cookies that do not need JavaScript access.",
                "cookies",
            ))
        same_site = str(cookie.get("sameSite") or "").lower()
        if same_site in ("", "none"):
            report.add(Gap(
                f"cookie.{name}.samesite", "medium",
                f"Cookie '{name}' has no SameSite protection",
                f"Cookie {name!r} has SameSite={same_site or 'unset'}.",
                "Use SameSite=Lax or Strict for session cookies; None requires Secure.",
                "cookies",
            ))


# ---------------------------------------------------------------------------
# DOM checks (self-contained; runs in the page)
# ---------------------------------------------------------------------------

DOM_JS = """
() => {
  const absolute = (u) => { try { return new URL(u, location.href).href; } catch (e) { return u; } };
  const forms = Array.from(document.forms).map((f) => ({
    action: f.getAttribute('action') || '',
    method: (f.getAttribute('method') || 'get').toLowerCase(),
    hasPassword: !!f.querySelector('input[type="password"]'),
    hasCsrf: Array.from(f.querySelectorAll('input[type="hidden"]')).some((i) =>
      /csrf|token|authenticity/i.test((i.name || '') + ' ' + (i.id || ''))),
    passwordAutocomplete: Array.from(f.querySelectorAll('input[type="password"]'))
      .map((i) => i.getAttribute('autocomplete') || '')
  }));
  const links = Array.from(document.querySelectorAll('a[href]'));
  const resources = Array.from(document.querySelectorAll('[src], [href]'))
    .map((el) => absolute(el.getAttribute('src') || el.getAttribute('href') || ''))
    .filter((u) => u.startsWith('http'));
  const mixed = Array.from(new Set(resources.filter((u) =>
    location.protocol === 'https:' && u.startsWith('http:'))));
  const inlineHandlers = Array.from(document.querySelectorAll('*')).filter((el) =>
    Array.from(el.attributes).some((a) => /^on/i.test(a.name))).length;
  const jsHrefs = links.filter((a) => (a.getAttribute('href') || '').toLowerCase().startsWith('javascript:')).length;
  const blankNoOpener = links.filter((a) => a.target === '_blank'
    && !/(^|\\s)noopener(\\s|$)/i.test(a.rel || '')).length;
  const unsandboxedIframes = Array.from(document.querySelectorAll('iframe'))
    .filter((f) => !f.hasAttribute('sandbox')).length;
  const storage = [];
  try {
    for (const k of Object.keys(localStorage)) {
      if (/token|jwt|secret|password|key/i.test(k)) storage.push('localStorage:' + k);
    }
  } catch (e) {}
  try {
    for (const k of Object.keys(sessionStorage)) {
      if (/token|jwt|secret|password|key/i.test(k)) storage.push('sessionStorage:' + k);
    }
  } catch (e) {}
  return {
    url: location.href, title: document.title,
    forms, mixed, inlineHandlers, jsHrefs, blankNoOpener,
    unsandboxedIframes, storage,
    passwordInputs: document.querySelectorAll('input[type="password"]').length,
    cookieLength: (document.cookie || '').length
  };
}
"""


def _dom_gaps(dom: dict, url: str, report: Report) -> None:
    scheme = urlparse(url).scheme
    for index, form in enumerate(dom.get("forms") or []):
        action = str(form.get("action") or "")
        method = str(form.get("method") or "get").lower()
        if form.get("hasPassword"):
            target = action or url
            if target.startswith("http:"):
                report.add(Gap(
                    f"form.{index}.password_http", "critical",
                    "Password form submits over plain HTTP",
                    f"Form {index} posts a password field to {target[:120]}.",
                    "Serve the form and its action over HTTPS only.",
                    "forms",
                ))
            if method == "get":
                report.add(Gap(
                    f"form.{index}.password_get", "high",
                    "Password form uses GET",
                    f"Form {index} has a password field and method=get.",
                    "Use method=post over HTTPS so credentials do not enter URLs/logs.",
                    "forms",
                ))
            autocomplete = [a.lower() for a in form.get("passwordAutocomplete") or []]
            if autocomplete and not any(a in ("current-password", "new-password") for a in autocomplete):
                report.add(Gap(
                    f"form.{index}.autocomplete", "low",
                    "Password field has an unusual autocomplete value",
                    f"Form {index} password autocomplete={autocomplete}.",
                    "Use autocomplete=current-password or new-password.",
                    "forms",
                ))
        if method == "post" and not form.get("hasCsrf"):
            report.add(Gap(
                f"form.{index}.csrf", "medium",
                "POST form has no obvious CSRF token",
                f"Form {index} has no hidden field matching csrf/token/authenticity.",
                "Verify a per-session CSRF token (or SameSite + origin checks); this is a heuristic.",
                "forms",
                confidence="medium",
            ))

    if dom.get("passwordInputs"):
        if scheme == "http":
            report.add(Gap(
                "page.password_http", "high",
                "Password field on an HTTP page",
                f"{dom.get('passwordInputs')} password input(s) on {url[:120]}.",
                "Use HTTPS for any page that accepts credentials; localhost is a dev exception.",
                "forms",
            ))

    mixed = dom.get("mixed") or []
    if mixed:
        report.add(Gap(
            "mixed_content", "high", "Mixed content on an HTTPS page",
            f"{len(mixed)} http:// resource(s), e.g. {mixed[0][:120]}",
            "Load every subresource over HTTPS (or relative).",
            "dom",
        ))

    if dom.get("inlineHandlers"):
        report.add(Gap(
            "dom.inline_handlers", "medium", "Inline event handlers present",
            f"{dom['inlineHandlers']} element(s) carry on* attributes.",
            "Move handlers to scripts and enforce a CSP without unsafe-inline.",
            "dom",
        ))
    if dom.get("jsHrefs"):
        report.add(Gap(
            "dom.javascript_href", "medium", "javascript: links present",
            f"{dom['jsHrefs']} anchor(s) use javascript: URLs.",
            "Use event listeners instead of javascript: URLs.",
            "dom",
        ))
    if dom.get("blankNoOpener"):
        report.add(Gap(
            "dom.blank_noopener", "low", "target=_blank without noopener",
            f"{dom['blankNoOpener']} link(s) open a new tab without rel=noopener.",
            "Add rel=\"noopener noreferrer\" to external target=_blank links.",
            "dom",
        ))
    if dom.get("unsandboxedIframes"):
        report.add(Gap(
            "dom.iframe_sandbox", "medium", "Iframes without sandbox",
            f"{dom['unsandboxedIframes']} iframe(s) have no sandbox attribute.",
            "Sandbox third-party frames and grant only the capabilities they need.",
            "dom",
        ))

    storage = dom.get("storage") or []
    if storage:
        report.add(Gap(
            "storage.token", "high", "Credential-like values in web storage",
            "Keys: " + ", ".join(str(s) for s in storage[:8]),
            "Prefer HttpOnly cookies for session tokens; never persist long-lived secrets in localStorage.",
            "storage",
        ))
    if dom.get("cookieLength"):
        report.add(Gap(
            "cookie.js_readable", "low", "Cookies are readable from JavaScript",
            "document.cookie is non-empty; at least one cookie lacks HttpOnly.",
            "Mark session cookies HttpOnly unless the client must read them.",
            "cookies",
        ))


# ---------------------------------------------------------------------------
# Active, same-origin probes (explicit opt-in)
# ---------------------------------------------------------------------------

PROBES = (
    # path, severity if exposed, title, body markers
    ("/.env", "critical", "Environment file exposed",
     ("=", "SECRET", "TOKEN", "PASSWORD", "KEY")),
    ("/.git/config", "critical", "Git configuration exposed", ("[core]", "repositoryformatversion")),
    ("/actuator/env", "high", "Spring Actuator environment exposed", ("propertySources", "activeProfiles")),
    ("/server-status", "high", "Server status page exposed", ("Apache Server Status", "Server Status")),
    ("/swagger.json", "medium", "API documentation exposed", ('"swagger"', '"openapi"')),
    ("/openapi.json", "medium", "API documentation exposed", ('"openapi"', '"paths"')),
    ("/api-docs", "low", "API documentation path available", ("swagger", "openapi")),
    ("/package.json", "low", "Package manifest exposed", ('"name"', '"dependencies"')),
)


def _origin(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


async def _probe(session, report: Report, base: str) -> None:
    for path, severity, title, markers in PROBES:
        url = urljoin(base, path)
        try:
            response = await session._call_optional(
                "http_request", "GET", url, timeout_ms=5000,
            )
        except Exception as exc:
            report.errors.append(f"{path}: {type(exc).__name__}")
            continue
        status = int(response.get("status") or 0)
        if response.get("blocked"):
            continue
        if status != 200:
            continue
        text = str(response.get("text") or "")[:4000]
        if not any(marker in text for marker in markers):
            continue
        report.openings.append({
            "path": path,
            "status": status,
            "bytes": len(text),
            "sample": text[:160].replace("\n", " "),
        })
        report.add(Gap(
            f"exposed.{path.strip('/').replace('/', '.').lstrip('.')}", severity, title,
            f"GET {path} returned 200 with expected content markers.",
            "Remove the file/endpoint from the production build, or block it at the server.",
            "exposure",
        ))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def scan(session, *, probe: Optional[bool] = None) -> dict:
    """Scan the session's current page and return a structured gap report.

    ``probe=None`` enables active same-origin probes only when the session is
    in an offline/local egress mode (the local-app case). Pass ``False`` to
    force passive-only, or ``True`` to probe in an explicitly authorized test.
    """
    mode = "unknown"
    try:
        info = session.info() if callable(getattr(session, "info", None)) else {}
        mode = (info.get("network_policy") or {}).get("network_mode") or mode
    except Exception:
        log.debug("security-gap session info lookup failed", exc_info=True)
    if probe is None:
        probe = mode in ("offline", "local")

    report = Report(url=getattr(session, "last_url", "") or "", mode=mode,
                    probe=bool(probe))
    report.checked["passive_headers"] = True
    report.checked["dom"] = True
    report.checked["active_probes"] = bool(probe)

    # 1. Response headers + cookies via the browser context.
    try:
        page = getattr(session, "page", None)
        inner = getattr(page, "_page", None)
        context = getattr(inner, "context", None)
        response = await session._call_optional(
            "http_request", "GET", report.url, timeout_ms=5000,
        )
        if response and not response.get("error"):
            _header_gaps(response.get("headers") or {}, report.url, report)
        if context is not None:
            try:
                cookies = await context.cookies()
            except Exception:
                cookies = []
            _cookie_gaps(cookies, report.url, report)
    except Exception as exc:
        report.errors.append(f"headers: {type(exc).__name__}: {exc}"[:200])

    # 2. DOM checks.
    try:
        dom = await page.evaluate(DOM_JS) if page is not None else {}
        if isinstance(dom, dict):
            report.url = dom.get("url") or report.url
            _dom_gaps(dom, report.url, report)
    except Exception as exc:
        report.errors.append(f"dom: {type(exc).__name__}: {exc}"[:200])

    # 3. Active, same-origin probes.
    if probe and report.url:
        await _probe(session, report, _origin(report.url))

    return report.to_dict()
