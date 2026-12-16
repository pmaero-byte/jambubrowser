"""Normalisation and bounds for WebMCP page-declared tools.

WebMCP (W3C Web Machine Learning CG draft / Chrome-Edge origin trial) lets a
page register tools through ``document.modelContext.registerTool``. Playwright
1.66 exposes them via ``frame.webmcp.tools()`` / ``call_tool()`` when Chromium
is launched with ``--enable-features=WebMCP``.

Everything from the page is untrusted input: tool names are constrained to the
spec pattern, descriptions/schemas/results are size-bounded, annotations are
copied as inert booleans, and the caller (session layer) still applies PII
scrubbing and approval rails. WebMCP is treated as an optional fast path; pages
without it simply report ``supported: false, tools: []``.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

WEBMCP_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
MAX_TOOLS = 50
MAX_DESCRIPTION_CHARS = 500
MAX_SCHEMA_BYTES = 8000
MAX_ARGUMENT_BYTES = 32 * 1024
MAX_RESULT_BYTES = 64 * 1024
MAX_STRING_CHARS = 8000
MAX_LIST_ITEMS = 100
MAX_DICT_KEYS = 100
MAX_DEPTH = 8
_ANNOTATION_KEYS = ("readOnly", "untrustedContent", "consequential")
_ANNOTATION_ALIASES = {
    "readOnly": ("readOnly", "readOnlyHint"),
    "untrustedContent": ("untrustedContent", "untrustedContentHint"),
    "consequential": ("consequential", "consequentialHint"),
}


def validate_webmcp_name(name: Any) -> Tuple[bool, str]:
    if not isinstance(name, str) or not WEBMCP_NAME_RE.match(name):
        return False, (
            "WebMCP tool name must be 1-128 chars of letters, digits, '_', '-', '.'"
        )
    return True, "ok"


def validate_webmcp_arguments(arguments: Any) -> Tuple[bool, str]:
    if arguments is None:
        return True, "ok"
    if not isinstance(arguments, dict):
        return False, "WebMCP tool arguments must be a JSON object"
    try:
        encoded = json.dumps(arguments, separators=(",", ":"), default=str)
    except (TypeError, ValueError) as exc:
        return False, f"WebMCP arguments are not JSON-serialisable: {exc}"
    if len(encoded.encode("utf-8")) > MAX_ARGUMENT_BYTES:
        return False, "WebMCP arguments exceed 32 KB"
    return True, "ok"


def _bounded_schema(schema: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(schema, dict):
        return None
    try:
        encoded = json.dumps(schema, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return None
    if len(encoded.encode("utf-8")) > MAX_SCHEMA_BYTES:
        return None
    return _bound_json(schema, depth=0)


def normalize_webmcp_tool(
    raw: Any, *, frame_url: str = "", frame_index: int = 0,
) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    ok, _ = validate_webmcp_name(name)
    if not ok:
        return None
    description = str(raw.get("description") or "").strip()
    if len(description) > MAX_DESCRIPTION_CHARS:
        description = description[:MAX_DESCRIPTION_CHARS] + "…"
    annotations: Dict[str, bool] = {}
    raw_annotations = raw.get("annotations")
    if isinstance(raw_annotations, dict):
        for key in _ANNOTATION_KEYS:
            for alias in _ANNOTATION_ALIASES[key]:
                if isinstance(raw_annotations.get(alias), bool):
                    annotations[key] = bool(raw_annotations[alias])
                    break
    schema = _bounded_schema(raw.get("inputSchema"))
    return {
        "name": str(name),
        "description": description,
        "inputSchema": schema,
        "annotations": annotations,
        "frame_url": str(frame_url or "")[:300],
        "frame": int(frame_index),
        "untrusted": True,
    }


def normalize_webmcp_tools(
    raw_tools: Any, *, frame_url: str = "", frame_index: int = 0,
) -> List[Dict[str, Any]]:
    if not isinstance(raw_tools, list):
        return []
    normalized: List[Dict[str, Any]] = []
    seen: set[Tuple[int, str]] = set()
    for raw in raw_tools:
        tool = normalize_webmcp_tool(
            raw, frame_url=frame_url, frame_index=frame_index,
        )
        if tool is None:
            continue
        key = (tool["frame"], tool["name"])
        if key in seen:
            continue
        seen.add(key)
        normalized.append(tool)
        if len(normalized) >= MAX_TOOLS:
            break
    return sorted(normalized, key=lambda t: (t["frame"], t["name"]))


def _bound_json(value: Any, *, depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        return None
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING_CHARS else value[:MAX_STRING_CHARS] + "…"
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, (list, tuple)):
        return [_bound_json(v, depth=depth + 1) for v in value[:MAX_LIST_ITEMS]]
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= MAX_DICT_KEYS:
                break
            out[str(k)[:200]] = _bound_json(v, depth=depth + 1)
        return out
    return str(value)[:MAX_STRING_CHARS]


def normalize_webmcp_result(raw: Any) -> Dict[str, Any]:
    """Bound an untrusted WebMCP execute() result to a JSON-safe shape."""
    bounded = _bound_json(raw, depth=0)
    try:
        encoded = json.dumps(bounded, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        bounded = {"value": str(raw)[:MAX_STRING_CHARS]}
        encoded = json.dumps(bounded)
    if len(encoded.encode("utf-8")) > MAX_RESULT_BYTES:
        bounded = {"truncated": True, "value": encoded[:MAX_RESULT_BYTES]}
    if isinstance(bounded, dict) and "content" in bounded:
        return bounded
    return {
        "content": [{
            "type": "text",
            "text": bounded if isinstance(bounded, str) else json.dumps(
                bounded, separators=(",", ":"), default=str,
            ),
        }],
        "value": bounded,
    }
