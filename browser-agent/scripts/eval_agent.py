#!/usr/bin/env python3
"""浏览器智能体 canary 回测入口：输出指标 JSON，未达阈值退出码 1。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from browser_agent.evaluator import DEFAULT_THRESHOLDS, evaluate  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="browser-agent canary 回测")
    ap.add_argument("--min-success", type=float, default=DEFAULT_THRESHOLDS["success_rate"])
    ap.add_argument("--min-coverage", type=float, default=DEFAULT_THRESHOLDS["evidence_coverage"])
    ap.add_argument("--json", default="", help="把详细结果写入 JSON 文件")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    report = evaluate({
        "success_rate": args.min_success,
        "evidence_coverage": args.min_coverage,
    })
    print("指标：" + "  ".join(f"{k}={v}" for k, v in report["metrics"].items()))
    print("阈值检查：" + "  ".join(f"{k}={'OK' if v else 'FAIL'}" for k, v in report["checks"].items()))
    if args.verbose:
        for r in report["results"]:
            print(f"  [{'PASS' if r['ok'] else 'FAIL'}] {r['name']} "
                  f"coverage={r['coverage']} steps={r['steps']} conflicts={r['conflicts']} "
                  f"blocked={r['blocked']} errors={r['errors']} stop={r['stopped_reason']}")
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"详细结果 → {out}")
    print("回测通过" if report["ok"] else "回测未通过")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
