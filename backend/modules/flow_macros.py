"""Workflow memory: parameterised flow macros keyed by origin + goal.

Agent Workflow Memory is one of the largest measured harness wins, but an
ungoverned skill library is harmful: every saved flow getting replayed as if
it were verified drifts, accumulates stale locators and poisons future runs.
This module implements the governed subset on Jambubrowser's existing flow
language:

* a macro is keyed by **origin + normalised goal** — never global, never
  cross-site;
* input values are parameterised into ``{{placeholders}}`` before storage,
  so credentials and query values are not persisted verbatim;
* approval flags/tokens are stripped (a replayed macro still goes through the
  session's approval rails);
* **outcome admission**: a macro starts as ``candidate`` and is only promoted
  to ``admitted`` after repeated successful outcomes;
* **drift retirement**: consecutive failures or a poor rolling success rate
  move a macro to ``retired`` and exclude it from matching;
* a changed step list bumps the macro version and resets it to candidate;
* the active set is bounded per origin and globally, with weakest-first
  eviction.

Persistence is a single JSON document (atomic replace), small by design.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

log = logging.getLogger("jambu.flow_macros")

_DEFAULT_PATH = os.path.expanduser("~/.jambubrowser/flow_macros.json")
MAX_MACROS = 200
MAX_PER_ORIGIN = 25
MAX_MACRO_STEPS = 100
ADMIT_AFTER = 2
RETIRE_AFTER = 2
MIN_USES_FOR_RATE_RETIRE = 4
MIN_SUCCESS_RATE = 0.5
DEFAULT_MATCH_OVERLAP = 0.6

_PLACEHOLDER_RE = re.compile(r"\{\{([a-zA-Z0-9_]+)\}\}")
_VALID_KEY_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_APPROVAL_KEYS = ("approve", "approval_token")
_STATUSES = ("candidate", "admitted", "retired")


def normalize_origin(url: str) -> str:
    """Return ``scheme://host[:port]`` for a URL, lowercased, default port dropped."""
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("origin is required")
    parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if scheme not in ("http", "https") or not host:
        raise ValueError(f"not an http(s) origin: {url!r}")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"invalid port in origin: {url!r}") from exc
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        if ":" in host:
            return f"{scheme}://[{host}]:{port}"
        return f"{scheme}://{host}:{port}"
    if ":" in host:
        return f"{scheme}://[{host}]"
    return f"{scheme}://{host}"


def normalize_goal(goal: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace — stable goal signature."""
    text = (goal or "").lower()
    text = re.sub(r"[^a-z0-9\s]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokens(key: str) -> set[str]:
    return set(key.split())


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _macro_id(origin: str, goal_key: str) -> str:
    digest = hashlib.sha256(f"{origin}\x1f{goal_key}".encode("utf-8")).hexdigest()
    return digest[:12]


def placeholder_names(steps: Any) -> list[str]:
    """Sorted unique ``{{placeholder}}`` names present in *steps*."""
    found: set[str] = set()
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        for key, value in step.items():
            if key == "action":
                continue
            found.update(_PLACEHOLDER_RE.findall(json.dumps(value, default=str)))
    return sorted(found)


def _replace_strings(value: Any, transform) -> Any:
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, list):
        return [_replace_strings(item, transform) for item in value]
    if isinstance(value, dict):
        return {
            k: (v if k == "action" else _replace_strings(v, transform))
            for k, v in value.items()
        }
    return value


def _clean_step(step: dict) -> dict:
    clean = copy.deepcopy(step)
    for key in _APPROVAL_KEYS:
        clean.pop(key, None)
    # Refs are session-scoped; a human-readable target survives a new session.
    if clean.get("target") or clean.get("name"):
        clean.pop("ref", None)
    return clean


def clean_steps(steps: Any) -> list[dict]:
    """Copy flow steps for durable storage: no approvals, no session-scoped refs."""
    if not isinstance(steps, list):
        raise ValueError("steps must be a list of flow step objects")
    cleaned: list[dict] = []
    for item in steps:
        if not isinstance(item, dict):
            raise ValueError("every flow step must be an object")
        action = str(item.get("action") or "").strip()
        if not action:
            raise ValueError("every flow step needs an action")
        cleaned.append(_clean_step(item))
    if not cleaned:
        raise ValueError("flow has no steps")
    if len(cleaned) > MAX_MACRO_STEPS:
        raise ValueError(f"flow has too many steps (max {MAX_MACRO_STEPS})")
    return cleaned


def parameterize_steps(steps: list[dict], inputs: Optional[dict] = None) -> list[dict]:
    """Replace input values in *steps* with ``{{name}}`` placeholders.

    Exact field matches always become placeholders; substring replacement only
    applies to values of at least 4 characters so a short token cannot mangle
    unrelated text. The ``action`` field is never rewritten.
    """
    values: list[tuple[str, str]] = []
    for name, value in (inputs or {}).items():
        key = str(name).strip()
        if not key or not _VALID_KEY_RE.fullmatch(key):
            continue
        text = "" if value is None else str(value)
        if text:
            values.append((key, text))
    if not values:
        return copy.deepcopy(steps)
    # Longest literal first so one value cannot shadow a longer one.
    values.sort(key=lambda pair: len(pair[1]), reverse=True)

    def transform(text: str) -> str:
        out = text
        for key, literal in values:
            token = "{{" + key + "}}"
            if out == literal:
                return token
            if len(literal) >= 4 and literal in out:
                out = out.replace(literal, token)
        return out

    return [_replace_strings(step, transform) for step in steps]


def render_steps(steps: list[dict],
                 inputs: Optional[dict] = None) -> tuple[list[dict], list[str]]:
    """Substitute placeholders in a stored macro; report missing input names.

    Substitution happens in one regex pass over the original template, so a
    value containing ``{{other}}`` cannot inject a second substitution.
    """
    provided = inputs if isinstance(inputs, dict) else {}
    missing: set[str] = set()

    def repl(match: re.Match) -> str:
        name = match.group(1)
        if name not in provided:
            missing.add(name)
            return match.group(0)
        value = provided[name]
        return "" if value is None else str(value)

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return _PLACEHOLDER_RE.sub(repl, value)
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        return value

    rendered = [walk(copy.deepcopy(step)) for step in steps or []]
    return rendered, sorted(missing)


def steps_fingerprint(steps: list[dict]) -> str:
    """Stable hash of a cleaned step list for drift/version comparison."""
    payload = json.dumps(steps, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FlowMacroLibrary:
    """Thread-safe, persistent store of governed workflow macros."""

    def __init__(
        self,
        path: Optional[str] = None,
        *,
        max_entries: int = MAX_MACROS,
        max_per_origin: int = MAX_PER_ORIGIN,
        admit_after: int = ADMIT_AFTER,
        retire_after: int = RETIRE_AFTER,
        min_success_rate: float = MIN_SUCCESS_RATE,
        min_uses_for_rate_retire: int = MIN_USES_FOR_RATE_RETIRE,
    ):
        self._path = Path(path or os.environ.get("JAMBU_FLOW_MACRO_PATH") or _DEFAULT_PATH)
        self._lock = threading.RLock()
        self._entries: dict[str, dict[str, Any]] = {}
        self._loaded = False
        self.max_entries = max(1, int(max_entries))
        self.max_per_origin = max(1, int(max_per_origin))
        self.admit_after = max(1, int(admit_after))
        self.retire_after = max(1, int(retire_after))
        self.min_success_rate = float(min_success_rate)
        self.min_uses_for_rate_retire = max(2, int(min_uses_for_rate_retire))

    # -- persistence --------------------------------------------------------

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            raw = data.get("entries") or {}
            entries: dict[str, dict[str, Any]] = {}
            if isinstance(raw, dict):
                for item in raw.values():
                    if isinstance(item, dict) and item.get("id"):
                        entries[str(item["id"])] = item
            self._entries = entries
        except (OSError, ValueError):
            self._entries = {}

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "saved_at": time.time(),
                "entries": self._entries,
            }
            tmp = self._path.with_suffix(self._path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as exc:
            log.warning("flow macro library not persisted: %s", exc)

    # -- summaries ----------------------------------------------------------

    def summary(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Compact macro metadata (no step list) for listings and responses."""
        return {
            "id": entry.get("id"),
            "origin": entry.get("origin"),
            "goal": entry.get("goal"),
            "goal_key": entry.get("goal_key"),
            "version": int(entry.get("version", 1)),
            "status": entry.get("status", "candidate"),
            "placeholders": list(entry.get("placeholders") or []),
            "steps_count": len(entry.get("steps") or []),
            "uses": int(entry.get("uses", 0)),
            "successes": int(entry.get("successes", 0)),
            "failures": int(entry.get("failures", 0)),
            "success_rate": float(entry.get("success_rate", 0.0)),
            "consecutive_failures": int(entry.get("consecutive_failures", 0)),
            "source": entry.get("source", ""),
            "last_outcome": entry.get("last_outcome", ""),
            "created_at": entry.get("created_at"),
            "updated_at": entry.get("updated_at"),
            "admitted_at": entry.get("admitted_at"),
            "retired_at": entry.get("retired_at"),
        }

    # -- writes -------------------------------------------------------------

    def observe(
        self,
        origin: str,
        goal: str,
        steps: list[dict],
        inputs: Optional[dict] = None,
        *,
        success: bool = True,
        source: str = "planned",
    ) -> dict[str, Any]:
        """Record an observed flow outcome, creating/versioning the macro.

        Returns the full entry (with steps). Raises ``ValueError`` for an
        invalid origin/goal/steps; empty steps are rejected.
        """
        origin_n = normalize_origin(origin)
        goal_key = normalize_goal(goal)
        if not goal_key:
            raise ValueError("goal is required")
        cleaned = parameterize_steps(clean_steps(steps), inputs or {})
        macro_id = _macro_id(origin_n, goal_key)
        with self._lock:
            self._load()
            now = time.time()
            entry = self._entries.get(macro_id)
            if entry is None:
                entry = {
                    "id": macro_id,
                    "origin": origin_n,
                    "goal": str(goal).strip(),
                    "goal_key": goal_key,
                    "steps": cleaned,
                    "placeholders": placeholder_names(cleaned),
                    "version": 1,
                    "status": "candidate",
                    "uses": 0,
                    "successes": 0,
                    "failures": 0,
                    "success_rate": 0.0,
                    "consecutive_failures": 0,
                    "created_at": now,
                    "updated_at": now,
                    "admitted_at": None,
                    "retired_at": None,
                    "last_outcome": "",
                    "source": str(source or ""),
                }
                self._entries[macro_id] = entry
            elif steps_fingerprint(entry.get("steps") or []) != steps_fingerprint(cleaned):
                entry["version"] = int(entry.get("version", 1)) + 1
                entry["steps"] = cleaned
                entry["placeholders"] = placeholder_names(cleaned)
                entry["status"] = "candidate"
                entry["uses"] = 0
                entry["successes"] = 0
                entry["failures"] = 0
                entry["success_rate"] = 0.0
                entry["consecutive_failures"] = 0
                entry["admitted_at"] = None
                entry["retired_at"] = None
                entry["last_outcome"] = ""
                entry["updated_at"] = now
                entry["source"] = str(source or entry.get("source") or "")
            else:
                entry["goal"] = str(goal).strip()
                entry["updated_at"] = now
            self._apply_outcome(entry, bool(success), detail="")
            self._evict_if_needed()
            self._save()
            return copy.deepcopy(entry)

    def record_outcome_for(
        self, origin: str, goal: str, success: bool, detail: str = "",
    ) -> Optional[dict[str, Any]]:
        """Record an outcome against the existing macro for origin + goal."""
        origin_n = normalize_origin(origin)
        goal_key = normalize_goal(goal)
        macro_id = _macro_id(origin_n, goal_key)
        return self.record_outcome(macro_id, success, detail)

    def record_outcome(
        self, macro_id: str, success: bool, detail: str = "",
    ) -> Optional[dict[str, Any]]:
        """Apply a replay/run outcome to a macro and persist it."""
        with self._lock:
            self._load()
            entry = self._entries.get(str(macro_id))
            if entry is None:
                return None
            self._apply_outcome(entry, bool(success), detail)
            self._save()
            return copy.deepcopy(entry)

    def retire(self, macro_id: str) -> Optional[dict[str, Any]]:
        """Manually retire a macro so it stops matching."""
        with self._lock:
            self._load()
            entry = self._entries.get(str(macro_id))
            if entry is None:
                return None
            entry["status"] = "retired"
            entry["retired_at"] = time.time()
            entry["updated_at"] = entry["retired_at"]
            entry["last_outcome"] = "retired"
            self._save()
            return copy.deepcopy(entry)

    def remove(self, macro_id: str) -> bool:
        """Delete a macro. Returns True when it existed."""
        with self._lock:
            self._load()
            existed = self._entries.pop(str(macro_id), None) is not None
            if existed:
                self._save()
            return existed

    def clear(self) -> int:
        """Delete all macros. Returns the number removed."""
        with self._lock:
            self._load()
            count = len(self._entries)
            self._entries = {}
            self._save()
            return count

    # -- reads --------------------------------------------------------------

    def get(self, macro_id: str) -> Optional[dict[str, Any]]:
        """Fetch one full macro entry (including steps) by id."""
        with self._lock:
            self._load()
            entry = self._entries.get(str(macro_id))
            return copy.deepcopy(entry) if entry is not None else None

    def lookup(self, origin: str, goal: str) -> Optional[dict[str, Any]]:
        """Fetch the macro for an exact origin+goal regardless of status."""
        origin_n = normalize_origin(origin)
        goal_key = normalize_goal(goal)
        with self._lock:
            self._load()
            entry = self._entries.get(_macro_id(origin_n, goal_key))
            return copy.deepcopy(entry) if entry is not None else None

    def match(
        self,
        origin: str,
        goal: str,
        *,
        min_overlap: float = DEFAULT_MATCH_OVERLAP,
    ) -> Optional[dict[str, Any]]:
        """Best *admitted* macro for an origin+goal, exact first then fuzzy."""
        origin_n = normalize_origin(origin)
        goal_key = normalize_goal(goal)
        if not goal_key:
            return None
        with self._lock:
            self._load()
            pool = [
                entry for entry in self._entries.values()
                if entry.get("origin") == origin_n and entry.get("status") == "admitted"
            ]
            for entry in pool:
                if entry.get("goal_key") == goal_key:
                    return copy.deepcopy(entry)
            query_tokens = _tokens(goal_key)
            candidates: list[tuple[float, float, dict[str, Any]]] = []
            for entry in pool:
                overlap = _jaccard(query_tokens, _tokens(str(entry.get("goal_key") or "")))
                if overlap >= min_overlap:
                    score = overlap * 0.7 + float(entry.get("success_rate", 0.0)) * 0.3
                    candidates.append((score, float(entry.get("updated_at", 0.0)), entry))
            if not candidates:
                return None
            candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
            return copy.deepcopy(candidates[0][2])

    def list(
        self,
        *,
        origin: str = "",
        status: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List macro summaries, optionally filtered by origin and status."""
        origin_n = normalize_origin(origin) if origin else ""
        status_n = str(status or "").strip().lower()
        with self._lock:
            self._load()
            rows = []
            for entry in self._entries.values():
                if origin_n and entry.get("origin") != origin_n:
                    continue
                if status_n and entry.get("status") != status_n:
                    continue
                rows.append(entry)
            rows.sort(key=lambda e: float(e.get("updated_at", 0.0)), reverse=True)
            return [self.summary(entry) for entry in rows[:max(1, int(limit))]]

    def __len__(self) -> int:
        with self._lock:
            self._load()
            return len(self._entries)

    # -- internals ----------------------------------------------------------

    def _apply_outcome(self, entry: dict[str, Any], success: bool, detail: str) -> None:
        now = time.time()
        uses = int(entry.get("uses", 0)) + 1
        successes = int(entry.get("successes", 0)) + (1 if success else 0)
        failures = int(entry.get("failures", 0)) + (0 if success else 1)
        entry["uses"] = uses
        entry["successes"] = successes
        entry["failures"] = failures
        entry["success_rate"] = round(successes / max(uses, 1), 3)
        entry["updated_at"] = now
        if detail:
            entry["last_detail"] = str(detail)[:200]
        status = entry.get("status", "candidate")
        if success:
            entry["consecutive_failures"] = 0
            entry["last_outcome"] = "ok"
            if status == "candidate" and successes >= self.admit_after and (
                entry["success_rate"] >= self.min_success_rate
            ):
                entry["status"] = "admitted"
                entry["admitted_at"] = now
        else:
            consecutive = int(entry.get("consecutive_failures", 0)) + 1
            entry["consecutive_failures"] = consecutive
            entry["last_outcome"] = "failed"
            rate_retire = (
                uses >= self.min_uses_for_rate_retire
                and entry["success_rate"] < self.min_success_rate
            )
            if status in ("candidate", "admitted") and (
                consecutive >= self.retire_after or rate_retire
            ):
                entry["status"] = "retired"
                entry["retired_at"] = now
                entry["last_outcome"] = "retired"

    def _weakness(self, entry: dict[str, Any]) -> tuple:
        rank = {"retired": 0, "candidate": 1, "admitted": 2}.get(
            str(entry.get("status") or "candidate"), 1,
        )
        return (
            rank,
            float(entry.get("success_rate", 0.0)),
            float(entry.get("updated_at", 0.0)),
        )

    def _evict_if_needed(self) -> None:
        while len(self._entries) > self.max_entries:
            victim = min(self._entries.values(), key=self._weakness)
            self._entries.pop(victim["id"], None)
        by_origin: dict[str, list[dict[str, Any]]] = {}
        for entry in self._entries.values():
            by_origin.setdefault(str(entry.get("origin") or ""), []).append(entry)
        for rows in by_origin.values():
            while len(rows) > self.max_per_origin:
                victim = min(rows, key=self._weakness)
                rows.remove(victim)
                self._entries.pop(victim["id"], None)


_LIBRARY: Optional[FlowMacroLibrary] = None
_LIBRARY_LOCK = threading.Lock()


def get_flow_macro_library() -> FlowMacroLibrary:
    """Return the process-wide flow macro library."""
    global _LIBRARY
    with _LIBRARY_LOCK:
        if _LIBRARY is None:
            _LIBRARY = FlowMacroLibrary()
        return _LIBRARY


def reset_flow_macro_library() -> None:
    """Drop the cached library (tests / env changes)."""
    global _LIBRARY
    with _LIBRARY_LOCK:
        _LIBRARY = None


def describe_macro(entry: Optional[dict[str, Any]]) -> str:
    """One-line human summary of a macro version/outcome record."""
    if not entry:
        return "no macro"
    return (
        f"v{int(entry.get('version', 1))} {entry.get('status', 'candidate')} "
        f"({int(entry.get('successes', 0))}/{int(entry.get('uses', 0))} ok"
        + (f", {entry.get('goal', '')[:60]}" if entry.get("goal") else "")
        + ")"
    )
