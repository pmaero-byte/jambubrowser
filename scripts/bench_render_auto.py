#!/usr/bin/env python3
"""Run the hermetic local render=auto SPA benchmark.

Serves a static article and a JavaScript-only SPA shell on loopback and
compares render=never|auto|always through the real fetcher (Playwright
fallback) and deterministic extractor.

Examples:
  python scripts/bench_render_auto.py
  python scripts/bench_render_auto.py --iterations 5 --json /tmp/render-auto.json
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
except ImportError:  # pragma: no cover — optional convenience
    pass


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--iterations", type=int, default=3)
    ap.add_argument("--modes", default="never,auto,always")
    ap.add_argument("--cases", default="static_article,spa_shell")
    ap.add_argument("--json", default="")
    args = ap.parse_args(argv)

    os.environ.setdefault("JAMBU_EGRESS_MODE", "online")
    from backend.bench.render_auto import format_report, run_render_benchmark

    modes = tuple(m.strip() for m in args.modes.split(",") if m.strip())
    cases = tuple(c.strip() for c in args.cases.split(",") if c.strip())

    def progress(row: Dict[str, Any]) -> None:
        print(
            f"[{row['case']:16s}] {row['mode']:6s} transport={row['transport']:7s} "
            f"rendered={str(row['rendered']):5s} marker={row['marker_found']} "
            f"p50={row['latency_ms_p50']}ms p95={row['latency_ms_p95']}ms",
            flush=True,
        )

    report = asyncio.run(run_render_benchmark(
        iterations=args.iterations, modes=modes, cases=cases,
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
