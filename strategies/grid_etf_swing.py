"""参数网格 + 样本内外切分：验证 4%止损/8%止盈/2%风险 这组参数到底是稳的还是撞运气。

用法：cd ~/quant-projects/quant-framework && uv run python ~/quant-projects/strategies/grid_etf_swing.py
"""

from __future__ import annotations

import sys
from itertools import product
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path.home() / "quant-projects" / "strategies"))
sys.path.insert(0, str(Path.home() / "quant-projects" / "quant-framework" / "src"))

from etf_swing import RiskRules, run_backtest, UNIVERSE  # noqa: E402
from qframe.data.market_cache import ensure_frame  # noqa: E402

IS = ("2013-01-01", "2020-12-31")
OOS = ("2021-01-01", "2026-12-31")

ENTRIES = {
    "E1_f5_m20_t60": dict(fast=5, mid=20, trend=60, require_above_mid=True),
    "E2_f10_m60_t120": dict(fast=10, mid=60, trend=120, require_above_mid=True),
}


def _window(df: pd.DataFrame, span: tuple[str, str]) -> pd.DataFrame:
    return df.loc[span[0]:span[1]]


def evaluate(frames: dict[str, pd.DataFrame], rules: RiskRules, entry_kwargs: dict) -> dict:
    trades, anns, dds = [], [], []
    for sym, df in frames.items():
        try:
            res = run_backtest(df, rules, entry_kwargs=entry_kwargs)
        except Exception:  # noqa: BLE001
            continue
        m = res["metrics"]
        anns.append(m["annual_return"])
        dds.append(m["max_drawdown"])
        t = res["trades"]
        if len(t):
            trades.append(t)
    if not trades:
        return {"n": 0, "win_rate": 0, "expectancy": 0, "pf": 0,
                "avg_ann": 0, "avg_dd": 0, "worst_dd": 0}
    all_t = pd.concat(trades)
    wins, losses = all_t[all_t.ret > 0], all_t[all_t.ret <= 0]
    gross_loss = -losses.pnl.sum()
    return {
        "n": int(len(all_t)),
        "win_rate": round(float(len(wins) / len(all_t)), 3),
        "expectancy": round(float(all_t.ret.mean()), 4),
        "pf": round(float(wins.pnl.sum() / gross_loss), 3) if gross_loss > 0 else float("inf"),
        "avg_ann": round(float(sum(anns) / len(anns)), 4),
        "avg_dd": round(float(sum(dds) / len(dds)), 3),
        "worst_dd": round(float(min(dds)), 3),
    }


def main() -> None:
    frames = {}
    for sym in UNIVERSE:
        try:
            frames[sym] = ensure_frame(sym)
        except Exception as exc:  # noqa: BLE001
            print(f"{sym} 取数失败: {exc}")

    rows = []
    for (name, ek), stop, target, hold in product(
        ENTRIES.items(), (0.03, 0.04, 0.05), (0.06, 0.08, 0.12), (10, 20, 40)
    ):
        rules = RiskRules(stop_loss=stop, take_profit=target, max_hold_days=hold)
        is_frames = {s: _window(d, IS) for s, d in frames.items()}
        oos_frames = {s: _window(d, OOS) for s, d in frames.items()}
        r_is = evaluate(is_frames, rules, ek)
        r_oos = evaluate(oos_frames, rules, ek)
        rows.append({
            "entry": name, "stop": stop, "target": target, "hold": hold,
            **{f"is_{k}": v for k, v in r_is.items()},
            **{f"oos_{k}": v for k, v in r_oos.items()},
        })

    tbl = pd.DataFrame(rows)
    out = Path.home() / "quant-projects" / "reports" / "etf_swing_grid.csv"
    tbl.to_csv(out, index=False, encoding="utf-8-sig")

    pd.set_option("display.width", 240, "display.max_columns", 60)
    print("=== 全网格按样本外期望收益排序（前 12）===")
    print(tbl.sort_values("oos_expectancy", ascending=False)
          .head(12)[["entry", "stop", "target", "hold", "is_n", "is_win_rate",
                     "is_expectancy", "is_pf", "oos_n", "oos_win_rate",
                     "oos_expectancy", "oos_pf", "oos_avg_ann", "oos_avg_dd"]]
          .to_string(index=False))

    print("\n=== 用户参数组合（4%/8%/2%）在两种入场下的表现 ===")
    col = ["entry", "stop", "target", "hold", "is_expectancy", "is_pf",
           "oos_expectancy", "oos_pf", "oos_avg_ann", "oos_worst_dd"]
    print(tbl[(tbl.stop == 0.04) & (tbl.target == 0.08)].to_string(index=False, columns=col))

    print(f"\n网格结果：{out}")


if __name__ == "__main__":
    main()
