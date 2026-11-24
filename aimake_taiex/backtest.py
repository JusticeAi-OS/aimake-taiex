"""回測引擎：只做多／空手（long/flat），一次全倉，無槓桿、無放空。

成交：預設訊號那根收盤確認、**下一根開盤**成交（fill=next_open）；
fill=close 則同根收盤成交（較樂觀，供對照）。
手續費／滑價以 bps 計（指數本身不能買，實際標的是 0050/期貨等；
預設 0，使用者自己依標的填）。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any

import numpy as np
import pandas as pd


@dataclass
class Trade:
    entry_date: pd.Timestamp
    entry_price: float
    exit_date: pd.Timestamp | None = None
    exit_price: float | None = None
    bars: int = 0
    reason: str = ""

    @property
    def ret(self) -> float | None:
        if self.exit_price is None:
            return None
        return self.exit_price / self.entry_price - 1.0


@dataclass
class Result:
    frame: pd.DataFrame                 # 每根 K：訊號、部位、權益
    trades: list[Trade]
    metrics: dict[str, Any]
    benchmark: dict[str, Any]
    config: dict[str, Any] = field(default_factory=dict)

    def trades_frame(self) -> pd.DataFrame:
        rows = []
        for t in self.trades:
            d = asdict(t)
            d["ret_pct"] = None if t.ret is None else round(t.ret * 100, 2)
            rows.append(d)
        return pd.DataFrame(rows)


def _cost(price: float, bps: float, side: int) -> float:
    """side=+1 買（價格往上吃）、-1 賣（往下吃）。"""
    return price * (1.0 + side * bps / 10_000.0)


def run(sig: pd.DataFrame, cfg: dict[str, Any]) -> Result:
    ex = cfg["execution"]
    fill = ex.get("fill", "next_open")
    bps = float(ex.get("fee_bps", 0.0)) + float(ex.get("slippage_bps", 0.0))
    cash0 = float(cfg.get("start_cash", 1_000_000.0))

    df = sig.copy()
    n = len(df)
    # 可交易起點＝「規則用到的」指標都暖機完的第一根：支撐線（進場用）、MACD、RSI。
    # 其他只拿來看的長均線（10／20 年線）資料不夠就讓它 NaN，不該因此整段不能回測
    # ——Google Finance 的加權指數只從 2008-10 起，240 月線永遠算不出來，實錘。
    sup = int(cfg.get("support_ma", 60))
    warm_cols = [f"ma{sup}", "macd_hist", "rsi"]
    stop_ma = (cfg.get("exit") or {}).get("stop_below_ma")
    if stop_ma and f"ma{int(stop_ma)}" in df.columns:
        warm_cols.append(f"ma{int(stop_ma)}")
    valid = df[warm_cols].notna().all(axis=1)
    if not valid.any():
        raise ValueError(f"資料不足：{warm_cols} 都還沒暖機完，沒有任何可交易的 K 棒")
    start_i = int(np.argmax(valid.to_numpy()))

    pos = np.zeros(n, dtype=int)
    equity = np.full(n, np.nan)
    cash = cash0
    units = 0.0
    trades: list[Trade] = []
    open_t: Trade | None = None
    pending: str | None = None  # 'buy' / 'sell' 待下一根開盤成交

    opens = df["open"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    entry = df["entry_signal"].to_numpy()
    exit_ = df["exit_signal"].to_numpy()
    reasons = df["exit_reason"].astype(str).to_numpy() if "exit_reason" in df else np.array(["macd_fade+rsi_lower_highs"] * n)
    dates = df.index

    initial_long = cfg.get("entry", {}).get("initial_position", "flat") == "long"

    for i in range(start_i, n):
        # ① 先處理上一根留下的待成交單（在本根開盤成交）
        if pending == "buy" and units == 0.0:
            px = _cost(opens[i], bps, +1)
            units = cash / px
            cash = 0.0
            open_t = Trade(entry_date=dates[i], entry_price=px)
        elif pending == "sell" and units > 0.0:
            px = _cost(opens[i], bps, -1)
            cash = units * px
            units = 0.0
            assert open_t is not None
            open_t.exit_date, open_t.exit_price = dates[i], px
            open_t.bars = int(np.searchsorted(dates, dates[i]) - np.searchsorted(dates, open_t.entry_date))
            trades.append(open_t)
            open_t = None
        pending = None

        # ② 初始就持有（對照用）
        if initial_long and i == start_i and units == 0.0:
            px = _cost(opens[i], bps, +1)
            units = cash / px
            cash = 0.0
            open_t = Trade(entry_date=dates[i], entry_price=px, reason="initial")

        # ③ 本根收盤看訊號
        if units > 0.0 and exit_[i]:
            if fill == "close":
                px = _cost(closes[i], bps, -1)
                cash = units * px
                units = 0.0
                assert open_t is not None
                open_t.exit_date, open_t.exit_price = dates[i], px
                open_t.reason = reasons[i]
                trades.append(open_t)
                open_t = None
            else:
                pending = "sell"
                if open_t is not None:
                    open_t.reason = reasons[i]
        elif units == 0.0 and entry[i] and pending is None:
            if fill == "close":
                px = _cost(closes[i], bps, +1)
                units = cash / px
                cash = 0.0
                open_t = Trade(entry_date=dates[i], entry_price=px)
            else:
                pending = "buy"

        pos[i] = 1 if units > 0.0 else 0
        equity[i] = cash + units * closes[i]

    if open_t is not None:
        trades.append(open_t)  # 仍持有中：exit 欄位留空

    df["position"] = pos
    df["equity"] = equity
    df["pending_order"] = ""
    if pending:
        df.iloc[-1, df.columns.get_loc("pending_order")] = pending

    eq = df["equity"].iloc[start_i:]
    bh_start = closes[start_i]
    df["benchmark_equity"] = np.nan
    df.iloc[start_i:, df.columns.get_loc("benchmark_equity")] = cash0 * closes[start_i:] / bh_start

    metrics = _metrics(eq, df.index[start_i], df.index[-1], trades, pos[start_i:])
    bench = _metrics(df["benchmark_equity"].iloc[start_i:], df.index[start_i], df.index[-1], [], np.ones(n - start_i, dtype=int))
    metrics["tradable_from"] = str(df.index[start_i].date())
    metrics["pending_order"] = pending or ""
    return Result(frame=df, trades=trades, metrics=metrics, benchmark=bench, config=cfg)


def _metrics(eq: pd.Series, d0: pd.Timestamp, d1: pd.Timestamp, trades: list[Trade], pos: np.ndarray) -> dict[str, Any]:
    eq = eq.dropna()
    if len(eq) < 2:
        return {"bars": int(len(eq))}
    total = eq.iloc[-1] / eq.iloc[0] - 1.0
    years = max((d1 - d0).days / 365.25, 1e-9)
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1.0 / years) - 1.0
    dd = eq / eq.cummax() - 1.0
    closed = [t for t in trades if t.ret is not None]
    wins = [t for t in closed if t.ret > 0]
    return {
        "bars": int(len(eq)),
        "years": round(years, 2),
        "total_return_pct": round(total * 100, 2),
        "cagr_pct": round(cagr * 100, 2),
        "max_drawdown_pct": round(float(dd.min()) * 100, 2),
        "exposure_pct": round(float(np.mean(pos)) * 100, 1),
        "trades_closed": len(closed),
        "trades_open": len(trades) - len(closed),
        "win_rate_pct": round(len(wins) / len(closed) * 100, 1) if closed else None,
        "avg_trade_ret_pct": round(float(np.mean([t.ret for t in closed])) * 100, 2) if closed else None,
        "final_equity": round(float(eq.iloc[-1]), 0),
    }
