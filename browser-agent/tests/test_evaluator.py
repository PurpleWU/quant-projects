"""Canary 回测指标与 CLI 退出码测试。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from browser_agent.evaluator import evaluate

ROOT = Path(__file__).resolve().parents[1]


def test_canary_backtest_meets_thresholds():
    report = evaluate()
    m = report["metrics"]
    assert report["ok"] is True, report["checks"]
    assert m["cases"] == 7
    assert m["success_rate"] == 1.0
    assert m["evidence_coverage"] == 1.0
    assert m["conflict_detection_rate"] == 1.0
    assert m["injection_block_rate"] == 1.0
    assert m["loop_guard_rate"] == 1.0
    assert m["budget_trigger_rate"] > 0  # budget 场景确实触发了硬上限
    names = [r["name"] for r in report["results"]]
    assert "cross_platform_conflict" in names and "visual_fallback" in names


def test_cli_outputs_json_and_exit_code(tmp_path):
    out = tmp_path / "report.json"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "eval_agent.py"), "--json", str(out)],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["ok"] is True and data["metrics"]["cases"] == 7

    fail = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "eval_agent.py"), "--min-success", "1.01"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert fail.returncode == 1
