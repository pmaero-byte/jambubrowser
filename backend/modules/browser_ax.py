"""Normalised, deterministic accessibility-tree snapshots.

Playwright exposes computed ARIA trees (``page.aria_snapshot_json()`` /
``locator.aria_snapshot_json()``). This module normalises that free-form JSON
into a bounded, stable shape an agent can reason over:

    {"role": ..., "name": ..., "text": ..., "states": {...}, "children": [...]}

It also provides a compact indented text rendering (``text``) and a
catalog fallback for adapters/tests that do not implement the Playwright API.
No DOM heuristics live here: roles, accessible names, labels and ARIA states
are whatever the browser's computed accessibility tree reports.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Dict, Iterable, List, Optional

log = logging.getLogger("jambu.browser_ax")

__all__ = [
    "INTERACTIVE_AX_ROLES", "normalize_aria_snapshot", "build_catalog_ax",
    "render_ax_text", "scrub_ax",
]

INTERACTIVE_AX_ROLES = frozenset({
    "button", "link", "textbox", "searchbox", "checkbox", "radio",
    "combobox", "listbox", "option", "menuitem", "menuitemcheckbox",
    "menuitemradio", "tab", "slider", "spinbutton", "switch", "treeitem",
    "gridcell",
})

_STRUCTURAL_KEYS = {"role", "name", "text", "children", "box"}


def _clean(value: Any, limit: int) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()[:limit]


def _normalise_node(raw: Any, counter: List[int], max_nodes: int,
                    truncated: List[bool], depth: int = 0) -> Optional[dict]:
    if counter[0] >= max_nodes or depth > 80:
        truncated[0] = True
        return None
    if isinstance(raw, str):
        text = _clean(raw, 240)
        if not text:
            return None
        counter[0] += 1
        return {"role": "text", "text": text}
    if not isinstance(raw, dict):
        return None
    counter[0] += 1
    node: Dict[str, Any] = {"role": _clean(raw.get("role") or "generic", 40).lower()}
    name = _clean(raw.get("name"), 120)
    if name:
        node["name"] = name
    text = _clean(raw.get("text"), 240)
    if text:
        node["text"] = text
    states = {}
    for key, value in raw.items():
        if key in _STRUCTURAL_KEYS or value is None:
            continue
        if value is False or value == "" or value == []:
            # Keep explicit False only for boolean-ish ARIA flags? Playwright
            # omits false in aria snapshots; dropping empty values keeps the
            # tree compact and deterministic.
            continue
        if isinstance(value, (bool, int, float, str)):
            states[str(key)] = value if not isinstance(value, str) else value[:120]
        elif isinstance(value, dict) and key == "box":
            states["box"] = value
    if "box" in raw and isinstance(raw.get("box"), dict):
        states["box"] = raw["box"]
    if states:
        node["states"] = states
    children_raw = raw.get("children")
    if isinstance(children_raw, list):
        children = []
        for child in children_raw:
            if counter[0] >= max_nodes:
                truncated[0] = True
                break
            norm = _normalise_node(child, counter, max_nodes, truncated, depth + 1)
            if norm is not None:
                children.append(norm)
        if children:
            node["children"] = children
    return node


def _format_states(states: Dict[str, Any]) -> str:
    parts: List[str] = []
    for key in sorted(states):
        value = states[key]
        if key == "box" and isinstance(value, dict):
            continue
        if value is True:
            parts.append(key)
        elif value is False:
            parts.append(f"{key}=false")
        elif isinstance(value, (str, int, float)):
            parts.append(f"{key}={str(value)[:40]}")
    return f" [{', '.join(parts)}]" if parts else ""


def _render_node(node: dict, depth: int, lines: List[str]) -> None:
    role = node.get("role") or "generic"
    name = node.get("name") or ""
    text = node.get("text") or ""
    states = node.get("states") or {}
    line = f"{'  ' * depth}- {role}"
    if name:
        line += ' "' + str(name).replace('"', "'")[:100] + '"'
    line += _format_states(states)
    if text:
        line += ": " + str(text).replace("\n", " ")[:160]
    lines.append(line)
    for child in node.get("children") or []:
        _render_node(child, depth + 1, lines)


def render_ax_text(tree: List[dict]) -> str:
    lines: List[str] = []
    for node in tree:
        _render_node(node, 0, lines)
    return "\n".join(lines)


def _walk(tree: Iterable[dict]) -> Iterable[dict]:
    stack = list(reversed(list(tree)))
    while stack:
        node = stack.pop()
        yield node
        children = node.get("children") or []
        stack.extend(reversed(children))


def _finalise(tree: List[dict], *, source: str, max_chars: int = 12000,
              truncated: bool = False) -> dict:
    nodes = list(_walk(tree))
    roles = sorted({str(n.get("role") or "generic") for n in nodes})
    interactive = sum(
        1 for n in nodes if str(n.get("role") or "") in INTERACTIVE_AX_ROLES
    )
    text = render_ax_text(tree)
    text_truncated = False
    if len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0] + "\n… [ax tree truncated]"
        text_truncated = True
    return {
        "source": source,
        "tree": tree,
        "text": text,
        "nodes": len(nodes),
        "interactive": interactive,
        "roles": roles,
        "truncated": bool(truncated or text_truncated),
        "text_truncated": text_truncated,
    }


def normalize_aria_snapshot(raw: Any, *, max_nodes: int = 300,
                            max_chars: int = 12000) -> dict:
    """Normalise Playwright ``aria_snapshot_json`` output into a bounded tree."""
    if raw is None:
        return _finalise([], source="playwright.aria_snapshot_json",
                         truncated=True)
    raw_list = raw if isinstance(raw, list) else [raw]
    counter = [0]
    truncated = [False]
    tree: List[dict] = []
    for item in raw_list:
        if counter[0] >= max_nodes:
            truncated[0] = True
            break
        norm = _normalise_node(item, counter, max_nodes, truncated)
        if norm is not None:
            tree.append(norm)
    return _finalise(tree, source="playwright.aria_snapshot_json",
                     max_chars=max_chars, truncated=truncated[0])


def build_catalog_ax(elements: Iterable[dict], *, max_nodes: int = 300,
                     max_chars: int = 12000) -> dict:
    """Fallback AX-shaped tree built from the interactive element catalog."""
    items = list(elements or [])
    tree: List[dict] = []
    for idx, el in enumerate(items):
        if idx >= max_nodes:
            break
        role = str(el.get("role") or "").strip().lower()
        if not role:
            role = str(el.get("tag") or "generic").lower()
            if role in ("a",):
                role = "link"
            elif role == "input":
                role = str(el.get("type") or "textbox").lower()
                if role not in ("checkbox", "radio", "slider", "searchbox"):
                    role = "textbox"
        node: Dict[str, Any] = {"role": role or "generic"}
        name = _clean(el.get("name"), 120)
        if name:
            node["name"] = name
        states = {}
        if el.get("href"):
            states["url"] = str(el["href"])[:160]
        if el.get("value"):
            states["value"] = str(el["value"])[:80]
        if el.get("disabled"):
            states["disabled"] = True
        if el.get("checked") is not None:
            states["checked"] = bool(el.get("checked"))
        if isinstance(el.get("states"), dict):
            for k, v in el["states"].items():
                if isinstance(v, (bool, int, float, str)):
                    states[str(k)] = v
        if states:
            node["states"] = states
        tree.append(node)
    return _finalise(tree, source="catalog-fallback", max_chars=max_chars,
                     truncated=len(items) > max_nodes)


def scrub_ax(ax: Optional[dict], scrub: Callable[[str], str]) -> Optional[dict]:
    """Apply the session PII scrubber to every string in an AX snapshot."""
    if not isinstance(ax, dict):
        return ax

    def walk(value: Any, key: str = "") -> Any:
        if isinstance(value, str):
            return scrub(value)
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        return value

    out = dict(ax)
    out["tree"] = walk(ax.get("tree") or [])
    if isinstance(out.get("text"), str):
        out["text"] = scrub(out["text"])
    # Re-render text after scrubbing so structure/states stay consistent.
    try:
        text = render_ax_text(out["tree"])
        if ax.get("text_truncated"):
            text = text[:12000].rsplit("\n", 1)[0] + "\n… [ax tree truncated]"
        out["text"] = scrub(text)
    except Exception:
        log.debug("AX tree text re-render failed after scrub", exc_info=True)
    return out
