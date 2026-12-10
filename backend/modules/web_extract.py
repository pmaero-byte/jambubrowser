"""
Deterministic zero-LLM web extraction
======================================

The Python mirror of the (never-landed) Node ``server-web.ts`` design:
HTML in, cloud-LLM-ready context out — clean Markdown, a pruned
accessibility tree in the exact ``@ref`` format the frontend parses, PII
scrubbing, prompt-injection signalling, a token budget and a SHA-256 content
digest. **No model is called, at any point.** Every step is a pure function
of the input HTML, so the same page always produces byte-identical output.

Deliberate reuse of the engine's existing single implementations rather than
parallel copies:

* injection patterns come from :mod:`backend.core.untrusted` (the same
  labels that appear on fetch receipts) — this module only adds severities
  and excerpts on top;
* invisible-character stripping is that module's ``strip_invisible``;
* the AX line format matches ``AgentSession.ax_tree_text`` and
  ``sessionUtils.parseAxTree`` (``  [@N: role "name" href="…" (disabled)]``).

Stdlib only (``html.parser``). No BeautifulSoup/markdownify dependency: the
declared markdownify requirement is not installed in every environment this
engine runs in, and a parser that only gives up when a package is missing is
worse than a small deterministic one that always runs.
"""

from __future__ import annotations

import hashlib
import json
import re
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

__all__ = [
    "estimate_tokens",
    "extract_web_page",
    "html_to_clean_markdown",
    "scan_prompt_injections",
    "scrub_pii",
    "truncate_to_token_budget",
]

# ---------------------------------------------------------------------------
# Token estimation / budget
# ---------------------------------------------------------------------------

#: ~4 chars/token is the usual rough estimator. It is deterministic, which is
#: what a budget needs; it is not a claim about any one model's tokenizer.
_CHARS_PER_TOKEN = 4
_TRUNCATION_MARKER = "[truncated to token budget]"


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + _CHARS_PER_TOKEN - 1) // _CHARS_PER_TOKEN)


def truncate_to_token_budget(text: str, max_tokens: int) -> Tuple[str, bool]:
    """Truncate *text* to roughly *max_tokens*, at a line boundary if possible.

    Returns ``(text, truncated)``. The marker is budgeted for, so
    ``estimate_tokens(result) <= max_tokens`` still holds afterwards.
    """
    if max_tokens is None or max_tokens <= 0:
        raise ValueError("max_tokens must be a positive integer")
    if estimate_tokens(text) <= max_tokens:
        return text, False
    budget_chars = max_tokens * _CHARS_PER_TOKEN - len(_TRUNCATION_MARKER) - 1
    if budget_chars <= 0:
        return _TRUNCATION_MARKER[: max_tokens * _CHARS_PER_TOKEN], True
    cut = text[:budget_chars]
    last_nl = cut.rfind("\n")
    if last_nl > budget_chars // 2:
        cut = cut[:last_nl]
    return cut.rstrip() + "\n" + _TRUNCATION_MARKER, True


# ---------------------------------------------------------------------------
# PII / secret scrubbing
# ---------------------------------------------------------------------------

def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = ord(ch) - 48
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return bool(digits) and total % 10 == 0


# Order matters: structured secrets first, then email, then numbers from most
# to least specific (card → SSN → phone) so a card number is not half-eaten
# by the phone pattern.
_PII_KEY = "api_key"
_PII_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-=+/]{8,}")),
    (_PII_KEY, re.compile(
        r"\b(?:sk-[A-Za-z0-9_\-]{8,}"
        r"|ghp_[A-Za-z0-9]{20,}"
        r"|github_pat_[A-Za-z0-9_]{20,}"
        r"|glpat-[A-Za-z0-9_\-]{10,}"
        r"|xox[baprs]-[A-Za-z0-9\-]{10,}"
        r"|AIza[A-Za-z0-9_\-]{10,}"
        r"|AKIA[A-Z0-9]{16})\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("phone", re.compile(
        r"(?:\+\d{1,3}[\s.\-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.\-])\d{3}[\s.\-]\d{4}\b")),
]
_CARD_RE = re.compile(r"\b(?:\d{4}[- ]){3}\d{4}\b|\b\d{15,16}\b")
_PII_KINDS = ("email", "phone", "ssn", "credit_card", "bearer_token", "jwt", "api_key")


def scrub_pii(text: str) -> Tuple[str, Dict[str, int]]:
    """Redact emails, phones, SSNs, Luhn-valid cards and common secrets.

    Returns ``(clean, counts)`` where *counts* has a stable shape (every
    kind present, zero when absent) so callers never guess at keys.
    """
    counts: Dict[str, int] = {kind: 0 for kind in _PII_KINDS}
    if not text:
        return text, counts

    def _card_sub(m: "re.Match[str]") -> str:
        digits = re.sub(r"\D", "", m.group(0))
        if _luhn_ok(digits):
            counts["credit_card"] += 1
            return "[REDACTED:credit_card]"
        return m.group(0)

    text = _CARD_RE.sub(_card_sub, text)
    for kind, pattern in _PII_PATTERNS:
        def _sub(m: "re.Match[str]", _kind: str = kind) -> str:
            counts[_kind] += 1
            return f"[REDACTED:{_kind}]"

        text = pattern.sub(_sub, text)
    return text, counts


# Alias: ``extract_web_page`` takes a ``scrub_pii: bool`` parameter, which
# would shadow this function inside its own body.
_scrub_pii_text = scrub_pii


# ---------------------------------------------------------------------------
# Prompt-injection scanning (severities + excerpts over untrusted.label set)
# ---------------------------------------------------------------------------

_SEVERITY_BY_LABEL = {
    "override_instructions": "high",
    "exfiltrate": "high",
    "role_reassignment": "high",
    "secrecy_demand": "high",
    "hidden_instruction_lead": "high",
    "new_instructions": "medium",
    "system_prompt_probe": "medium",
    "tool_invocation": "medium",
}


def scan_prompt_injections(text: str) -> Tuple[List[Dict[str, str]], List[str], int]:
    """Scan *text* for injection-like patterns.

    Returns ``(findings, labels, invisible_count)``. Findings carry a
    severity and a short excerpt; labels are the ``untrusted`` module's
    marker names (receipt-compatible). Invisible characters are counted on
    the raw text — they are stripped before pattern matching, because a
    zero-width char inside "ig\\u200bnore" is itself the attack and must
    not hide the word from the scanner.
    """
    if not text:
        return [], [], 0
    from backend.core.untrusted import _INJECTION_PATTERNS, strip_invisible

    visible, invisible = strip_invisible(text)
    findings: List[Dict[str, str]] = []
    labels: List[str] = []
    for label, pattern in _INJECTION_PATTERNS:
        m = pattern.search(visible)
        if not m:
            continue
        labels.append(label)
        lo = max(0, m.start() - 40)
        hi = min(len(visible), m.end() + 40)
        excerpt = re.sub(r"\s+", " ", visible[lo:hi]).strip()
        findings.append({
            "kind": label,
            "severity": _SEVERITY_BY_LABEL.get(label, "medium"),
            "excerpt": excerpt[:160],
        })
    if invisible:
        findings.append({
            "kind": "zero_width_characters",
            "severity": "medium" if invisible < 20 else "high",
            "excerpt": f"{invisible} invisible/zero-width character(s) removed",
        })
    findings.sort(key=lambda f: (0 if f["severity"] == "high" else 1, f["kind"]))
    return findings, labels, invisible


# ---------------------------------------------------------------------------
# HTML parsing: markdown + metadata + AX tree in one deterministic pass
# ---------------------------------------------------------------------------

_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "iframe"}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "header", "footer", "figure",
    "figcaption", "form", "fieldset", "address", "details", "summary",
}
_HEADING_TAGS = {f"h{i}": i for i in range(1, 7)}
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
_VALUE_ROLES = {"textbox", "searchbox", "combobox"}
_AX_ROLES = {
    "button", "link", "textbox", "searchbox", "checkbox", "radio",
    "combobox", "tab", "menuitem", "option", "switch",
}


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _attr_name(attrs: Dict[str, str]) -> str:
    return (attrs.get("aria-label") or attrs.get("placeholder")
            or attrs.get("name") or attrs.get("id") or "").strip()


def _is_hidden(attrs: Dict[str, str]) -> bool:
    if "hidden" in attrs:
        return True
    if (attrs.get("aria-hidden") or "").lower() == "true":
        return True
    style = re.sub(r"\s+", "", (attrs.get("style") or "").lower())
    return "display:none" in style or "visibility:hidden" in style


def _resolve_link(raw: Optional[str], base: str) -> Optional[str]:
    if not raw:
        return None
    raw = raw.strip()
    if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None
    resolved = urljoin(base, raw) if base else raw
    parts = urlparse(resolved)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    # Fragment identifies a place on the same page, not a new resource.
    return resolved.split("#", 1)[0]


class _PageParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.blocks: List[str] = []
        self._buf: List[str] = []

        self.title = ""
        self._in_title = False
        self.description = ""
        self.canonical = ""
        self.language = ""
        self.headings: List[Dict[str, object]] = []
        self.links: List[Dict[str, str]] = []
        self.forms: List[Dict[str, object]] = []
        self.tables: List[Dict[str, object]] = []
        self.json_ld: List[object] = []
        self.ax_elements: List[Dict[str, object]] = []

        self._skip_stack: List[str] = []
        self._ldjson_buf: Optional[List[str]] = None
        self._heading_level: Optional[int] = None
        self._heading_buf: List[str] = []
        self._pre_buf: Optional[List[str]] = None
        self._link_stack: List[Dict[str, object]] = []
        self._bq_depth = 0
        self._list_stack: List[Dict[str, object]] = []
        # AX name capture for container elements (button, a, explicit roles)
        self._ax_pending: List[Dict[str, object]] = []
        # Table capture
        self._table: Optional[Dict[str, object]] = None
        self._row: Optional[List[str]] = None
        self._row_is_header = False
        self._cell_buf: Optional[List[str]] = None
        # Form / select capture
        self._form_stack: List[Dict[str, object]] = []
        self._textarea_pending: Optional[Dict[str, object]] = None
        self._select_pending: Optional[Dict[str, object]] = None
        self._option_buf: Optional[List[str]] = None
        self._option_selected = False
        self._option_is_first = True

    # -- buffer helpers ---------------------------------------------------
    def _flush(self) -> None:
        if not self._buf:
            return
        text = "".join(self._buf)
        self._buf = []
        text = _collapse(text)
        # Drop only *empty* emphasis/code pairs (markers with nothing between).
        text = re.sub(r"\*\*\s*\*\*", "", text)
        text = re.sub(r"`\s*`", "", text)
        # Standalone marker tokens (from empty <em>/<strong>) only: the
        # lookarounds require whitespace on both sides, so the "**" pairs
        # around real words are never touched.
        text = re.sub(r"(?<!\S)\*\*(?!\S)", "", text)
        text = re.sub(r"(?<!\S)\*(?!\S)", "", text)
        text = re.sub(r"\s+([.,;:!?])", r"\1", text).strip()
        if not text:
            return
        if self._bq_depth:
            text = "\n".join("> " + line if line else ">"
                              for line in text.split("\n"))
        self.blocks.append(text)

    def _ax_text_since(self, mark: int) -> str:
        raw = "".join(self._buf[mark:])
        raw = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", raw)  # linked-image alt text
        raw = raw.replace("**", "").replace("`", "")
        return _collapse(raw.replace("*", ""))

    def _new_ax(self, role: str, name: str, href: str = "", value: str = "",
                disabled: bool = False) -> Dict[str, object]:
        el: Dict[str, object] = {
            "ref": len(self.ax_elements) + 1,
            "role": role,
            "name": _collapse(name).replace('"', "'")[:80],
            "href": (href or "")[:80],
            "value": (value or "")[:60],
            "flags": ["disabled"] if disabled else [],
        }
        self.ax_elements.append(el)
        return el

    # -- HTMLParser hooks ---------------------------------------------------
    def handle_starttag(self, tag: str, attrs_list) -> None:
        attrs: Dict[str, str] = {}
        for k, v in attrs_list:
            attrs[k.lower()] = v or ""
        tag = tag.lower()

        if tag == "html":
            self.language = attrs.get("lang", "")
            return
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            if name in ("description", "og:description") and not self.description:
                self.description = attrs.get("content", "")
            return
        if tag == "link" and "canonical" in (attrs.get("rel") or "").lower().split():
            if not self.canonical:
                self.canonical = urljoin(self.base_url, attrs.get("href", ""))
            return
        if tag == "title":
            self._in_title = True
            return

        is_ldjson = tag == "script" and "ld+json" in (attrs.get("type") or "").lower()
        if is_ldjson:
            self._ldjson_buf = []
            self._skip_stack.append(tag)
            return
        if self._skip_stack:
            if tag not in _VOID_TAGS:
                self._skip_stack.append(tag)
            return
        if tag in _SKIP_TAGS or _is_hidden(attrs):
            if tag not in _VOID_TAGS:
                self._skip_stack.append(tag)
            return

        explicit_role = (attrs.get("role") or "").lower().strip()

        # Tables capture cells separately; links/forms/AX inside still count.
        if tag == "table" and self._table is None:
            self._flush()
            self._table = {"headers": [], "rows": [], "_header_seen": False,
                           "_buf_mark": len(self._buf)}
            return
        if self._table is not None:
            if tag == "tr":
                self._row = []
                self._row_is_header = False
            elif tag in ("th", "td") and self._row is not None:
                self._cell_buf = []
                if tag == "th":
                    self._row_is_header = True
            # fall through for AX/link collection inside cells

        if tag in _HEADING_TAGS:
            self._flush()
            self._heading_level = _HEADING_TAGS[tag]
            self._heading_buf = []
            return
        if tag == "pre":
            self._flush()
            self._pre_buf = []
            return
        if tag == "blockquote":
            self._flush()
            self._bq_depth += 1
            return
        if tag in ("ul", "ol"):
            self._flush()
            self._list_stack.append({"tag": tag, "n": 0})
            return
        if tag == "li":
            self._flush()
            if self._list_stack:
                top = self._list_stack[-1]
                indent = "  " * (len(self._list_stack) - 1)
                if top["tag"] == "ol":
                    top["n"] = int(top["n"]) + 1  # type: ignore[arg-type]
                    self._buf.append(f"{indent}{top['n']}. ")
                else:
                    self._buf.append(f"{indent}- ")
            else:
                self._buf.append("- ")
            return
        if tag == "hr":
            self._flush()
            self.blocks.append("---")
            return
        if tag == "br":
            if self._pre_buf is None and self._cell_buf is None and not self._heading_level:
                self._buf.append("\n")
            return
        if tag in _BLOCK_TAGS:
            self._flush()
        if tag == "form":
            self._flush()
            form: Dict[str, object] = {
                "action": urljoin(self.base_url, attrs.get("action", "")) if attrs.get("action") else "",
                "method": (attrs.get("method") or "get").lower(),
                "inputs": [],
            }
            self.forms.append(form)
            self._form_stack.append(form)
            return

        # Inline formatting markers (suppressed inside captures).
        capturing = (self._heading_level or self._pre_buf is not None
                     or self._cell_buf is not None or self._in_title)
        if tag in ("strong", "b") and not capturing:
            self._buf.append("**")
        elif tag in ("em", "i") and not capturing:
            self._buf.append("*")
        elif tag == "code" and not capturing:
            self._buf.append("`")

        if tag == "img":
            alt = _collapse(attrs.get("alt", ""))
            src = _resolve_link(attrs.get("src"), self.base_url) or attrs.get("src", "")
            if not capturing and src:
                self._buf.append(f"![{alt}]({src})")
            return

        if tag == "a":
            href = _resolve_link(attrs.get("href"), self.base_url)
            ctx: Dict[str, object] = {"href": href, "mark": len(self._buf),
                                      "text": [], "ax": None}
            self._link_stack.append(ctx)
            if href:
                ax = self._new_ax("link", "", href=href,
                                  disabled=_is_hidden(attrs))
                ctx["ax"] = ax
                self._ax_pending.append({"tag": tag, "ax": ax, "mark": len(self._buf)})
            return

        if tag == "button":
            ax = self._new_ax("button", _attr_name(attrs),
                              disabled="disabled" in attrs)
            self._ax_pending.append({"tag": tag, "ax": ax, "mark": len(self._buf)})
            return

        if tag == "input":
            self._handle_input(attrs)
            return
        if tag == "select":
            ax = self._new_ax("combobox", _attr_name(attrs),
                              disabled="disabled" in attrs)
            self._select_pending = {"ax": ax, "values": []}
            self._ax_pending.append({"tag": tag, "ax": ax, "mark": len(self._buf)})
            return
        if tag == "option" and self._select_pending is not None:
            self._option_buf = []
            self._option_selected = "selected" in attrs
            return
        if tag == "textarea":
            ax = self._new_ax("textbox", _attr_name(attrs),
                              disabled="disabled" in attrs,
                              value=attrs.get("value", ""))
            self._textarea_pending = {"ax": ax, "mark": len(self._buf)}
            return
        if explicit_role in _AX_ROLES:
            ax = self._new_ax(explicit_role, _attr_name(attrs),
                              href=_resolve_link(attrs.get("href"), self.base_url) or "",
                              disabled="disabled" in attrs
                              or (attrs.get("aria-disabled") or "").lower() == "true")
            self._ax_pending.append({"tag": tag, "ax": ax, "mark": len(self._buf)})
            return

    def _handle_input(self, attrs: Dict[str, str]) -> None:
        itype = (attrs.get("type") or "text").lower()
        if itype == "hidden":
            return
        if self._form_stack:
            self._form_stack[-1]["inputs"].append({  # type: ignore[index]
                "type": itype,
                "name": attrs.get("name", ""),
                "placeholder": attrs.get("placeholder", ""),
            })
        disabled = "disabled" in attrs
        if itype in ("submit", "button", "reset"):
            name = (attrs.get("value") or _attr_name(attrs)
                    or ("Submit" if itype == "submit" else ""))
            self._new_ax("button", name, disabled=disabled)
        elif itype == "search":
            self._new_ax("searchbox", _attr_name(attrs), disabled=disabled,
                         value=attrs.get("value", ""))
        elif itype in ("checkbox", "radio"):
            self._new_ax(itype, _attr_name(attrs), disabled=disabled)
        else:
            self._new_ax("textbox", _attr_name(attrs), disabled=disabled,
                         value=attrs.get("value", ""))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()

        if tag == "title":
            self._in_title = False
            return
        if tag == "script" and self._ldjson_buf is not None:
            raw = "".join(self._ldjson_buf).strip()
            self._ldjson_buf = None
            if self._skip_stack and self._skip_stack[-1] == "script":
                self._skip_stack.pop()
            if raw:
                try:
                    self.json_ld.append(json.loads(raw))
                except ValueError:
                    self.json_ld.append(raw)
            return
        if self._skip_stack:
            if tag in self._skip_stack:
                while self._skip_stack and self._skip_stack[-1] != tag:
                    self._skip_stack.pop()
                if self._skip_stack:
                    self._skip_stack.pop()
            return

        if tag in _HEADING_TAGS and self._heading_level is not None:
            text = _collapse("".join(self._heading_buf))
            self.headings.append({"level": self._heading_level, "text": text})
            if text:
                self.blocks.append("#" * self._heading_level + " " + text)
            self._heading_level = None
            self._heading_buf = []
            return
        if tag == "pre" and self._pre_buf is not None:
            raw = "".join(self._pre_buf).rstrip("\n")
            self._pre_buf = None
            if raw.strip():
                self.blocks.append("```\n" + raw + "\n```")
            return
        if tag == "blockquote":
            self._flush()
            self._bq_depth = max(0, self._bq_depth - 1)
            return
        if tag in ("ul", "ol"):
            self._flush()
            if self._list_stack:
                self._list_stack.pop()
            return
        if tag == "li":
            self._flush()
            return
        if tag == "table" and self._table is not None:
            self._finish_table()
            return
        if self._table is not None:
            if tag == "tr" and self._row is not None:
                row = self._row
                if row:
                    if self._row_is_header and not self._table["_header_seen"]:
                        self._table["headers"] = row
                        self._table["_header_seen"] = True
                    else:
                        self._table["rows"].append(row)  # type: ignore[union-attr]
                self._row = None
            elif tag in ("th", "td") and self._cell_buf is not None:
                if self._row is not None:
                    self._row.append(_collapse("".join(self._cell_buf))[:200])
                self._cell_buf = None
            # fall through: a/button endtags inside cells still resolve
        if tag == "form":
            self._flush()
            if self._form_stack:
                self._form_stack.pop()
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            return

        # AX pending resolution (button/select/explicit-role/a-link text).
        for i in range(len(self._ax_pending) - 1, -1, -1):
            pending = self._ax_pending[i]
            if pending["tag"] == tag:
                ax = pending["ax"]  # type: ignore[assignment]
                if not ax.get("name"):  # type: ignore[union-attr]
                    ax["name"] = self._ax_text_since(int(pending["mark"]))[:80]  # type: ignore[index]
                if tag == "select":
                    self._finish_select()
                del self._ax_pending[i]
                break

        if tag == "textarea" and self._textarea_pending is not None:
            ax = self._textarea_pending["ax"]
            if not ax.get("value"):  # type: ignore[union-attr]
                ax["value"] = self._ax_text_since(  # type: ignore[index]
                    int(self._textarea_pending["mark"]))[:60]
            self._textarea_pending = None
            return
        if tag == "option" and self._option_buf is not None and self._select_pending is not None:
            text = _collapse("".join(self._option_buf))
            if text:
                entry = (text, self._option_selected or self._option_is_first)
                self._select_pending["values"].append(entry)  # type: ignore[union-attr]
            self._option_is_first = False
            self._option_buf = None
            return

        if tag in ("strong", "b") and not self._in_capture():
            self._buf.append("**")
        elif tag in ("em", "i") and not self._in_capture():
            self._buf.append("*")
        elif tag == "code" and not self._in_capture():
            self._buf.append("`")
        elif tag == "a" and self._link_stack:
            ctx = self._link_stack.pop()
            mark = int(ctx["mark"])
            inner = "".join(self._buf[mark:])
            del self._buf[mark:]
            text = _collapse(inner.replace("**", "").replace("`", "").replace("*", ""))
            href = ctx["href"]
            if href:
                self.links.append({"text": text, "href": href})
                if not self._in_capture():
                    label = text or href
                    sep = " " if self._buf and not self._buf[-1].endswith((" ", "\n")) else ""
                    self._buf.append(f"{sep}[{label}]({href})")
            elif text and not self._in_capture():
                self._buf.append(text)

    def _in_capture(self) -> bool:
        return bool(self._heading_level or self._pre_buf is not None
                    or self._cell_buf is not None or self._in_title)

    def _finish_select(self) -> None:
        if self._select_pending is None:
            return
        ax = self._select_pending["ax"]
        chosen = ""
        for text, selected in self._select_pending["values"]:  # type: ignore[union-attr]
            if selected:
                chosen = text
                break
        if not ax.get("value"):  # type: ignore[union-attr]
            ax["value"] = chosen[:60]  # type: ignore[index]
        self._select_pending = None
        self._option_is_first = True

    def _finish_table(self) -> None:
        assert self._table is not None
        if self._cell_buf is not None and self._row is not None:
            self._row.append(_collapse("".join(self._cell_buf))[:200])
            self._cell_buf = None
        if self._row:
            if self._row_is_header and not self._table["_header_seen"]:
                self._table["headers"] = self._row
            else:
                self._table["rows"].append(self._row)
            self._row = None
        # Cell text was mirrored into _buf only so AX-name capture inside
        # cells works; drop that mirror so it cannot leak as a stray block.
        del self._buf[int(self._table.get("_buf_mark", 0)):]
        self._flush()
        headers = list(self._table["headers"])  # type: ignore[arg-type]
        rows = list(self._table["rows"])  # type: ignore[arg-type]
        self.tables.append({
            "headers": headers,
            "rows": [list(r) for r in rows[:100]],
        })
        # Markdown needs a header row; the first data row stands in when the
        # page used td-only rows.
        md_header = headers or (rows[0] if rows else [])
        md_rows = rows[1:] if not headers and rows else rows
        if md_header:
            def cell(v: str) -> str:
                return v.replace("\\", "\\\\").replace("|", "\\|")

            width = len(md_header)
            lines = [
                "| " + " | ".join(cell(c) for c in md_header) + " |",
                "| " + " | ".join("---" for _ in range(width)) + " |",
            ]
            for r in md_rows[:100]:
                padded = list(r) + [""] * max(0, width - len(r))
                lines.append("| " + " | ".join(cell(c) for c in padded[:width]) + " |")
            self.blocks.append("\n".join(lines))
        self._table = None

    def handle_data(self, data: str) -> None:
        if self._ldjson_buf is not None:
            self._ldjson_buf.append(data)
            return
        if self._in_title:
            self.title += data
            return
        if self._skip_stack:
            return
        if self._pre_buf is not None:
            self._pre_buf.append(data)
            return
        if self._heading_level is not None:
            self._heading_buf.append(data)
            return
        if self._option_buf is not None:
            self._option_buf.append(data)
            return
        if self._cell_buf is not None:
            self._cell_buf.append(data)
            # Cell text also feeds link/ax-text capture buffers via _buf
            # marks; keep _buf in sync using a plain-text fragment.
            self._buf.append(data)
            return
        self._buf.append(data)

    def finish(self) -> None:
        self._flush()
        if self._heading_level is not None:
            text = _collapse("".join(self._heading_buf))
            if text:
                self.headings.append({"level": self._heading_level, "text": text})
                self.blocks.append("#" * self._heading_level + " " + text)
            self._heading_level = None


_LIST_ITEM_RE = re.compile(r"^(?:[-*+]|\d+\.)\s")


def _join_blocks(blocks: List[str]) -> str:
    """Join blocks with blank lines, except consecutive list items."""
    out: List[str] = []
    prev_list = False
    for block in blocks:
        is_list = bool(_LIST_ITEM_RE.match(block))
        if out:
            out.append("\n" if (is_list and prev_list) else "\n\n")
        out.append(block)
        prev_list = is_list
    return "".join(out)


def html_to_clean_markdown(html: str, base_url: str = "") -> str:
    """Deterministic HTML -> clean Markdown (scripts/nav/hidden removed)."""
    parser = _PageParser(base_url)
    parser.feed(html or "")
    parser.close()
    parser.finish()
    md = _join_blocks(parser.blocks)
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def _ax_tree_text(elements: List[Dict[str, object]]) -> str:
    """Match ``browser_agent.ax_tree_text`` line-for-line."""
    lines = ["[Root: document]"]
    for el in elements:
        extra = ""
        if el.get("href"):
            extra = f' href="{el["href"]}"'
        if el["role"] in _VALUE_ROLES and el.get("value"):
            extra = f' value="{el["value"]}"'
        if el.get("flags"):
            extra += " (" + ") (".join(str(f) for f in el["flags"]) + ")"
        lines.append(f'  [@{el["ref"]}: {el["role"]} "{el["name"]}"{extra}]')
    return "\n".join(lines)


def extract_web_page(
    html: str,
    url: str,
    *,
    scrub_pii: bool = True,
    max_tokens: Optional[int] = None,
    final_url: Optional[str] = None,
) -> Dict[str, object]:
    """Extract a fetched page into the StructuredPageExtract contract.

    Pure function of *html*: fetch policy (SSRF, redirects, byte caps) lives
    in the caller (``backend.routes.webdata`` + ``backend.core.egress``).
    The digest is taken over the final returned Markdown, so a caller can
    verify it against exactly the bytes it received.
    """
    html = html or ""
    parser = _PageParser(final_url or url)
    parser.feed(html)
    parser.close()
    parser.finish()

    raw_markdown = re.sub(r"\n{3,}", "\n\n", _join_blocks(parser.blocks)).strip()
    injections, markers, invisible = scan_prompt_injections(raw_markdown)

    markdown = raw_markdown
    pii_counts: Dict[str, int] = {kind: 0 for kind in _PII_KINDS}
    if scrub_pii:
        markdown, pii_counts = _scrub_pii_text(markdown)

    from backend.core.untrusted import strip_invisible

    markdown, _ = strip_invisible(markdown)

    truncated = False
    if max_tokens is not None:
        markdown, truncated = truncate_to_token_budget(markdown, max_tokens)

    raw_tokens = estimate_tokens(html)
    md_tokens = estimate_tokens(markdown)
    saved = max(0, raw_tokens - md_tokens)

    ax_elements: List[Dict[str, object]] = []
    for el in parser.ax_elements:
        ax_elements.append({
            "ref": el["ref"], "role": el["role"], "name": el["name"],
            "href": el["href"], "value": el["value"],
            "flags": list(el["flags"]),  # type: ignore[arg-type]
            "raw": _ax_tree_text([el]).splitlines()[-1].strip(),
        })

    return {
        "url": url,
        "final_url": final_url or url,
        "title": _collapse(parser.title),
        "description": parser.description,
        "canonical": parser.canonical,
        "language": parser.language,
        "markdown": markdown,
        "ax_tree": _ax_tree_text(parser.ax_elements),
        "ax_elements": ax_elements,
        "headings": parser.headings,
        "links": parser.links,
        "forms": parser.forms,
        "tables": parser.tables,
        "json_ld": parser.json_ld,
        "pii": {
            "scrubbed": bool(scrub_pii),
            "counts": pii_counts,
            "total": sum(pii_counts.values()),
        },
        "injections": injections,
        "injection_markers": markers,
        "removed_invisible": invisible,
        "tokens": {
            "raw_html": raw_tokens,
            "markdown": md_tokens,
            "saved": saved,
            "saved_pct": round(100.0 * saved / raw_tokens, 1) if raw_tokens else 0.0,
        },
        "truncated": truncated,
        "digest": hashlib.sha256(markdown.encode("utf-8", "replace")).hexdigest(),
        "llm_dependencies": "none",
    }
