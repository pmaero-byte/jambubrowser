#!/usr/bin/env python3
"""Run the local Playwright-MCP vs Jambubrowser MCP benchmark.

Examples:
  python scripts/bench_playwright_mcp.py
  python scripts/bench_playwright_mcp.py --json /tmp/pw-mcp.json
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
except ImportError:  # pragma: no cover - optional convenience
    pass


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", default="")
    args = ap.parse_args(argv)
    os.environ.setdefault("JAMBU_EGRESS_MODE", "offline")
    from backend.bench.playwright_mcp import format_report, run_comparison

    def progress(row: Dict[str, Any]) -> None:
        print(
            f"[{'PASS' if row['success'] else 'FAIL'}] {row['task']:14s} "
            f"{row['system']:16s} calls={row['calls']} tokens={row['tokens']} "
            f"snap={row['snapshot_tokens']} wall={row['wall_ms']}ms",
            flush=True,
        )

    report = asyncio.run(run_comparison(progress=progress))
    print()
    print(format_report(report))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nJSON written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
