"""Browser session MCP tools.

Hardened agent browser sessions (open, act, receipts).

Tools are plain async functions here; ``register(mcp)`` applies FastMCP's
decorator to each one, so a tool can be read, imported and unit-tested
without an MCP server in the loop.
"""
from __future__ import annotations

import json

from backend.mcp_tools import _shared


async def browser_session_open(allow_domains: str, require_approval: bool = True,
                               network_mode: str = "", profile: str = "",
                               mandate_id: int = 0, actor: str = "",
                               actor_token: str = "",
                               allow_private: bool = False) -> str:
    """
    Open an isolated browser session for agent-driven work, restricted to a
    domain allowlist. Navigations outside it are refused; irreversible-looking
    actions need ``approve=true``; PII is scrubbed from snapshots.

    Args:
        allow_domains: Comma-separated domains the session may visit (subdomains allowed)
        require_approval: Require approve=true for input actions inside the allowlist
        network_mode: "" uses the engine default (offline); "offline" allows
            loopback only, "local" adds private LAN, "online" is explicit
            internet access. Use "offline" to test a local web app with no
            outbound network.
        profile: Optional named encrypted profile to seed storage_state
            (cookies/localStorage) at context creation.
        mandate_id: Optional capability-scoped team mandate id (0 = none).
            When set, allow_domains must fit the mandate origins and every
            mutating action consumes its action budget / checks capability.
        actor: Optional member email for mandate RBAC in asserted mode
            (X-Jambu-Actor); ignored in signed mode.
        actor_token: Signed mandate actor token (X-Jambu-Actor-Token) minted
            via POST /browser/mandates/actor-tokens; required in default signed
            actor-auth mode when the mandate has member roles.
        allow_private: Permit loopback/private targets in ``online`` mode
            (the offline/local modes already admit them). Required to drive a
            localhost dev server in online mode; without it the request
            policy aborts the navigation (``egress_policy``).
    """
    domains = [d.strip() for d in (allow_domains or "").split(",") if d.strip()]
    if not domains:
        return _shared.failure(
            "allow_domains must be a non-empty comma-separated list (sessions fail closed)",
            code="invalid_argument",
        )
    payload = {
        "allow_domains": domains, "require_approval": require_approval,
    }
    if allow_private:
        payload["allow_private"] = True
    if network_mode:
        payload["network_mode"] = network_mode.strip().lower()
    if profile:
        payload["profile"] = profile.strip()
    if mandate_id:
        payload["mandate_id"] = int(mandate_id)
    if actor.strip():
        payload["actor"] = actor.strip()
    if actor_token.strip():
        payload["actor_token"] = actor_token.strip()
    result = await _shared.call_engine("POST", "/browser/sessions", payload, timeout=60.0)
    if "error" in result:
        return _shared.engine_failure("Session open failed", result)
    mandate = result.get("mandate")
    mandate_line = ""
    if isinstance(mandate, dict):
        mandate_line = (
            f"\n- mandate: #{mandate.get('id')} {mandate.get('name')} "
            f"({mandate.get('status')}, {mandate.get('remaining_actions')} actions left)"
        )
    return (
        f"Session {result['session_id']} open\n"
        f"- allowlisted: {', '.join(result['allow_domains'])}\n"
        f"- approval required: {result['require_approval']}"
        f"{mandate_line}\n"
        f"- snapshot next: browser_session_snapshot"
    )


def _generation_note(data: dict, *, prefix: str = " · ") -> str:
    """Render the snapshot generation when the engine supplied one."""
    gen = data.get("generation") if isinstance(data, dict) else None
    if gen is None:
        return ""
    return f"{prefix}generation {gen}"


def _render_compact(view: dict) -> str:
    """Render a compact observation (columns/rows or a delta) for a model.

    The projector already dropped default-valued cells, so cells are joined
    positionally against ``columns`` rather than as key/value pairs. Any
    omission the projector reported is surfaced verbatim instead of being
    silently trimmed — a model that cannot see 12 rows must be told so.
    """
    gen = _generation_note(view)
    lines = [f"# {view.get('title', '')} — {view.get('url', '')}{gen}\n"]
    columns = view.get("columns") or []
    delta = view.get("delta")

    def row(cells: list) -> str:
        return " | ".join(str(c) for c in cells if c not in (None, ""))

    if delta:
        counts = delta.get("counts") or {}
        lines.append(
            f"## changed since last snapshot "
            f"(+{counts.get('added', 0)} ~{counts.get('changed', 0)} "
            f"-{counts.get('removed', 0)})\n"
        )
        for entry in delta.get("added") or []:
            lines.append(f"- added `{row(entry)}`")
        for entry in delta.get("changed") or []:
            lines.append(f"- changed `{row(entry.get('before', []))}` -> `{row(entry.get('after', []))}`")
        for name in delta.get("removed") or []:
            lines.append(f"- removed {name}")
    else:
        lines.append(f"## {view.get('shown', 0)} of {view.get('total', 0)} elements")
        lines.append(f"columns: {' | '.join(columns)}\n")
        for entry in view.get("rows") or []:
            lines.append(f"- `{row(entry)}`")

    if view.get("text"):
        matches = view["text"].get("matches") or []
        lines.append("\nPage text matches:")
        lines.extend(f"  {m}" for m in matches)

    footer = []
    if view.get("hidden_omitted"):
        footer.append(f"{view['hidden_omitted']} hidden")
    if view.get("omitted"):
        footer.append("omitted: " + ", ".join(view["omitted"]))
    if view.get("hint"):
        footer.append(view["hint"])
    if footer:
        lines.append("\n(" + " — ".join(footer) + ")")
    security = view.get("security")
    if isinstance(security, dict) and not security.get("error"):
        counts = security.get("counts") or {}
        lines.append(
            f"\nSecurity gaps: {security.get('grade', '?')} "
            f"({security.get('score', 0)}/100) — "
            + ", ".join(f"{k}:{v}" for k, v in counts.items() if v)
        )
        for gap in (security.get("gaps") or [])[:5]:
            lines.append(f"- [{gap.get('severity')}] {gap.get('title')}")
    lines.append(f"\n~{view.get('tokens_estimate', 0)} tokens")
    return "\n".join(lines)


def _render_full(result: dict) -> str:
    """Render the full catalog plus the optional security report.

    The full path is deliberately separate from ``_render_compact``: the
    compact renderer expects ``columns``/``rows`` and a dictionary-shaped
    ``text`` projection, while the full engine response has ``elements`` and
    a string ``text``. Asking for ``gaps=true`` without ``compact`` used to
    route to the compact renderer, which either raised on the string or
    dropped the catalog.
    """
    gen = _generation_note(result)
    lines = [f"# {result.get('title', '')} — {result.get('url', '')}{gen}\n"]
    for e in (result.get("elements") or [])[:25]:
        risk = f" ⚠{e['risk']}" if e.get("risk") else ""
        states = e.get("states") or {}
        state_bit = ""
        if isinstance(states, dict) and states:
            parts = [f"{k}={v}" for k, v in list(states.items())[:4]]
            state_bit = " (" + ", ".join(parts) + ")"
        lines.append(
            f"- `{e['ref']}` {e.get('tag')} {e.get('name', '')[:60]}"
            f"{state_bit}{risk}"
        )
    if result.get("count", 0) > 25:
        lines.append(f"… and {result['count'] - 25} more")
    ax = result.get("ax") if isinstance(result.get("ax"), dict) else {}
    ax_text = str(ax.get("text") or result.get("ax_tree") or "")
    if ax_text.strip():
        cap = "\n".join(ax_text.splitlines()[:80])
        if len(cap) > 3000:
            cap = cap[:3000].rsplit("\n", 1)[0] + "\n… [AX truncated]"
        lines.append(
            f"\nComputed accessibility tree ({ax.get('nodes', '?')} nodes, "
            f"{ax.get('interactive', '?')} interactive, "
            f"source={ax.get('source', 'unknown')}):\n{cap}"
        )
    if result.get("text"):
        lines.append(f"\nPage text (scrubbed):\n{result['text'][:600]}")
    security = result.get("security")
    if isinstance(security, dict) and not security.get("error"):
        counts = security.get("counts") or {}
        lines.append(
            f"\nSecurity gaps: {security.get('grade', '?')} "
            f"({security.get('score', 0)}/100) — "
            + ", ".join(f"{k}:{v}" for k, v in counts.items() if v)
        )
        for gap in (security.get("gaps") or [])[:5]:
            lines.append(f"- [{gap.get('severity')}] {gap.get('title')}")
    return "\n".join(lines)


async def browser_session_snapshot(session_id: str, compact: bool = False,
                                   delta: bool = False, query: str = "",
                                   roles: str = "", max_tokens: int = 0,
                                   gaps: bool = False) -> str:
    """
    Perception step: accessibility-style snapshot with a typed element
    catalog (refs @e1…). Act on refs, never on selector guesses.

    Set ``compact`` to get the token-budgeted projection instead of the full
    catalog: ``columns``/``rows`` rather than one dict per element, narrowed by
    ``query`` (matched against an element's name/value/href/role) and
    ``roles`` (comma-separated), and halved until it fits ``max_tokens``.
    Prefer it on large pages — a 200-element catalog is the single largest
    line item in your context. Add ``delta`` to report only what moved since
    the previous snapshot, which is the cheapest way to check whether an act
    changed anything. The reply carries a monotonic ``generation``; pass it to
    ``browser_session_act`` so refs from an older snapshot fail fast as
    ``stale_ref`` instead of resolving against a newer catalog.

    Args:
        session_id: Session from browser_session_open
        compact: Return the token-budgeted projection instead of the full catalog
        delta: Report only what changed since the previous snapshot
        query: Only elements matching these words (compact mode)
        roles: Comma-separated role/tag allowlist, e.g. "button,input" (compact mode)
        max_tokens: Shrink the compact view until it fits this budget
        gaps: Attach the deterministic security-gap report for the current page
    """
    use_compact = compact or delta
    params: dict = {}
    if use_compact:
        params = {"compact": compact, "delta": delta}
        if query:
            params["query"] = query
        if roles:
            params["roles"] = roles
        if max_tokens:
            params["max_tokens"] = max_tokens
    if gaps:
        params["gaps"] = "true"
    result = await _shared.call_engine(
        "GET", f"/browser/sessions/{session_id}/snapshot", json_data=params or None,
        timeout=60.0,
    )
    if "error" in result:
        return _shared.engine_failure("Snapshot failed", result)
    if use_compact:
        return _render_compact(result)
    return _render_full(result)


async def browser_session_act(session_id: str, action: str, ref: str = "",
                              text: str = "", approve: bool = False,
                              files: str = "", dialog: str = "",
                              value: str = "", key: str = "",
                              tab: str = "", url: str = "",
                              approval_token: str = "",
                              generation: int = 0) -> str:
    """
    Deterministic dispatch by catalog ref. Refusals are explicit: blocked
    domains, unknown refs, and actions needing approval (risky elements such
    as delete/pay/send always require approve=true or an operator token).

    Args:
        session_id: Session id
        action: click, type, select, press, check, uncheck, hover or upload
        ref: Element ref from the last snapshot (e.g. @e3)
        text: Text to type (for action="type"), select value fallback, or press key fallback
        approve: Explicit approval for input/risky actions (ignored in signed-approval mode)
        files: Comma-separated local file paths (for action="upload"); must sit inside JAMBU_UPLOAD_ROOTS
        dialog: Answer the dialog this action raises: "accept", "dismiss", or "accept:<text>" for prompt()
        value: Option value for action="select" (falls back to text)
        key: Key for action="press" (falls back to text, default Enter)
        tab: Tab id for action="switch_tab"/"close_tab"
        url: Target URL for action="new_tab"
        approval_token: Signed one-time operator approval token from the
            admin-protected /browser/sessions/{id}/approvals endpoint
        generation: Snapshot generation the ref belongs to (0 omits the check).
            When non-zero and stale the engine refuses with ``stale_ref``
            before approval, mandate budget or dispatch.
    """
    from backend.mcp_mrtr import (
        McpInputRequired,
        approval_from_responses,
        current_input_responses,
        current_state_payload,
        mrtr_enabled,
    )

    if not approve and approval_from_responses(
        current_input_responses(), current_state_payload(),
    ):
        approve = True
    payload: dict = {
        "action": action, "ref": ref or "", "text": text, "approve": approve,
    }
    if approval_token.strip():
        payload["approval_token"] = approval_token.strip()
    if value:
        payload["value"] = value
    if key:
        payload["key"] = key
    if tab:
        payload["tab"] = tab
    if url:
        payload["url"] = url
    if files.strip():
        payload["files"] = [f.strip() for f in files.split(",") if f.strip()]
    if dialog.strip():
        payload["dialog"] = dialog.strip()
    if generation:
        payload["generation"] = int(generation)
    result = await _shared.call_engine(
        "POST", f"/browser/sessions/{session_id}/act", payload, timeout=60.0,
    )
    if "error" in result:
        detail = str(result["error"])
        if "approval_required" in detail and not approve and mrtr_enabled() and (
            "signed operator approval token" not in detail
        ):
            raise McpInputRequired(
                input_requests={
                    "approve_action": {
                        "method": "elicitation/create",
                        "params": {
                            "mode": "form",
                            "message": (
                                "This browser action was blocked by the safety "
                                f"approval gate: {detail[:240]}"
                            ),
                            "requestedSchema": {
                                "type": "object",
                                "properties": {
                                    "approve": {
                                        "type": "boolean",
                                        "title": "Approve action",
                                    },
                                },
                                "required": ["approve"],
                            },
                        },
                    },
                },
                state_data={"tool": "browser_session_act"},
            )
        return _shared.engine_failure("Action refused/failed", result)
    gen = _generation_note(result, prefix=", ")
    if result.get("uploaded"):
        return (f"ok — uploaded {', '.join(result['uploaded'])} "
                f"via {result.get('mode')} (step {result.get('step', {}).get('seq')}{gen})")
    return (f"ok — {result.get('outcome')} at {result.get('url')} "
            f"(step {result.get('step', {}).get('seq')}{gen})")


async def browser_session_act_batch(session_id: str, actions: str,
                                    approve: bool = False,
                                    stop_on_error: bool = True,
                                    generation: int = 0) -> str:
    """
    Run several primitives in ONE call — the cheap way to fill a form or walk a
    wizard. Every act still gets its own receipt and refusal; only the round
    trips (and therefore the tokens) are shared, and no re-snapshot happens
    between acts while refs stay valid.

    Args:
        session_id: Session id
        actions: JSON array of acts, e.g. [{"action":"type","ref":"@e3","text":"a@b.com"},{"action":"check","ref":"@e7"},{"action":"press","ref":"@e9","text":"Enter"},{"action":"assert_visible","target":"Welcome"}]. Any flow step works: click/type/upload/press/select/check/hover/wait/assert_*/dialog/download
        approve: Explicit approval applied to acts that do not set their own
        stop_on_error: Stop at the first refusal (default) or run all acts and report each
        generation: Snapshot generation the refs belong to (0 omits the check);
            stale generations are refused before any act runs
    """
    import json as _json

    try:
        parsed = _json.loads(actions) if isinstance(actions, str) else actions
    except _json.JSONDecodeError as exc:
        return _shared.failure(f"actions is not valid JSON: {exc}", code="invalid_argument")
    if not isinstance(parsed, list) or not parsed:
        return _shared.failure(
            "actions must be a non-empty JSON array of act objects.",
            code="invalid_argument",
        )
    batch_payload: dict = {
        "actions": parsed, "approve": approve,
        "stop_on_error": stop_on_error,
    }
    if generation:
        batch_payload["generation"] = int(generation)
    result = await _shared.call_engine(
        "POST", f"/browser/sessions/{session_id}/act_batch",
        batch_payload,
        timeout=180.0,
    )
    if "error" in result:
        return _shared.engine_failure("Batch refused/failed", result)
    gen = _generation_note(result)
    lines = [f"# Batch — {result.get('passed')}/{result.get('count')} acts ok "
             f"at {result.get('url', '')}{gen}"]
    for entry in (result.get("results") or []):
        mark = "✓" if entry.get("ok") else "✗"
        detail = entry.get("detail") or entry.get("error") or ""
        lines.append(f"- {mark} #{entry['i']} {entry['action']} {str(detail)[:80]}")
    if result.get("stopped_at") is not None:
        lines.append(f"- stopped at act #{result['stopped_at']}")
    if result.get("reobserve"):
        lines.append("- page navigated: call browser_session_snapshot before further acts")
    if result.get("telemetry"):
        lines.append(f"- telemetry: {result['telemetry']}")
    return "\n".join(lines)


async def browser_session_telemetry(session_id: str, drain: bool = False) -> str:
    """
    Ask "did anything break?" without paying for a snapshot: collected console
    errors, failed/4xx-5xx requests and native dialogs since the session opened.

    Args:
        session_id: Session id
        drain: Clear the buffers after reading, so the next call is a fresh delta
    """
    result = await _shared.call_engine(
        "GET", f"/browser/sessions/{session_id}/telemetry?drain={'true' if drain else 'false'}",
        timeout=30.0,
    )
    if "error" in result:
        return _shared.engine_failure("Telemetry failed", result)
    lines = [f"# Telemetry — {result.get('url', '')}"]
    for key in ("console_errors", "console_warnings", "failed_requests",
                "bad_responses", "dialogs"):
        items = result.get(key) or []
        if items:
            lines.append(f"- {key}: {len(items)}")
            for item in items[:5]:
                lines.append(f"    · {str(item)[:120]}")
    if len(lines) == 1:
        lines.append("- clean: no console errors, failed requests or dialogs")
    return "\n".join(lines)


async def browser_token_savings() -> str:
    """
    What the flow/batch verbs saved versus driving the browser one primitive per
    tool call: calls avoided and estimated tokens, counted for this engine.

    (no args)
    """
    result = await _shared.call_engine("GET", "/browser/sessions/savings", timeout=30.0)
    if "error" in result:
        return _shared.engine_failure("Savings lookup failed", result)
    return (
        f"Flows run: {result.get('runs', 0)} ({result.get('steps', 0)} steps)\n"
        f"- as flows:     ~{result.get('flow_tokens', 0)} tokens, "
        f"{result.get('runs', 0)} call(s)\n"
        f"- as primitives: ~{result.get('primitive_tokens', 0)} tokens, "
        f"{(result.get('runs', 0) or 0) + result.get('calls_avoided', 0)} call(s)\n"
        f"- saved: ~{result.get('saved_tokens', 0)} tokens, "
        f"{result.get('calls_avoided', 0)} round trip(s)"
    )


async def browser_session_receipts(session_id: str,
                                   full: bool = False) -> str:
    """
    Hash-chained receipt log for a session (every action, blocked or not),
    with genesis/head, chain verification and the Merkle root that can be
    signed into an evidence bundle.

    Args:
        session_id: Session id
        full: Include every receipt step (the default shows the last 10)
    """
    result = await _shared.call_engine(
        "GET", f"/browser/sessions/{session_id}/receipts", timeout=30.0,
    )
    if "error" in result:
        return _shared.engine_failure("Receipts failed", result)
    valid = result.get("chain_valid")
    lines = [
        f"# Receipts — {result.get('count', 0)} step(s)",
        f"chain: {'VALID' if valid else 'INVALID'} from genesis "
        f"(verified_from_genesis={result.get('verified_from_genesis')})",
        f"genesis: `{result.get('chain_genesis')}`",
        f"chain_head: `{result.get('chain_head')}`",
        f"merkle_root: `{result.get('merkle_root')}`\n",
    ]
    steps = result.get("steps") or []
    shown = steps if full else steps[-10:]
    if not full and len(steps) > 10:
        lines.append(f"(showing last 10 of {len(steps)}; pass full=true for all)\n")
    for s in shown:
        lines.append(
            f"- #{s['seq']} {s['action']} [{s['outcome']}] "
            f"{s.get('ref') or ''} {str(s.get('detail', ''))[:60]}"
        )
    return "\n".join(lines)


async def browser_session_evidence(session_id: str,
                                   include_payload: bool = False,
                                   anchor: bool = False) -> str:
    """
    Sign a session's full append-only receipt chain into an Ed25519 evidence
    bundle and verify it (signature, payload hash, chain from genesis and
    Merkle root). The bundle is saved by the engine; use the standalone
    verifier for an independent check. Set ``anchor=true`` to also anchor the
    payload hash through MeshPay (Solana memo if configured, otherwise an
    explicitly labelled offline mock record).

    Args:
        session_id: Session id
        include_payload: Include the full signed bundle JSON in the reply
        anchor: Also anchor the payload hash after signing
    """
    import json as _json

    result = await _shared.call_engine(
        "POST", f"/browser/sessions/{session_id}/evidence", {},
        timeout=60.0,
    )
    if "error" in result:
        return _shared.engine_failure("Evidence bundle failed", result)
    from backend.decentralized.evidence import verify_bundle

    try:
        verdict = verify_bundle(result)
    except Exception as exc:  # malformed bundle must not crash the renderer
        verdict = {"valid": False, "reason": f"{type(exc).__name__}: {exc}"}
    subject = result.get("subject") if isinstance(result.get("subject"), dict) else {}
    anchor_result = None
    if anchor:
        anchored = await _shared.call_engine(
            "POST", f"/browser/sessions/{session_id}/evidence/anchor", {},
            timeout=120.0,
        )
        if "error" in anchored:
            await_anchor_error = f"Anchor failed: {anchored['error']}"
        else:
            await_anchor_error = ""
            anchor_result = anchored
            if anchored.get("bundle"):
                result = anchored["bundle"]
                try:
                    verdict = verify_bundle(result)
                except Exception as exc:
                    verdict = {
                        "valid": False,
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
    else:
        await_anchor_error = ""
    lines = [
        f"# Browser session evidence — id={result.get('id', '?')}",
        f"kind: {result.get('kind', '?')} · algorithm: {result.get('algorithm', '?')}",
        f"session: {subject.get('session_id', session_id)}",
        f"steps: {subject.get('steps', '?')} · allowlist: {subject.get('allow_domains')}",
        f"chain verified from genesis: {subject.get('verified_from_genesis')}",
        f"genesis: `{subject.get('chain_genesis')}`",
        f"chain_head: `{subject.get('chain_head')}`",
        f"merkle_root: `{subject.get('merkle_root')}`",
        f"payload_hash: `{result.get('payload_hash')}`",
        f"public_key: `{result.get('public_key')}`",
        f"verification: {'VALID' if verdict.get('valid') else 'INVALID'}"
        + (f" ({verdict.get('reason')})" if verdict.get("reason") else ""),
        "independent check: `python scripts/verify_evidence_bundle.py bundle.json`",
    ]
    if anchor_result:
        lines.extend([
            f"anchor: transport={anchor_result.get('transport')} "
            f"cluster={anchor_result.get('cluster')} "
            f"bundle={anchor_result.get('bundle_id')}",
            f"anchor signature: `{anchor_result.get('signature')}`",
            f"payload_hash: `{anchor_result.get('payload_hash')}`",
        ])
        if anchor_result.get("explorer_url"):
            lines.append(f"explorer: {anchor_result['explorer_url']}")
        elif anchor_result.get("transport") == "mock":
            lines.append(
                "note: offline mock anchor (no external chain transaction); "
                "configure JAMBU_MESHPAY_CLUSTER/RPC/keypair for Solana"
            )
    elif await_anchor_error:
        lines.append(await_anchor_error)
    if include_payload:
        lines.append("\n```json\n" + _json.dumps(result, indent=1) + "\n```")
    else:
        lines.append("(pass include_payload=true to receive the full signed bundle)")
    return "\n".join(lines)


async def browser_session_tabs(session_id: str) -> str:
    """
    List the open tabs/popups in a browser session (id, active/popup flags,
    URL, title). Use switch_tab/close_tab via browser_session_act to change
    the active tab; snapshots always report the tab list too.

    Args:
        session_id: Session id
    """
    result = await _shared.call_engine(
        "GET", f"/browser/sessions/{session_id}/tabs", timeout=30.0,
    )
    if "error" in result:
        return _shared.engine_failure("Tabs failed", result)
    tabs = result.get("tabs") or []
    if not tabs:
        return "No open tabs."
    lines = [f"# Tabs — {len(tabs)} open (active: {result.get('active') or '?'})"]
    for t in tabs:
        flags = []
        if t.get("active"):
            flags.append("active")
        if t.get("popup"):
            flags.append("popup")
        flag = f" [{', '.join(flags)}]" if flags else ""
        lines.append(
            f"- {t.get('id')}{flag} {str(t.get('title') or '')[:50]} — {t.get('url') or ''}"
        )
    return "\n".join(lines)


async def browser_session_profile(session_id: str, action: str,
                                  name: str = "", storage_state: str = "") -> str:
    """
    Storage-state and named encrypted-profile operations for a live session.

    Actions:
      export — return the session's allowlisted storage_state JSON (sensitive)
      import — apply a storage_state JSON to the live context (allowlist-filtered)
      save   — encrypt the current allowlisted storage_state as profile ``name``
      load   — decrypt profile ``name`` and apply it to the live context

    Args:
        session_id: Session id
        action: export | import | save | load
        name: Profile name for save/load (strict slug: letters, digits, . _ -)
        storage_state: storage_state JSON string for action=import
    """
    act = (action or "").strip().lower()
    if act == "export":
        result = await _shared.call_engine(
            "GET", f"/browser/sessions/{session_id}/storage_state", timeout=30.0,
        )
        if "error" in result:
            return _shared.engine_failure("Storage state export failed", result)
        state = result.get("storage_state") or {}
        summary = result.get("summary") or {}
        return (
            f"Storage state (sensitive): {summary.get('cookies', 0)} cookie(s), "
            f"{summary.get('origins', 0)} origin(s), "
            f"{summary.get('local_storage_items', 0)} localStorage item(s)\n"
            + json.dumps(state, separators=(",", ":"))
        )
    if act == "import":
        if not (storage_state or "").strip():
            return _shared.failure(
                "storage_state JSON is required for action=import.",
                code="invalid_argument",
            )
        try:
            state = json.loads(storage_state)
        except json.JSONDecodeError as exc:
            return _shared.failure(
                f"storage_state is not valid JSON: {exc}", code="invalid_argument",
            )
        result = await _shared.call_engine(
            "POST", f"/browser/sessions/{session_id}/storage_state",
            {"storage_state": state}, timeout=30.0,
        )
        if "error" in result:
            return _shared.engine_failure("Storage state import failed", result)
        return (
            f"Imported {result.get('cookies', 0)} cookie(s) and "
            f"{result.get('origins', 0)} origin(s); dropped {result.get('dropped', 0)} "
            "outside the allowlist."
        )
    if act in ("save", "load"):
        if not (name or "").strip():
            return _shared.failure(
                f"name is required for action={act}.", code="invalid_argument",
            )
        result = await _shared.call_engine(
            "POST", f"/browser/sessions/{session_id}/profile/{act}",
            {"name": name.strip()}, timeout=30.0,
        )
        if "error" in result:
            return _shared.engine_failure(f"Profile {act} failed", result)
        if act == "save":
            return (
                f"Saved encrypted profile {result.get('name')} "
                f"({result.get('cookies', 0)} cookie(s), {result.get('origins', 0)} origin(s))."
            )
        return (
            f"Loaded profile {result.get('name')} "
            f"({result.get('cookies', 0)} cookie(s), {result.get('origins', 0)} origin(s))."
        )
    return _shared.failure(
        "action must be one of: export, import, save, load.",
        code="invalid_argument",
    )


async def browser_session_fallback(session_id: str, key: str,
                                   vision: bool = False, prompt: str = "",
                                   include_image: bool = False,
                                   native_image: bool = False) -> str:
    """
    Capture a canvas/PDF fallback screenshot (and optionally run the configured
    vision model). ``key`` is a canvas ref (e.g. @e4) or ``"pdf"`` from a
    snapshot's ``fallbacks`` list. Closed-shadow nodes are already actionable
    via @c refs and do not need this.

    Args:
        session_id: Session id
        key: Fallback key/ref from the snapshot's ``fallbacks`` list
        vision: Run the configured vision model on the captured screenshot
        prompt: Optional vision prompt
        include_image: Include the base64 PNG data URL in the text response
        native_image: Return an MCP image content block (plus text caption)
            instead of only inline base64; useful for multimodal agent clients
            and avoids spending text tokens on base64.
    """
    if not (key or "").strip():
        return _shared.failure(
            "key is required (a fallback ref or 'pdf').", code="invalid_argument",
        )
    result = await _shared.call_engine(
        "POST", f"/browser/sessions/{session_id}/fallback",
        {"key": key.strip(), "vision": bool(vision), "prompt": prompt or ""},
        timeout=120.0,
    )
    if "error" in result:
        return _shared.engine_failure("Fallback capture failed", result)
    lines = [f"# Fallback capture — {result.get('kind', '?')} ({key.strip()})"]
    if result.get("note"):
        lines.append(str(result["note"]))
    if result.get("text"):
        lines.append("\nExtracted fallback text:\n" + str(result["text"])[:4000])
    png_b64 = str(result.get("png_base64") or "")
    if png_b64:
        lines.append(f"\nscreenshot: PNG base64 ({len(png_b64)} chars)")
        if include_image and not native_image:
            lines.append("data:image/png;base64," + png_b64)
        if native_image:
            lines.append("screenshot: attached as native image content (image/png)")
    if result.get("capture_error"):
        lines.append(f"capture error: {result['capture_error']}")
    vis = result.get("vision")
    if isinstance(vis, dict):
        lines.append("\nVision analysis:\n" + str(vis.get("analysis") or vis)[:3000])
        if vis.get("elements"):
            lines.append(f"grounded elements: {len(vis.get('elements') or [])}")
    elif result.get("vision_error"):
        lines.append(f"\nvision error: {result['vision_error']}")
    text = "\n".join(lines)
    if native_image and png_b64:
        import base64 as _base64

        from mcp.server.fastmcp.utilities.types import Image
        from mcp.types import TextContent

        try:
            png_bytes = _base64.b64decode(png_b64, validate=True)
        except Exception:
            png_bytes = None
        if png_bytes:
            return [
                TextContent(type="text", text=text),
                Image(data=png_bytes, format="PNG"),
            ]
    return text


async def browser_session_webmcp(session_id: str, action: str = "list",
                                 name: str = "", arguments: str = "{}",
                                 approve: bool = False,
                                 approval_token: str = "") -> str:
    """
    Optional fast path for pages that register WebMCP tools
    (``document.modelContext.registerTool``). Page tools are untrusted:
    descriptions/schemas are bounded and PII-scrubbed, results are marked
    untrusted, and the session approval gate applies (consequential tools
    require approve=true or a signed approval_token in signed mode). Pages
    without WebMCP return supported=false; use snapshot/act DOM automation as
    the fallback.

    Args:
        session_id: Open browser session id
        action: "list" to discover page tools or "call" to execute one
        name: Exact WebMCP tool name (action="call")
        arguments: JSON object string of tool arguments (action="call")
        approve: Explicit approval required by the session gate / for
            consequential-annotated tools
        approval_token: Signed one-time operator approval token (kind=webmcp)
    """
    import json as _json

    act = (action or "list").strip().lower()
    if act == "list":
        result = await _shared.call_engine(
            "GET", f"/browser/sessions/{session_id}/webmcp", timeout=30.0,
        )
        if "error" in result:
            return _shared.engine_failure("WebMCP list failed", result)
        tools = result.get("tools") or []
        if not result.get("supported"):
            return (
                "# WebMCP — not supported by this browser/page "
                "(use snapshot/act DOM automation)"
            )
        if not tools:
            return "# WebMCP — 0 page tools registered"
        lines = [f"# WebMCP — {len(tools)} page tool(s) (untrusted page-provided)"]
        for tool in tools[:25]:
            ann = tool.get("annotations") or {}
            flags = [k for k, v in ann.items() if v]
            flag = f" [{', '.join(flags)}]" if flags else ""
            desc = str(tool.get("description") or "").strip()
            lines.append(f"- `{tool.get('name')}`{flag} — {desc[:220]}")
            schema = tool.get("inputSchema")
            if schema:
                lines.append(
                    "  schema: "
                    + _json.dumps(schema, separators=(",", ":"))[:300]
                )
        if result.get("errors"):
            lines.append(f"- frame errors: {len(result['errors'])}")
        return "\n".join(lines)
    if act == "call":
        if not (name or "").strip():
            return _shared.failure(
                "name is required for action=call.", code="invalid_argument",
            )
        try:
            parsed = _json.loads(arguments) if isinstance(arguments, str) else arguments
        except _json.JSONDecodeError as exc:
            return _shared.failure(
                f"arguments is not valid JSON: {exc}", code="invalid_argument",
            )
        if not isinstance(parsed, dict):
            return _shared.failure(
                "arguments must be a JSON object.", code="invalid_argument",
            )
        payload = {"name": name.strip(), "arguments": parsed,
                   "approve": bool(approve)}
        if (approval_token or "").strip():
            payload["approval_token"] = approval_token.strip()
        result = await _shared.call_engine(
            "POST", f"/browser/sessions/{session_id}/webmcp/call",
            payload, timeout=60.0,
        )
        if "error" in result:
            return _shared.engine_failure("WebMCP call refused/failed", result)
        outcome = str(result.get("outcome") or "ok")
        body = result.get("result") or {}
        lines = [
            f"# WebMCP `{result.get('name', name)}` — {outcome} "
            "(untrusted page tool)",
        ]
        if result.get("frame_url"):
            lines.append(f"frame: {result['frame_url']}")
        content = body.get("content") if isinstance(body, dict) else None
        texts = [
            str(block.get("text") or "")
            for block in (content or [])
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        if texts:
            lines.append("\n".join(texts)[:4000])
        elif isinstance(body, dict) and "value" in body:
            lines.append(
                _json.dumps(body["value"], ensure_ascii=False,
                            separators=(",", ":"))[:4000]
            )
        else:
            lines.append(
                _json.dumps(body, ensure_ascii=False,
                            separators=(",", ":"))[:4000]
            )
        return "\n".join(lines)
    return 'action must be "list" or "call".'


async def browser_session_navigate(session_id: str, url: str) -> str:
    """
    Navigate an open hardened browser session to a URL. The allowlist and
    egress policy are enforced before the request; redirects landing outside
    the allowlist are reverted. A blocked navigation returns the refusal.

    Args:
        session_id: Session id
        url: Target URL (must be inside the session's allowlist)
    """
    if not (url or "").strip():
        return _shared.failure("url is required.", code="invalid_argument")
    result = await _shared.call_engine(
        "POST", f"/browser/sessions/{session_id}/navigate",
        {"url": url.strip()}, timeout=60.0,
    )
    if "error" in result:
        return _shared.engine_failure("Navigate refused/failed", result)
    step = result.get("step") or {}
    gen = _generation_note(result, prefix=", ")
    return (f"Navigated to {result.get('url')} "
            f"(step {step.get('seq', '?')}{gen}).")


async def browser_session_close(session_id: str) -> str:
    """
    Close a browser session (ephemeral context is torn down).

    Args:
        session_id: Session id
    """
    result = await _shared.call_engine(
        "DELETE", f"/browser/sessions/{session_id}", timeout=30.0,
    )
    if "error" in result:
        return _shared.engine_failure("Close failed", result)
    return f"Session {session_id} closed ({result.get('steps', 0)} steps recorded)."



def register(mcp) -> None:
    """Register all 13 browser_sessions tools with the server."""
    mcp.tool()(browser_session_open)
    mcp.tool()(browser_session_snapshot)
    mcp.tool()(browser_session_act)
    mcp.tool()(browser_session_act_batch)
    mcp.tool()(browser_session_tabs)
    mcp.tool()(browser_session_profile)
    mcp.tool(structured_output=False)(browser_session_fallback)
    mcp.tool()(browser_session_webmcp)
    mcp.tool()(browser_session_navigate)
    mcp.tool()(browser_session_telemetry)
    mcp.tool()(browser_token_savings)
    mcp.tool()(browser_session_receipts)
    mcp.tool()(browser_session_evidence)
    mcp.tool()(browser_session_close)

    # Helpers in this module are not tools: they render engine
    # output for a tool body and must stay undecorated.
