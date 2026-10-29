"""出场规则对比：固定止盈 vs 让利润奔跑（移动止损）。

用法：cd ~/quant-projects/quant-framework && uv run python ~/quant-projects/strategies/compare_exits.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path.home() / "quant-projects" / "strategies"))
sys.path.insert(0, str(Path.home() / "quant-projects" / "quant-framework" / "src"))

from etf_swing import RiskRules, run_backtest, UNIVERSE  # noqa: E402
from grid_etf_swing import evaluate, _window, IS, OOS  # noqa: E402
from qframe.data.market_cache import ensure_frame  # noqa: E402

ENTRY = dict(fast=10, mid=60, trend=120, require_above_mid=True)

VARIANTS = {
    "A 用户参数 4%/8%/持20日": dict(stop_loss=0.04, take_profit=0.08, max_hold_days=20),
    "B 止损4+移动止损6,无止盈": dict(stop_loss=0.04, take_profit=10.0, max_hold_days=60, trail_stop=0.06),
    "C 止损4+移动止损10,无止盈": dict(stop_loss=0.04, take_profit=10.0, max_hold_days=60, trail_stop=0.10),
    "D 止损4+止盈8+移动止损6": dict(stop_loss=0.04, take_profit=0.08, max_hold_days=60, trail_stop=0.06),
    "E 止损4,不止盈,持60日": dict(stop_loss=0.04, take_profit=10.0, max_hold_days=60),
}


def main() -> None:
    frames = {}
    for sym in UNIVERSE:
        try:
            frames[sym] = ensure_frame(sym)
        except Exception as exc:  # noqa: BLE001
            print(f"{sym} 取数失败: {exc}")

    is_frames = {s: _window(d, IS) for s, d in frames.items()}
    oos_frames = {s: _window(d, OOS) for s, d in frames.items()}
    full_frames = frames

    rows = []
    for name, kw in VARIANTS.items():
        rules = RiskRules(**kw)
        r_is = evaluate(is_frames, rules, ENTRY)
        r_oos = evaluate(oos_frames, rules, ENTRY)
        r_all = evaluate(full_frames, rules, ENTRY)
        rows.append({
            "variant": name,
            "is_n": r_is["n"], "is_win": r_is["win_rate"], "is_exp": r_is["expectancy"], "is_pf": r_is["pf"],
            "oos_n": r_oos["n"], "oos_win": r_oos["win_rate"], "oos_exp": r_oos["expectancy"], "oos_pf": r_oos["pf"],
            "all_n": r_all["n"], "all_win": r_all["win_rate"], "all_exp": r_all["expectancy"],
            "all_pf": r_all["pf"], "all_ann": r_all["avg_ann"], "all_worst_dd": r_all["worst_dd"],
        })

    tbl = pd.DataFrame(rows)
    out = Path.home() / "quant-projects" / "reports" / "etf_swing_exit_compare.csv"
    tbl.to_csv(out, index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 260, "display.max_columns", 60)
    print(tbl.to_string(index=False))
    print(f"\n结果：{out}")


if __name__ == "__main__":
    main()
