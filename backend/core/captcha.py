"""Pluggable CAPTCHA / edge challenge verification for OAuth abuse protection.

Built-in HTTP verifiers support Cloudflare Turnstile, hCaptcha and Google
reCAPTCHA siteverify APIs (verify URL override supported for local mock
servers with explicit HTTP opt-in). ``module:attr`` loads duck-typed verifier
objects/factories implementing ``name``, ``verify``, ``render_html`` and
``status``. Secrets are only sent in POST bodies to the verify endpoint and
are never included in status output or error messages.
"""
from __future__ import annotations

import html
import importlib
import json
import math
import os
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

DEFAULT_CAPTCHA_TIMEOUT = 5.0
MIN_CAPTCHA_TIMEOUT = 0.5
MAX_CAPTCHA_TIMEOUT = 30.0
MAX_CAPTCHA_TOKEN_LENGTH = 4096
MAX_CAPTCHA_RESPONSE_BYTES = 64 * 1024

CAPTCHA_PROVIDERS = {
    "turnstile": {
        "verify_url": (
            "https://challenges.cloudflare.com/turnstile/v0/siteverify"
        ),
        "script_url": (
            "https://challenges.cloudflare.com/turnstile/v0/api.js"
        ),
        "response_field": "cf-turnstile-response",
        "widget_class": "cf-turnstile",
    },
    "hcaptcha": {
        "verify_url": "https://api.hcaptcha.com/siteverify",
        "script_url": "https://js.hcaptcha.com/1/api.js",
        "response_field": "h-captcha-response",
        "widget_class": "h-captcha",
    },
    "recaptcha": {
        "verify_url": "https://www.google.com/recaptcha/api/siteverify",
        "script_url": "https://www.google.com/recaptcha/api.js",
        "response_field": "g-recaptcha-response",
        "widget_class": "g-recaptcha",
    },
}


class CaptchaError(RuntimeError):
    """Raised when CAPTCHA configuration or verification fails."""


def normalize_captcha_policy(
    *, expected_hostnames: Any = None, expected_action: Any = None,
    min_score: Any = None,
) -> dict[str, Any]:
    """Validate and normalize expected hostname/action/score response policy."""
    raw_hosts: list[Any]
    if expected_hostnames is None:
        raw_hosts = []
    elif isinstance(expected_hostnames, str):
        raw_hosts = expected_hostnames.split(",")
    elif isinstance(expected_hostnames, (list, tuple)):
        raw_hosts = list(expected_hostnames)
    else:
        raise CaptchaError(
            "expected CAPTCHA hostname must be a string or list"
        )
    normalized_hosts: list[str] = []
    provided_hosts = [item for item in raw_hosts if str(item or "").strip()]
    if raw_hosts and not provided_hosts:
        raise CaptchaError("expected CAPTCHA hostnames list is empty")
    for raw in provided_hosts:
        host = str(raw).strip().lower().rstrip(".")
        if (
            not host or len(host) > 253 or ".." in host
            or host.startswith(".") or host.endswith(".")
            or any(
                ch not in "abcdefghijklmnopqrstuvwxyz0123456789.-"
                for ch in host
            )
        ):
            raise CaptchaError(
                f"invalid expected CAPTCHA hostname: {raw!r}"
            )
        if host not in normalized_hosts:
            normalized_hosts.append(host)
    action: Optional[str] = None
    if expected_action is not None:
        text = str(expected_action).strip()
        if text:
            if len(text) > 256 or any(
                ord(ch) < 32 or ord(ch) == 127 for ch in text
            ):
                raise CaptchaError("invalid expected CAPTCHA action")
            action = text
    min_score_value: Optional[float] = None
    if min_score is not None and str(min_score).strip() != "":
        if isinstance(min_score, bool):
            raise CaptchaError(
                "JAMBU_OAUTH_CAPTCHA_MIN_SCORE must be between 0.0 and 1.0"
            )
        try:
            score = float(min_score)
        except (TypeError, ValueError) as exc:
            raise CaptchaError(
                "JAMBU_OAUTH_CAPTCHA_MIN_SCORE must be numeric"
            ) from exc
        if not math.isfinite(score) or not 0.0 <= score <= 1.0:
            raise CaptchaError(
                "JAMBU_OAUTH_CAPTCHA_MIN_SCORE must be between 0.0 and 1.0"
            )
        min_score_value = score
    return {
        "expected_hostnames": normalized_hosts,
        "expected_action": action,
        "min_score": min_score_value,
    }


def parse_captcha_policy_from_env() -> dict[str, Any]:
    """Parse expected hostname/action/min-score response policy env vars."""
    hosts_raw = os.environ.get("JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME")
    if hosts_raw is not None and not hosts_raw.strip():
        hosts_raw = None
    action_raw = os.environ.get("JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION")
    if action_raw is not None and not action_raw.strip():
        action_raw = None
    score_raw = os.environ.get("JAMBU_OAUTH_CAPTCHA_MIN_SCORE")
    if score_raw is not None and not score_raw.strip():
        score_raw = None
    return normalize_captcha_policy(
        expected_hostnames=hosts_raw,
        expected_action=action_raw,
        min_score=score_raw,
    )


def validate_captcha_policy(
    payload: Mapping[str, Any], policy: Optional[Mapping[str, Any]],
) -> bool:
    """Validate hostname/action/score fields in a verification result payload."""
    if not policy:
        return True
    expected_hosts = policy.get("expected_hostnames") or []
    if expected_hosts:
        host = payload.get("hostname")
        if not isinstance(host, str) or not host.strip():
            return False
        if host.strip().lower().rstrip(".") not in expected_hosts:
            return False
    expected_action = policy.get("expected_action")
    if expected_action is not None:
        if payload.get("action") != expected_action:
            return False
    min_score = policy.get("min_score")
    if min_score is not None:
        score = payload.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            return False
        score_val = float(score)
        if not math.isfinite(score_val) or score_val < float(min_score):
            return False
    return True


class CaptchaVerifier(ABC):
    """Interface for pluggable CAPTCHA/edge verifier implementations."""

    name: str = "captcha"

    @abstractmethod
    def verify(
        self, token: str, *, remote_ip: str = "", scope: str = "",
    ) -> Any:
        """Verify *token* for *remote_ip*/*scope*; truthy/bool or dict success."""

    @abstractmethod
    def render_html(self) -> str:
        """Return HTML widget/script fragment to include in protected forms."""

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Return non-secret provider status metadata."""


def _truthy_env(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _validate_verify_url(url: str, allow_http: bool) -> None:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme == "https" and parsed.hostname:
        return
    if allow_http and parsed.scheme == "http" and parsed.hostname:
        return
    raise CaptchaError(
        "CAPTCHA verify URL must use https:// (or http:// only with "
        "JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP=1)"
    )


def _http_post_form(
    url: str, fields: dict[str, str], timeout: float, max_bytes: int,
    *, allow_http: bool = False,
) -> dict[str, Any]:
    _validate_verify_url(url, allow_http)
    data = urllib.parse.urlencode(fields).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, method="POST", headers={
            "User-Agent": "Jambubrowser-CAPTCHA/1.0",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise CaptchaError(
                    f"CAPTCHA verification HTTP status {status}"
                )
            final_url = getattr(response, "geturl", lambda: url)()
            _validate_verify_url(str(final_url), allow_http)
            body = response.read(max_bytes + 1)
    except CaptchaError:
        raise
    except Exception as exc:  # noqa: BLE001 - network/timeout failure
        raise CaptchaError(
            f"CAPTCHA verification request failed: {str(exc)[:160]}"
        ) from exc
    if len(body) > max_bytes:
        raise CaptchaError("CAPTCHA verification response too large")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaptchaError(
            "CAPTCHA verification returned invalid JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise CaptchaError(
            "CAPTCHA verification response must be an object"
        )
    return payload


class HttpCaptchaVerifier(CaptchaVerifier):
    """Built-in Turnstile/hCaptcha/reCAPTCHA HTTP siteverify verifier."""

    kind = "http"
    policy_enforced = True

    def __init__(
        self, *, provider: str, site_key: str, secret: str,
        verify_url: Optional[str] = None,
        timeout: float = DEFAULT_CAPTCHA_TIMEOUT,
        allow_http: bool = False,
        expected_hostnames: Any = None,
        expected_action: Any = None,
        min_score: Any = None,
    ):
        """Validate provider, public/secret keys, verify URL, timeout/policy."""
        provider_key = str(provider or "").strip().lower()
        if provider_key not in CAPTCHA_PROVIDERS:
            raise CaptchaError(
                f"unknown CAPTCHA provider {provider!r}; use turnstile, "
                "hcaptcha, recaptcha, or module:attr"
            )
        spec = CAPTCHA_PROVIDERS[provider_key]
        self.provider = provider_key
        self.name = provider_key
        self.site_key = str(site_key or "").strip()
        if not self.site_key:
            raise CaptchaError("JAMBU_OAUTH_CAPTCHA_SITE_KEY is required")
        self.secret = str(secret or "").strip()
        if not self.secret:
            raise CaptchaError("JAMBU_OAUTH_CAPTCHA_SECRET is required")
        self.verify_url = str(
            verify_url or spec["verify_url"]
        ).strip() or str(spec["verify_url"])
        self.allow_http = bool(allow_http)
        _validate_verify_url(self.verify_url, self.allow_http)
        try:
            timeout_val = float(timeout)
        except (TypeError, ValueError) as exc:
            raise CaptchaError(
                "JAMBU_OAUTH_CAPTCHA_TIMEOUT must be numeric"
            ) from exc
        if not MIN_CAPTCHA_TIMEOUT <= timeout_val <= MAX_CAPTCHA_TIMEOUT:
            raise CaptchaError(
                f"JAMBU_OAUTH_CAPTCHA_TIMEOUT must be between "
                f"{MIN_CAPTCHA_TIMEOUT} and {MAX_CAPTCHA_TIMEOUT} seconds"
            )
        self.timeout = timeout_val
        self.response_field = str(spec["response_field"])
        self.script_url = str(spec["script_url"])
        self.widget_class = str(spec["widget_class"])
        self.policy = normalize_captcha_policy(
            expected_hostnames=expected_hostnames,
            expected_action=expected_action,
            min_score=min_score,
        )

    def verify(
        self, token: str, *, remote_ip: str = "", scope: str = "",
    ) -> bool:
        """POST token/secret/remoteip to siteverify and enforce response policy."""
        if not isinstance(token, str):
            return False
        tok = token.strip()
        if not tok or len(tok) > MAX_CAPTCHA_TOKEN_LENGTH:
            return False
        fields = {"secret": self.secret, "response": tok}
        ip_value = str(remote_ip or "").strip()[:64]
        if ip_value:
            fields["remoteip"] = ip_value
        payload = _http_post_form(
            self.verify_url, fields, self.timeout,
            MAX_CAPTCHA_RESPONSE_BYTES, allow_http=self.allow_http,
        )
        return payload.get("success") is True and validate_captcha_policy(
            payload, self.policy,
        )

    def render_html(self) -> str:
        """Return provider widget div and script tag with escaped site key."""
        site = html.escape(self.site_key, quote=True)
        script = html.escape(self.script_url, quote=True)
        action_attr = ""
        if (
            self.provider == "turnstile"
            and self.policy.get("expected_action") is not None
        ):
            action = html.escape(
                str(self.policy["expected_action"]), quote=True,
            )
            action_attr = f' data-action="{action}"'
        return (
            f'<div class="{self.widget_class}" data-sitekey="{site}"'
            f"{action_attr}></div>"
            f'<script src="{script}" async defer></script>'
        )

    def status(self) -> dict[str, Any]:
        """Return non-secret provider metadata and response policy fields."""
        return {
            "name": self.name,
            "kind": self.kind,
            "provider": self.provider,
            "site_key_configured": bool(self.site_key),
            "secret_configured": bool(self.secret),
            "verify_url": self.verify_url,
            "response_field": self.response_field,
            "timeout": self.timeout,
            "allow_http": self.allow_http,
            "expected_hostnames": list(self.policy["expected_hostnames"]),
            "expected_action": self.policy["expected_action"],
            "min_score": self.policy["min_score"],
        }


def validate_captcha_verifier(verifier: Any) -> CaptchaVerifier:
    """Validate a duck-typed module CAPTCHA verifier object."""
    if verifier is None:
        raise CaptchaError("CAPTCHA verifier is None")
    for method in ("verify", "render_html", "status"):
        if not callable(getattr(verifier, method, None)):
            raise CaptchaError(
                f"CAPTCHA verifier missing required method: {method}"
            )
    name = getattr(verifier, "name", None)
    if not isinstance(name, str) or not name.strip():
        raise CaptchaError("CAPTCHA verifier must define a non-empty name")
    return verifier


def _verifier_from_module(spec: str) -> CaptchaVerifier:
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name.strip() or not attr.strip():
        raise CaptchaError("CAPTCHA provider must be module:attr")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - import failure
        raise CaptchaError(
            f"cannot import CAPTCHA verifier module: {exc}"
        ) from exc
    obj = getattr(module, attr, None)
    if obj is None:
        raise CaptchaError(f"CAPTCHA verifier attribute not found: {attr}")
    try:
        verifier = obj() if callable(obj) else obj
    except Exception as exc:  # noqa: BLE001 - factory failure
        raise CaptchaError(
            f"CAPTCHA verifier factory failed: {exc}"
        ) from exc
    return validate_captcha_verifier(verifier)


def captcha_from_env() -> Optional[CaptchaVerifier]:
    """Build the configured CAPTCHA verifier or None when provider is off."""
    raw = (os.environ.get("JAMBU_OAUTH_CAPTCHA_PROVIDER") or "").strip()
    lowered = raw.lower()
    if not raw or lowered in ("off", "none"):
        return None
    policy = parse_captcha_policy_from_env()
    if ":" in raw and lowered not in CAPTCHA_PROVIDERS:
        return _verifier_from_module(raw)
    if lowered not in CAPTCHA_PROVIDERS:
        raise CaptchaError(
            f"unknown CAPTCHA provider {raw!r}; use turnstile, hcaptcha, "
            "recaptcha, or module:attr"
        )
    secret = (os.environ.get("JAMBU_OAUTH_CAPTCHA_SECRET") or "").strip()
    if not secret:
        secret_file = (
            os.environ.get("JAMBU_OAUTH_CAPTCHA_SECRET_FILE") or ""
        ).strip()
        if secret_file:
            try:
                with open(secret_file, "r", encoding="utf-8") as handle:
                    secret = handle.read().strip()
            except OSError as exc:
                raise CaptchaError(
                    f"cannot read CAPTCHA secret file: {exc}"
                ) from exc
    site_key = (os.environ.get("JAMBU_OAUTH_CAPTCHA_SITE_KEY") or "").strip()
    verify_url = (
        os.environ.get("JAMBU_OAUTH_CAPTCHA_VERIFY_URL") or ""
    ).strip() or None
    raw_timeout = (
        os.environ.get("JAMBU_OAUTH_CAPTCHA_TIMEOUT") or ""
    ).strip()
    if raw_timeout:
        try:
            timeout = float(raw_timeout)
        except ValueError as exc:
            raise CaptchaError(
                "JAMBU_OAUTH_CAPTCHA_TIMEOUT must be numeric"
            ) from exc
    else:
        timeout = DEFAULT_CAPTCHA_TIMEOUT
    return HttpCaptchaVerifier(
        provider=lowered,
        site_key=site_key,
        secret=secret,
        verify_url=verify_url,
        timeout=timeout,
        allow_http=_truthy_env("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP"),
        **policy,
    )


def verify_captcha(
    verifier: Any, token: str, *, remote_ip: str = "", scope: str = "",
    policy: Optional[Mapping[str, Any]] = None,
) -> bool:
    """Verify *token* using a validated verifier and normalize the result."""
    if not isinstance(token, str):
        return False
    tok = token.strip()
    if not tok or len(tok) > MAX_CAPTCHA_TOKEN_LENGTH:
        return False
    try:
        result = verifier.verify(
            tok, remote_ip=str(remote_ip or ""), scope=str(scope or ""),
        )
    except CaptchaError:
        raise
    except Exception as exc:  # noqa: BLE001 - verifier plugin failure
        raise CaptchaError(
            f"CAPTCHA verification failed: {str(exc)[:160]}"
        ) from exc
    if isinstance(result, dict):
        if result.get("success") is not True:
            return False
        if policy is not None:
            return validate_captcha_policy(result, policy)
        return True
    if result is True:
        if policy is not None and not getattr(
            verifier, "policy_enforced", False,
        ):
            return False
        return True
    return False


def render_captcha(verifier: Any) -> str:
    """Render a verifier form widget and validate the returned HTML string."""
    try:
        snippet = verifier.render_html()
    except CaptchaError:
        raise
    except Exception as exc:  # noqa: BLE001 - verifier plugin failure
        raise CaptchaError(
            f"CAPTCHA widget rendering failed: {str(exc)[:160]}"
        ) from exc
    if not isinstance(snippet, str):
        raise CaptchaError(
            "CAPTCHA verifier render_html must return a string"
        )
    return snippet


def captcha_status(verifier: Any) -> dict[str, Any]:
    """Return validated non-secret status metadata from a CAPTCHA verifier."""
    try:
        result = verifier.status()
    except CaptchaError:
        raise
    except Exception as exc:  # noqa: BLE001 - verifier plugin failure
        raise CaptchaError(
            f"CAPTCHA verifier status failed: {str(exc)[:160]}"
        ) from exc
    if not isinstance(result, dict):
        raise CaptchaError(
            "CAPTCHA verifier status must return an object"
        )
    return result
