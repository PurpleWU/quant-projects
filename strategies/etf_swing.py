"""ETF 短线策略：风控参数驱动的逐笔回测（止损4% / 止盈8% / 单笔风险2% / 月亏5%停手）。

和 qframe 的向量化引擎不同，这里必须逐笔模拟：止损止盈是**事件级**规则，
不是仓位比例信号，向量化引擎表达不了。两条回测的口径差异写在 README 里。

规则：
  1. 入场：日线趋势向上（close > MA60 且 MA20 > MA60）+ 回踩后重新站上 MA5
     → 次日开盘买入。
  2. 仓位：f = 单笔风险 / 止损幅度 = 2% / 4% = 50% 权益；4% 止损触发时亏约 2%。
  3. 出场（按优先级）：
     a. 盘中最低价触及 入场价×(1-4%) → 止损单成交在该价（含滑点）
     b. 盘中最高价触及 入场价×(1+8%) → 止盈单成交在该价（含滑点）
     c. 收盘跌破 MA20 → 次日开盘离场
     d. 持仓超过 N 日（默认 15）→ 次日开盘离场
  4. 月度熔断：当月权益回撤 ≥5% → 当月不再开新仓，已有持仓照常管理。

费用：ETF 佣金 0.02%（单边）+ 滑点 0.05%（单边）。

用法：
    uv run python ~/quant-projects/strategies/etf_swing.py
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import pandas as pd

FRAMEWORK = Path.home() / "quant-projects" / "quant-framework"
sys.path.insert(0, str(FRAMEWORK / "src"))

from qframe.data.market_cache import ensure_frame  # noqa: E402
from qframe.backtest.metrics import compute_metrics  # noqa: E402


@dataclass
class RiskRules:
    risk_per_trade: float = 0.02   # 单笔风险（占总权益）
    stop_loss: float = 0.04        # 止损幅度
    take_profit: float = 0.08      # 止盈幅度
    monthly_stop: float = 0.05     # 月亏熔断
    max_hold_days: int = 20        # 时间止损
    exit_ma_window: int | None = None  # 跌破该均线离场；None = 只用止损/止盈/时间
    trail_stop: float | None = None    # 移动止损：从持仓最高价回撤该比例离场
    fee_rate: float = 0.0002       # ETF 佣金（单边）
    slippage: float = 0.0005       # 滑点（单边）

    @property
    def position_fraction(self) -> float:
        """止损打满时亏掉单笔风险所对应的仓位比例。"""
        return min(self.risk_per_trade / self.stop_loss, 1.0)


def _sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def entry_signal(
    df: pd.DataFrame,
    fast: int = 5,
    mid: int = 20,
    trend: int = 60,
    require_above_mid: bool = True,
) -> pd.Series:
    """趋势向上 + 回踩后重新站上短均线（收盘确认，次日开盘执行）。"""
    close = df["close"]
    ma_f, ma_m, ma_t = _sma(close, fast), _sma(close, mid), _sma(close, trend)
    cond = (close > ma_t) & (ma_m > ma_t)
    if require_above_mid:
        cond &= close > ma_m
    reclaim = (close > ma_f) & (close.shift(1) <= ma_f.shift(1))
    sig = (cond & reclaim).fillna(False)
    sig.iloc[: max(trend, mid, fast)] = False  # 预热期不出信号
    return sig


def run_backtest(
    df: pd.DataFrame,
    rules: RiskRules,
    capital: float = 10_000.0,
    entry_kwargs: dict | None = None,
) -> dict:
    """逐笔回测，返回权益曲线、成交明细与指标。"""
    df = df.copy()
    close = df["close"]
    exit_ma = _sma(close, rules.exit_ma_window) if rules.exit_ma_window else None
    sig = entry_signal(df, **(entry_kwargs or {}))

    dates = df.index
    equity = np.full(len(df), capital, dtype=float)
    cash = capital
    pos = 0.0          # 持有份额
    entry_price = entry_date = None
    entry_idx = -1
    peak = 0.0
    trades: list[dict] = []
    pending_entry = pending_exit = False
    month_start_equity = capital
    halted_month = None
    cooldown = 0        # 离场后至少隔 1 天再入场

    for i in range(len(df)):
        d = dates[i]
        o, h, l, c = df["open"].iat[i], df["high"].iat[i], df["low"].iat[i], close.iat[i]
        d_month = (d.year, d.month)

        # 新月：重置熔断与月基准
        if halted_month is not None and d_month != halted_month:
            halted_month = None
        if i == 0 or d_month != (dates[i - 1].year, dates[i - 1].month):
            month_start_equity = equity[i - 1] if i > 0 else capital

        # 1) 执行挂起的出场（次日开盘）
        if pos > 0 and pending_exit:
            fill = o * (1 - rules.slippage) * (1 - rules.fee_rate)
            cash += pos * fill
            trades.append(_close_trade(trades, entry_price, fill, entry_date, d, pos, "signal"))
            pos, entry_price, entry_date, entry_idx = 0.0, None, None, -1
            pending_exit = False
            cooldown = 1

        # 2) 盘中止损 / 止盈（同日双触按止损优先，保守口径）
        if pos > 0:
            peak = max(peak, h)
            stop_px = entry_price * (1 - rules.stop_loss)
            take_px = entry_price * (1 + rules.take_profit)
            if rules.trail_stop is not None:
                # 移动止损触发价：最高价回撤 trail_stop，但不低于初始止损
                stop_px = max(stop_px, peak * (1 - rules.trail_stop))
            if l <= stop_px:
                fill = stop_px * (1 - rules.slippage) * (1 - rules.fee_rate)
                cash += pos * fill
                trades.append(_close_trade(trades, entry_price, fill, entry_date, d, pos, "stop"))
                pos, entry_price, entry_date, entry_idx = 0.0, None, None, -1
                cooldown = 1
            elif h >= take_px:
                fill = take_px * (1 - rules.slippage) * (1 - rules.fee_rate)
                cash += pos * fill
                trades.append(_close_trade(trades, entry_price, fill, entry_date, d, pos, "target"))
                pos, entry_price, entry_date, entry_idx = 0.0, None, None, -1
                cooldown = 1

        # 3) 执行挂起的入场（次日开盘）
        if pos == 0 and pending_entry and halted_month is None:
            frac = rules.position_fraction
            budget = min(equity[i - 1] * frac, cash)
            if budget > 0:
                fill = o * (1 + rules.slippage) * (1 + rules.fee_rate)
                pos = budget / fill
                cash -= budget
                entry_price, entry_date, entry_idx = fill, d, i
                peak = h
            pending_entry = False
        pending_entry = False

        # 4) 收盘后：产生入场信号 / 判断离场条件
        if pos == 0:
            if cooldown > 0:
                cooldown -= 1
            elif sig.iat[i] and halted_month is None:
                pending_entry = True
        else:
            held = i - entry_idx
            broke_ma = exit_ma is not None and not np.isnan(exit_ma.iat[i]) and c < exit_ma.iat[i]
            if broke_ma or held >= rules.max_hold_days:
                pending_exit = True

        # 5) 逐日盯市
        equity[i] = cash + pos * c
        month_ret = equity[i] / month_start_equity - 1.0
        if month_ret <= -rules.monthly_stop and halted_month is None:
            halted_month = d_month

    # 期末强制平仓（按最后收盘）
    if pos > 0:
        fill = close.iat[-1] * (1 - rules.slippage) * (1 - rules.fee_rate)
        trades.append(_close_trade(trades, entry_price, fill, entry_date, dates[-1], pos, "eod"))
        equity[-1] = cash + pos * fill

    eq = pd.Series(equity, index=dates)
    rets = eq.pct_change().fillna(0.0)
    metrics = compute_metrics(eq, rets, n_trades=len(trades))
    metrics.update(_trade_stats(trades))
    metrics["buy_hold"] = float(close.iat[-1] / close.iat[0] - 1.0)
    return {"equity": eq, "trades": pd.DataFrame(trades), "metrics": metrics}


def _close_trade(trades, entry_price, exit_price, entry_date, exit_date, shares, reason) -> dict:
    pnl = (exit_price - entry_price) * shares
    cost_basis = entry_price * shares
    return {
        "entry_date": entry_date.date() if hasattr(entry_date, "date") else entry_date,
        "exit_date": exit_date.date() if hasattr(exit_date, "date") else exit_date,
        "entry": round(float(entry_price), 4),
        "exit": round(float(exit_price), 4),
        "ret": float(exit_price / entry_price - 1.0),
        "pnl": float(pnl),
        "cost_basis": float(cost_basis),
        "reason": reason,
        "hold_days": int((exit_date - entry_date).days),
    }


def _trade_stats(trades: list[dict]) -> dict:
    if not trades:
        return {"n": 0, "win_rate": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
                "profit_factor": 0.0, "expectancy": 0.0, "avg_hold_days": 0.0}
    df = pd.DataFrame(trades)
    wins, losses = df[df.ret > 0], df[df.ret <= 0]
    gross_win, gross_loss = wins.pnl.sum(), -losses.pnl.sum()
    return {
        "n": int(len(df)),
        "win_rate": float(len(wins) / len(df)),
        "avg_win": float(wins.ret.mean()) if len(wins) else 0.0,
        "avg_loss": float(losses.ret.mean()) if len(losses) else 0.0,
        "profit_factor": float(gross_win / gross_loss) if gross_loss > 0 else float("inf"),
        "expectancy": float(df.ret.mean()),
        "avg_hold_days": float(df.hold_days.mean()),
    }


UNIVERSE = {
    "sh510300": "沪深300ETF",
    "sz159915": "创业板ETF",
    "sh518880": "黄金ETF",
    "sh512480": "半导体ETF",
    "sh512880": "证券ETF",
    "sh588000": "科创50ETF",
}


def main() -> None:
    rules = RiskRules()
    print(f"仓位比例 = 单笔风险{rules.risk_per_trade:.0%} / 止损{rules.stop_loss:.0%} "
          f"= {rules.position_fraction:.0%} 权益/笔\n")

    out_dir = Path.home() / "quant-projects" / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)

    rows, curves = [], {}
    for sym, name in UNIVERSE.items():
        try:
            df = ensure_frame(sym)
        except Exception as exc:  # noqa: BLE001
            print(f"{sym} {name} 取数失败：{exc}")
            continue
        res = run_backtest(df, rules)
        rows.append({"symbol": sym, "name": name, **res["metrics"]})
        curves[sym] = res["equity"]
        res["trades"].to_csv(out_dir / f"trades_{sym}.csv", index=False, encoding="utf-8-sig")

    tbl = pd.DataFrame(rows)
    tbl.to_csv(out_dir / "etf_swing_metrics.csv", index=False, encoding="utf-8-sig")

    show = tbl[["name", "n", "win_rate", "avg_win", "avg_loss", "profit_factor",
                "expectancy", "annual_return", "sharpe", "max_drawdown", "buy_hold"]]
    pd.set_option("display.width", 200, "display.max_columns", 50)
    print(show.to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    eq_df = pd.DataFrame(curves)
    eq_df.to_csv(out_dir / "etf_swing_equity.csv", encoding="utf-8-sig")


if __name__ == "__main__":
    os.environ.setdefault("NO_PROXY", "*")
    main()
