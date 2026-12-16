"""
Deterministic main-content isolation for zero-LLM extraction
=============================================================

Opt-in ``main_only`` extraction (used by :mod:`backend.modules.web_extract`)
needs to strip site chrome from an article *before* the Markdown/AX/metadata
pass sees it. Doing it as a pure preprocessing step keeps every extracted
artifact (markdown, AX tree, links, headings, digest) consistent with the
returned content, while the whole-document path stays byte-identical.

Design constraints:

* **Stdlib only** — builds a lightweight position-aware tree from
  ``html.parser.HTMLParser``; no bs4/readability/trafilatura dependency.
* **Pure and deterministic** — same HTML in, same HTML out; no randomness, no
  clock, no network.
* **Conservative fallback** — if the page has no semantic content root
  (``<main>`` / ``role="main"`` / ``<article>``), the original document is
  returned untouched and the strategy is reported as ``"document"``. Listings
  and app shells without those tags keep their existing behaviour.
* **Semantic root first, density pruning second** — inside the chosen root,
  bottom-up pruning removes boilerplate descendants (navigation/aside/footer,
  link-dense menus, boilerplate class/id tokens, and reference/link-harvest
  sections). Evaluating children first lets a wrapper around a title survive
  once its link-dense language menu is removed.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Dict, List, Optional, Set, Tuple

from backend.core.html_semantics import is_declarative_shadow_template_attrs

__all__ = ["select_main_content"]

_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
_SKIP_TEXT_TAGS = {
    "script", "style", "noscript", "svg", "head", "title",
}


def _is_skipped_text_node(node: "_Node") -> bool:
    if node.tag == "template":
        return not is_declarative_shadow_template_attrs(node.attrs)
    return node.tag in _SKIP_TEXT_TAGS
_BLOCK_CLOSES_P = {
    "address", "article", "aside", "blockquote", "details", "dialog", "dd",
    "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form",
    "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "li",
    "main", "nav", "ol", "p", "pre", "section", "table", "ul",
}
_NEVER_PRUNE = {
    "html", "body", "main", "article", "a", "span", "strong", "b", "em", "i",
    "code", "pre", "img", "br", "small", "sup", "sub", "label", "input",
    "select", "textarea", "button", "option", "h1", "h2", "h3", "h4", "h5",
    "h6", "li", "td", "th", "tr", "p",
}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

# Tokens in class/id that mark site chrome rather than page content. Matched
# against each whitespace-separated token with '-'/'_' word boundaries, so
# "sidebar" matches "mw-sidebar" but not "sidebarmenu"? (token boundaries only).
_BOILERPLATE_TOKEN_RE = re.compile(
    r"(?:^|[-_])(?:"
    r"navbox|navbar|navigation|breadcrumbs?|sidebar|toc|table-of-contents|"
    r"editsection|reflist|references|catlinks|printfooter|noprint|"
    r"authority-control|skip-link|jump-link|mw-jump-link|"
    r"site-header|site-footer|page-footer|global-footer|global-header|"
    r"vector-header|vector-page-titlebar|vector-dropdown|mw-portlet|"
    r"cookie-banner|cookie-consent|consent-banner|newsletter|"
    r"sponsor|sponsored|advert|advertisement|promo|promotion|"
    r"social-share|share-buttons|related-posts|related-articles|"
    r"comment-list|comments|disqus|masthead|mw-empty-elt"
    r")(?:$|[-_])",
    re.I,
)

# Section headings that are link-harvest / citation apparatus in article pages.
_BOILERPLATE_HEADINGS = {
    "references", "external links", "external link", "see also",
    "further reading", "notes", "footnotes", "citations", "bibliography",
    "sources", "works cited", "read more", "related articles",
    "related links", "navboxes", "navigation", "notes and references",
    "references and notes", "literature",
}

# Roles that are chrome by ARIA definition.
_CHROME_ROLES = {"navigation", "complementary", "contentinfo", "banner"}


def _hidden(attrs: Dict[str, str]) -> bool:
    if "hidden" in attrs:
        return True
    if (attrs.get("aria-hidden") or "").strip().lower() == "true":
        return True
    style = re.sub(r"\s+", "", (attrs.get("style") or "").lower())
    if "display:none" in style or "visibility:hidden" in style:
        return True
    if re.search(r"(?:^|;)opacity:0(?:;|$)", style):
        return True
    return False


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


class _Node:
    __slots__ = (
        "tag", "attrs", "parent", "children", "start", "start_tag_end",
        "end", "own_text_len", "data", "text_len", "link_text", "link_count",
        "removed", "first_heading", "_heading_cache",
    )

    def __init__(self, tag: str, attrs: Dict[str, str], parent: Optional["_Node"],
                 start: int, start_tag_end: int):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: List["_Node"] = []
        self.start = start
        self.start_tag_end = start_tag_end
        self.end = -1
        self.own_text_len = 0
        self.data: List[str] = []
        self.text_len = 0
        self.link_text = 0
        self.link_count = 0
        self.removed = False
        self.first_heading: Optional["_Node"] = None
        self._heading_cache: Optional[str] = None


class _TreeBuilder(HTMLParser):
    """Position-aware tree builder tolerant of optional-end-tag HTML."""

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.html = html
        self._line_offsets = [0]
        for m in re.finditer("\n", html):
            self._line_offsets.append(m.end())
        self.root = _Node("#document", {}, None, 0, 0)
        self.root.end = len(html)
        self.stack: List[_Node] = [self.root]
        self._in_head = 0

    def _offset(self) -> int:
        line, col = self.getpos()
        base = self._line_offsets[line - 1] if line - 1 < len(self._line_offsets) else len(self.html)
        return min(len(self.html), base + col)

    def _attrs(self, attrs_list) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for k, v in attrs_list:
            out[(k or "").lower()] = v or ""
        return out

    def _auto_close(self, tag: str) -> None:
        """Close elements whose end tag HTML permits omitting."""
        top = self.stack[-1]
        if tag in _BLOCK_CLOSES_P and top.tag == "p":
            self.stack.pop()
        elif tag == "li" and top.tag == "li":
            self.stack.pop()
        elif tag in ("dt", "dd") and top.tag in ("dt", "dd"):
            self.stack.pop()
        elif tag == "tr":
            while len(self.stack) > 1 and self.stack[-1].tag in ("td", "th", "tr"):
                self.stack.pop()
        elif tag in ("td", "th"):
            while len(self.stack) > 1 and self.stack[-1].tag in ("td", "th"):
                self.stack.pop()
        elif tag == "option" and top.tag == "option":
            self.stack.pop()
        elif tag in ("thead", "tbody", "tfoot"):
            while len(self.stack) > 1 and self.stack[-1].tag in ("td", "th", "tr", "thead", "tbody", "tfoot"):
                self.stack.pop()

    def handle_starttag(self, tag, attrs_list):
        tag = tag.lower()
        start = self._offset()
        raw = self.get_starttag_text() or ""
        start_end = min(len(self.html), start + len(raw))
        attrs = self._attrs(attrs_list)
        self._auto_close(tag)
        parent = self.stack[-1]
        node = _Node(tag, attrs, parent, start, start_end)
        parent.children.append(node)
        if tag == "head":
            self._in_head += 1
        if tag not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs_list):
        tag = tag.lower()
        start = self._offset()
        raw = self.get_starttag_text() or ""
        start_end = min(len(self.html), start + len(raw))
        parent = self.stack[-1]
        node = _Node(tag, self._attrs(attrs_list), parent, start, start_end)
        node.end = start_end
        parent.children.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        start = self._offset()
        close_end = self.html.find(">", start)
        close_end = len(self.html) if close_end < 0 else close_end + 1
        # Find the nearest matching open element; close anything above it too
        # (malformed markup: an unclosed <span> inside a closed <p>).
        idx = None
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                idx = i
                break
        if idx is None:
            return
        for node in self.stack[idx + 1:]:
            node.end = start
        self.stack[idx].end = close_end
        if tag == "head" and self._in_head:
            self._in_head -= 1
        del self.stack[idx:]

    def handle_data(self, data):
        if not data:
            return
        parent = self.stack[-1]
        text = _collapse(data)
        if text:
            # Direct data belongs to the deepest open element; enough for
            # visible-text stats and heading labels.
            parent.own_text_len += len(text) + 1
            parent.data.append(text)

    def close(self):
        super().close()
        end = len(self.html)
        for node in self.stack[1:]:
            if node.end < 0:
                node.end = end
        self.root.end = end

    def finish(self):
        # Ensure every node gets an end offset even if markup was truncated.
        end = len(self.html)
        for node in self.stack[1:]:
            if node.end < 0:
                node.end = end


def _node_text(node: _Node, *, limit: int = 200) -> str:
    """Concatenated own text for a heading node (small subtrees only)."""
    parts: List[str] = []
    total = 0

    def walk(n: _Node) -> None:
        nonlocal total
        if total >= limit or _is_skipped_text_node(n):
            return
        for chunk in n.data:
            if chunk:
                parts.append(chunk)
                total += len(chunk) + 1
                if total >= limit:
                    return
        for child in n.children:
            walk(child)

    walk(node)
    return _collapse(" ".join(p for p in parts if p))[:limit]


def _compute_stats(node: _Node, hidden_ancestor: bool = False) -> None:
    """Post-order visible-text / link-density stats."""
    hidden = hidden_ancestor or _hidden(node.attrs) or _is_skipped_text_node(node)
    node.text_len = 0 if hidden else node.own_text_len
    node.link_text = 0
    node.link_count = 0
    node.first_heading = None

    if node.tag in _HEADING_TAGS and not hidden:
        node.first_heading = node

    is_link = node.tag == "a" and "href" in node.attrs and not hidden
    for child in node.children:
        _compute_stats(child, hidden)
        if hidden:
            continue
        node.text_len += child.text_len
        if is_link:
            node.link_text += child.text_len
        else:
            node.link_text += child.link_text
            node.link_count += child.link_count
        if node.first_heading is None and child.first_heading is not None:
            node.first_heading = child.first_heading
    if is_link:
        # Include the anchor's own text as link text.
        own = 0 if hidden else node.own_text_len
        node.link_text += own
        node.link_count = 1


def _heading_label(node: _Node) -> str:
    h = node.first_heading
    if h is None or h is node:
        return ""
    if h._heading_cache is None:
        h._heading_cache = _node_text(h).lower()
    return h._heading_cache or ""


def _token_is_boilerplate(node: _Node) -> bool:
    tokens: List[str] = []
    cls = node.attrs.get("class")
    if cls:
        tokens.extend(cls.split())
    nid = node.attrs.get("id")
    if nid:
        tokens.append(nid)
    for token in tokens:
        if not token:
            continue
        if _BOILERPLATE_TOKEN_RE.search(token):
            return True
    return False


def _prune_node(node: _Node, is_root: bool, removed_ranges: List[Tuple[int, int]]) -> bool:
    """Bottom-up prune. Returns False when *node* itself is removed.

    Recomputes effective stats from children that survived so a wrapper with a
    removed language dropdown is judged on what remains.
    """
    if _is_skipped_text_node(node) or _hidden(node.attrs):
        return True  # parser skips it anyway; leave its bytes alone

    kept_children: List[_Node] = []
    for child in node.children:
        if _prune_node(child, False, removed_ranges):
            kept_children.append(child)
    node.children = kept_children

    # Recompute effective visible/link stats after child removals.
    hidden = _hidden(node.attrs) or _is_skipped_text_node(node)
    node.text_len = 0 if hidden else node.own_text_len
    node.link_text = 0
    node.link_count = 0
    node.first_heading = node if (node.tag in _HEADING_TAGS and not hidden) else None
    is_link = node.tag == "a" and "href" in node.attrs and not hidden
    for child in node.children:
        node.text_len += child.text_len
        if is_link:
            node.link_text += child.text_len
        else:
            node.link_text += child.link_text
            node.link_count += child.link_count
        if node.first_heading is None and child.first_heading is not None:
            node.first_heading = child.first_heading
    if is_link:
        node.link_text += 0 if hidden else node.own_text_len
        node.link_count = 1

    if is_root:
        return True

    tag = node.tag
    role = (node.attrs.get("role") or "").strip().lower()
    remove = False

    # 1. Structural chrome by tag/role.
    if tag in ("nav", "aside", "footer") or role in _CHROME_ROLES:
        remove = True

    # 2. Boilerplate class/id tokens.
    if not remove and _token_is_boilerplate(node):
        remove = True

    # 3. Link-harvest / citation apparatus sections by heading + link density.
    if not remove and tag in ("section", "div", "details") and node.text_len >= 40:
        label = _heading_label(node)
        if label and label.rstrip(":") in _BOILERPLATE_HEADINGS:
            ld = node.link_text / max(1, node.text_len)
            if node.link_count >= 3 and ld >= 0.15:
                remove = True

    # 4. Density pruning of container elements. Never prune inline text tags
    #    or headings; this targets menus, navboxes, tag clouds, link lists.
    if not remove and tag not in _NEVER_PRUNE and node.text_len >= 60:
        ld = node.link_text / max(1, node.text_len)
        if node.text_len >= 120 and node.link_count >= 3 and ld >= 0.5:
            remove = True
        elif node.link_count >= 4 and ld >= 0.65:
            remove = True

    # 5. Empty non-content containers (keep void/media/layout tags intact).
    if (not remove and tag in ("div", "section", "ul", "ol") and node.text_len == 0
            and not node.attrs.get("id") and not node.attrs.get("class")
            and not any(c.tag in ("img", "video", "canvas", "iframe", "input",
                                  "button", "form", "table") for c in node.children)):
        # Leave empty structural nodes alone; they cost no tokens and removing
        # them can break anchor/JS assumptions for callers that reuse HTML.
        remove = False

    if remove:
        removed_ranges.append((node.start, node.end))
        return False
    return True


def _top_level(nodes: List[_Node]) -> List[_Node]:
    """Drop nodes whose ancestor is also in *nodes*."""
    ids: Set[int] = {id(n) for n in nodes}
    out: List[_Node] = []
    for n in nodes:
        p = n.parent
        nested = False
        while p is not None:
            if id(p) in ids:
                nested = True
                break
            p = p.parent
        if not nested:
            out.append(n)
    out.sort(key=lambda n: n.start)
    return out


def _find(node: _Node, tag: str) -> Optional[_Node]:
    if node.tag == tag:
        return node
    for c in node.children:
        found = _find(c, tag)
        if found is not None:
            return found
    return None


def _subtract_ranges(start: int, end: int,
                     removals: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Return kept sub-intervals of [start, end) after removing ranges."""
    if not removals:
        return [(start, end)] if end > start else []
    clipped = sorted(
        (max(start, a), min(end, b)) for a, b in removals
        if min(end, b) > max(start, a)
    )
    merged: List[List[int]] = []
    for a, b in clipped:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    kept: List[Tuple[int, int]] = []
    cur = start
    for a, b in merged:
        if a > cur:
            kept.append((cur, a))
        cur = max(cur, b)
    if cur < end:
        kept.append((cur, end))
    return kept


def select_main_content(html: str) -> Tuple[str, Dict[str, object]]:
    """Extract the main article region and prune boilerplate inside it.

    Returns ``(pruned_html, stats)`` where *stats* has ``strategy``
    (``"main"`` | ``"article"`` | ``"document"``), ``applied`` (bool),
    ``removed_elements`` (int), and ``root_text_len`` (int).
    """
    html = html or ""
    stats: Dict[str, object] = {
        "strategy": "document",
        "applied": False,
        "removed_elements": 0,
        "root_text_len": 0,
    }
    if not html.strip():
        return html, stats

    try:
        parser = _TreeBuilder(html)
        parser.feed(html)
        parser.close()
        root = parser.root
        _compute_stats(root)

        all_nodes = _all_nodes(root)
        mains = [n for n in all_nodes
                 if n.tag == "main" or (n.attrs.get("role") or "").strip().lower() == "main"]
        mains = [n for n in _top_level(mains) if n.text_len > 0]
        articles = [n for n in all_nodes if n.tag == "article"]
        articles = [n for n in _top_level(articles) if n.text_len > 0]

        selected: List[_Node] = []
        strategy = "document"
        if mains:
            selected = [max(mains, key=lambda n: (n.text_len, -n.start))]
            strategy = "main"
        elif articles:
            selected = articles
            strategy = "article"
        if not selected:
            return html, stats

        root_text = sum(n.text_len for n in selected)
        if root_text <= 0:
            return html, stats

        removed_ranges: List[Tuple[int, int]] = []
        for node in selected:
            _prune_node(node, True, removed_ranges)

        # Serialise: keep document head (title/meta/lang/JSON-LD) plus the
        # chosen content roots, with pruned subtrees cut out.
        pieces: List[str] = []
        html_node = _find(root, "html")
        head_node = _find(root, "head")
        if html_node is not None:
            pieces.append(html[html_node.start:html_node.start_tag_end])
        if head_node is not None and head_node.end > head_node.start:
            pieces.append(html[head_node.start:head_node.end])
        if html_node is not None:
            pieces.append("<body>")
        for node in selected:
            for a, b in _subtract_ranges(node.start, node.end, removed_ranges):
                pieces.append(html[a:b])
        if html_node is not None:
            pieces.append("</body></html>")

        pruned = "\n".join(p for p in pieces if p)
    except (RecursionError, ValueError, IndexError, KeyError):
        # Adversarial markup (thousands of nested tags) must never break
        # extraction: fall back to the untouched document.
        return html, stats
    stats["strategy"] = strategy
    stats["applied"] = True
    stats["removed_elements"] = len(removed_ranges)
    stats["root_text_len"] = root_text
    return pruned, stats


def _all_nodes(node: _Node) -> List[_Node]:
    out: List[_Node] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        out.append(cur)
        if cur.children:
            stack.extend(reversed(cur.children))
    return out
