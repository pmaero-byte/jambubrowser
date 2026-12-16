"""CDP DOM piercing helpers for closed shadow roots.

Playwright's in-page snapshot cannot see closed shadow roots (``el.shadowRoot``
is null by design). Chromium's CDP exposes them with
``DOM.getDocument(pierce=True)`` and ``Accessibility.getFullAXTree``; this
module parses those raw responses into catalog entries (interactive ARIA roles
inside closed shadow trees) without any browser dependency, so the parsing is
unit-testable.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Set

from backend.modules.browser_ax import INTERACTIVE_AX_ROLES

__all__ = [
    "collect_closed_shadow_ids", "index_dom_nodes", "extract_cdp_elements",
]


def _walk_dom(node: dict):
    yield node
    for shadow in node.get("shadowRoots") or []:
        yield from _walk_dom(shadow)
    for child in node.get("children") or []:
        yield from _walk_dom(child)
    content = node.get("contentDocument")
    if isinstance(content, dict):
        yield from _walk_dom(content)


def collect_closed_shadow_ids(dom_root: Dict[str, Any]) -> Set[int]:
    """Backend node ids inside any *closed* shadow root subtree."""
    closed: Set[int] = set()

    def walk(node: dict, in_closed: bool) -> None:
        is_closed = in_closed
        for shadow in node.get("shadowRoots") or []:
            shadow_closed = is_closed or str(shadow.get("shadowRootType") or "").lower() == "closed"
            if shadow_closed:
                bid = shadow.get("backendNodeId")
                if isinstance(bid, int):
                    closed.add(bid)
            walk(shadow, shadow_closed)
        for child in node.get("children") or []:
            if in_closed:
                bid = child.get("backendNodeId")
                if isinstance(bid, int):
                    closed.add(bid)
            walk(child, in_closed)
        content = node.get("contentDocument")
        if isinstance(content, dict):
            walk(content, in_closed)

    if isinstance(dom_root, dict):
        for shadow in dom_root.get("shadowRoots") or []:
            if str(shadow.get("shadowRootType") or "").lower() == "closed":
                bid = shadow.get("backendNodeId")
                if isinstance(bid, int):
                    closed.add(bid)
        walk(dom_root, False)
    return closed


def _attrs_array_to_dict(attrs: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if isinstance(attrs, list):
        for i in range(0, len(attrs) - 1, 2):
            out[str(attrs[i]).lower()] = str(attrs[i + 1])
    elif isinstance(attrs, dict):
        out = {str(k).lower(): str(v) for k, v in attrs.items()}
    return out


def index_dom_nodes(dom_root: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """backendNodeId -> {tag, attrs} for the full pierced DOM tree."""
    index: Dict[int, Dict[str, Any]] = {}
    for node in _walk_dom(dom_root):
        bid = node.get("backendNodeId")
        if not isinstance(bid, int):
            continue
        index[bid] = {
            "tag": str(node.get("nodeName") or "").lower(),
            "attrs": _attrs_array_to_dict(node.get("attributes") or []),
            "nodeName": node.get("nodeName") or "",
        }
    return index


def _prop_value(prop: Dict[str, Any]) -> Any:
    raw = (prop or {}).get("value") or {}
    if not isinstance(raw, dict):
        return raw
    if "value" in raw:
        return raw["value"]
    return None


def _ax_states(node: Dict[str, Any]) -> Dict[str, Any]:
    states: Dict[str, Any] = {}
    for prop in node.get("properties") or []:
        name = str((prop or {}).get("name") or "")
        if not name:
            continue
        value = _prop_value(prop)
        if value in (None, "", "false", False):
            if value is False or value == "false":
                # Keep explicit false only for meaningful toggle/disabled
                # flags? Playwright omits false; compact output prefers off.
                continue
            continue
        if value in ("true", True):
            value = True
        if name in (
            "checked", "disabled", "expanded", "pressed", "selected",
            "required", "readonly", "invalid", "modal", "expanded",
            "focusable", "multiline", "editable",
        ):
            if name == "focusable":
                continue
            states[name] = value
    return states


def extract_cdp_elements(ax_nodes: Iterable[Dict[str, Any]],
                         closed_ids: Set[int],
                         dom_index: Dict[int, Dict[str, Any]],
                         *, start_index: int = 1,
                         limit: int = 100) -> List[Dict[str, Any]]:
    """Interactive AX nodes inside closed shadow roots -> catalog rows.

    Refs use the ``@cN`` namespace (separate from the in-page ``@eN`` refs),
    carry ``cdp: True`` and ``backend_node_id`` for dispatch/validation.
    """
    out: List[Dict[str, Any]] = []
    seen: Set[int] = set()
    counter = start_index
    for node in ax_nodes or []:
        if not isinstance(node, dict) or node.get("ignored"):
            continue
        bid = node.get("backendDOMNodeId")
        if not isinstance(bid, int) or bid not in closed_ids or bid in seen:
            continue
        role = str((node.get("role") or {}).get("value") or "").lower()
        if role not in INTERACTIVE_AX_ROLES:
            continue
        name = str((node.get("name") or {}).get("value") or "").strip()
        if not name:
            # Anonymous controls (e.g. closed-root icon button) still need a
            # handle; keep them with an empty name only when they have a role.
            name = ""
        dom = dom_index.get(bid) or {}
        attrs = dom.get("attrs") or {}
        tag = dom.get("tag") or "div"
        states = _ax_states(node)
        if "checked" in states:
            states["checked"] = bool(states["checked"])
        if "disabled" in states:
            states["disabled"] = bool(states["disabled"])
        if "expanded" in states:
            states["expanded"] = bool(states["expanded"])
        if "selected" in states:
            states["selected"] = bool(states["selected"])
        states["closed_shadow"] = True
        ref = f"@c{counter}"
        counter += 1
        seen.add(bid)
        out.append({
            "ref": ref,
            "tag": tag,
            "role": role,
            "type": str(attrs.get("type") or "").lower(),
            "name": name[:120],
            "href": attrs.get("href", "")[:300],
            "value": str((node.get("value") or {}).get("value") or "")[:200]
                     if isinstance(node.get("value"), dict) else "",
            "visible": True,
            "disabled": bool(states.get("disabled", False)),
            "checked": bool(states.get("checked", False))
            if role in ("checkbox", "radio", "switch", "menuitemcheckbox")
            else node.get("checked"),
            "states": states,
            "cdp": True,
            "backend_node_id": bid,
        })
        if len(out) >= limit:
            break
    return out
