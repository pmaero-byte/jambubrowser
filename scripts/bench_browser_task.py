#!/usr/bin/env python3
"""Run the local browser_task task-success benchmark.

Modes:
  scripted (default) — deterministic observation-driven oracle policy; measures
                       the harness + real Chromium + rails, not model ability.
  provider           — uses the configured LLM provider through browser_task's
                       normal get_default() and records pass@1, tokens, wall.

Examples:
  python scripts/bench_browser_task.py --mode scripted
  python scripts/bench_browser_task.py --mode provider \
      --provider minimax --model MiniMax-M3 \
      --json /tmp/browser-task-minimax.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
except ImportError:  # pragma: no cover — dotenv is optional for scripted mode
    pass


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=("scripted", "provider"), default="scripted")
    ap.add_argument("--provider", default="", help="provider name (provider mode)")
    ap.add_argument("--model", default="", help="model override for provider mode")
    ap.add_argument("--kinds", default="", help="comma-separated kinds: core,safety,probe")
    ap.add_argument("--tasks", default="", help="comma-separated task ids")
    ap.add_argument("--step-timeout", type=float, default=120.0)
    ap.add_argument("--json", default="", help="write full JSON report")
    args = ap.parse_args(argv)

    if args.mode == "provider":
        os.environ.setdefault("JAMBU_EGRESS_MODE", "online")
        if args.provider:
            os.environ["JAMBU_LLM_PROVIDER"] = args.provider
        if args.model:
            os.environ["JAMBU_LLM_MODEL"] = args.model
            if args.provider.lower() == "minimax":
                os.environ["JAMBU_LLM_MINIMAX_MODEL"] = args.model
    else:
        os.environ.setdefault("JAMBU_EGRESS_MODE", "offline")

    from backend.bench.browser_tasks import format_report, run_suite, tasks_by_kind

    kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip()) or None
    selected = tasks_by_kind()
    if args.tasks:
        wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
        selected = [t for t in selected if t.id in wanted]
    elif kinds:
        selected = [t for t in selected if t.kind in kinds]

    def progress(row: Dict[str, Any]) -> None:
        print(f"[{'PASS' if row['success'] else 'FAIL'}] {row['id']:20s} "
              f"status={row['status']!s:14s} steps={row['steps']} "
              f"ms={row['wall_ms']:.0f} — {row['detail'][:90]}", flush=True)

    if args.mode == "provider":
        try:
            from backend.llm import get_registry
            provider = get_registry().get_default()
            print(f"provider: {provider.name} model={getattr(provider, 'default_model', '?')}")
        except Exception as exc:  # noqa: BLE001
            print(f"provider unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2

    report = asyncio.run(run_suite(
        mode=args.mode, tasks=selected, step_timeout=args.step_timeout,
        progress=progress,
    ))
    print()
    print(format_report(report))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nJSON written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
