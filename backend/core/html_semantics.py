"""Small HTML semantics helpers shared by extraction/sanitisation modules.

Modern HTML uses ``<template shadowrootmode="open|closed">`` (and the earlier
``<template shadowroot="...">`` spelling) for *declarative shadow DOM*. Unlike
an inert ``<template>`` (which is never rendered unless a script clones it),
the children of a declarative shadow template are rendered into the host's
shadow root. Extraction should therefore expose that content while continuing
to ignore inert templates.
"""
from __future__ import annotations

import re
from typing import Mapping

_DECLARATIVE_SHADOW_ATTR_RE = re.compile(
    r"(?:^|\s)(?:"
    r"shadowrootmode\s*=\s*[\"']?(?:open|closed)[\"']?"
    r"|shadowroot(?:\s*=\s*[\"']?(?:open|closed)?[\"']?)?"
    r")(?=\s|$)",
    re.I,
)


def is_declarative_shadow_template_attrs(attrs: Mapping[str, str]) -> bool:
    """True when parsed ``<template>`` attributes denote a rendered shadow root."""
    mode = str(attrs.get("shadowrootmode") or "").strip().strip("\"'").lower()
    if mode in ("open", "closed"):
        return True
    if "shadowroot" in attrs:
        value = str(attrs.get("shadowroot") or "").strip().strip("\"'").lower()
        return value in ("", "open", "closed")
    return False


def attrs_text_has_declarative_shadow(attrs_text: str) -> bool:
    """Regex-string variant for lightweight sanitizers (attributes only)."""
    return bool(_DECLARATIVE_SHADOW_ATTR_RE.search(attrs_text or ""))
