"""訊號層：把「國睿的判斷規則」寫成可回測的布林欄位。

規則（strategy.json 可調，預設值即原始口述）：
  退場 = MACD 退潮 AND RSI 一波比一波低        （兩者同時成立那一根才算）
  進場 = 指數回到 5 年線（低點觸到、或收盤重新站回）
  平時不判高點——所以沒有「高點出場」規則，退場只有上面那一條。

**不偷看未來**：RSI 波峰要等右側 pivot_right 根走完才確認，訊號標在確認那一根；
MACD 柱用的是已收盤的值。回測成交在下一根開盤（execution.fill 可改）。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import indicators as ind

DEFAULT_CONFIG: dict[str, Any] = {
    "timeframe": "M",
    # 均線以「年」設定，依時間框架換算成根數：月 ×12、週 ×52、日 ×245（台股一年約 245 個交易日）。
    # 事故來源：第一版寫死 60 根，月線是 5 年沒錯，切到週線就變成 1.15 年線還掛著「5年線」的名字。
    "ma_years": [5, 10, 20],
    "support_years": 5,
    "bars_per_year": {"M": 12, "W": 52, "D": 245},
    # 每個時間框架可各自指定根數（瀏覽器介面改的就是這一塊）；有指定的框架以此為準，沒指定的用年換算。
    # 日線預設＝台股慣用 20／60／120／240（月／季／半年／年線），支撐線＝年線；日線不是主用框架，只是看。
    "timeframes": {
        "D": {"ma": [20, 60, 120, 240], "support": 240},
    },
    # 直接給根數也行（ma_windows／support_ma），給了就以根數為準、不再換算。
    "ma_windows": None,
    "ma_labels": {},
    "support_ma": None,
    "macd": {"fast": 12, "slow": 26, "signal": 9},
    "macd_fade": {"mode": "hist_decline", "bars": 2, "require_positive_start": True},
    "rsi": {"period": 14},
    "rsi_lower_highs": {
        "pivot_left": 2, "pivot_right": 2,
        "min_peak_rsi": 50.0,
        "max_age_bars": 6,
        "require_price_higher": False,
    },
    "exit": {"macd_within_bars": 1, "stop_below_ma": None},
    "entry": {"mode": "touch_or_reclaim", "touch_tolerance_pct": 1.0, "use_low": True,
              "initial_position": "flat"},
    "execution": {"fill": "next_open", "fee_bps": 0.0, "slippage_bps": 0.0},
    "start_cash": 1_000_000.0,
}


def load_config(path: str | Path | None) -> dict[str, Any]:
    """讀 strategy.json，缺的鍵用預設補（淺合併兩層）。沒給路徑＝全預設。"""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path is None:
        return cfg
    user = json.loads(Path(path).read_text(encoding="utf-8"))
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


def resolve_windows(cfg: dict[str, Any], timeframe: str | None = None) -> dict[str, Any]:
    """把 ma_years／support_years 換算成當前時間框架的根數，寫回 ma_windows／support_ma／ma_labels。

    使用者若明給 ma_windows（根數），尊重它、不換算。回傳同一個 dict（就地改）。
    """
    tf = (timeframe or cfg.get("timeframe") or "M").upper()[0]
    cfg["timeframe"] = tf
    bpy = int(cfg.get("bars_per_year", {}).get(tf, {"M": 12, "W": 52, "D": 245}[tf]))
    unit = {"M": "月", "W": "週", "D": "日"}[tf]
    per_tf = (cfg.get("timeframes") or {}).get(tf)
    if per_tf and per_tf.get("ma") and not cfg.get("ma_windows"):
        cfg["ma_windows"] = [int(x) for x in per_tf["ma"]]
        cfg["support_ma"] = int(per_tf.get("support") or cfg["ma_windows"][0])
        cfg["ma_labels"] = dict(per_tf.get("labels") or {})
    if cfg.get("ma_windows"):
        cfg["ma_windows"] = [int(x) for x in cfg["ma_windows"]]
        if cfg.get("support_ma") is None:
            cfg["support_ma"] = cfg["ma_windows"][0]
        labels = dict(cfg.get("ma_labels") or {})
        for w in cfg["ma_windows"]:
            yrs = w / bpy
            labels.setdefault(str(w), f"{yrs:g}年線（{w}{unit}）" if abs(yrs - round(yrs)) < 1e-9 and yrs >= 1 else f"{w}{unit}線")
        cfg["ma_labels"] = labels
    else:
        years = [float(y) for y in cfg.get("ma_years", [5, 10, 20])]
        sy = float(cfg.get("support_years", years[0]))
        if sy not in years:
            years = sorted(set(years) | {sy})
        cfg["ma_windows"] = [int(round(y * bpy)) for y in years]
        cfg["support_ma"] = int(round(sy * bpy))
        cfg["ma_labels"] = {str(int(round(y * bpy))): f"{y:g}年線（{int(round(y * bpy))}{unit}）" for y in years}
    if int(cfg["support_ma"]) not in cfg["ma_windows"]:
        cfg["ma_windows"] = sorted(set(cfg["ma_windows"]) | {int(cfg["support_ma"])})
    return cfg


def confirmed_pivots(flags: pd.Series, right: int) -> pd.Series:
    """pivot 標在高點那根；往後挪 right 根＝「這一根才知道前面是高點」。"""
    return flags.shift(right, fill_value=False).astype(bool)


def macd_fading(m: pd.DataFrame, mode: str, bars: int, require_positive_start: bool) -> pd.Series:
    h, dif, dea = m["hist"], m["dif"], m["dea"]
    if mode == "hist_decline":
        cond = pd.Series(True, index=h.index)
        for i in range(bars):
            cond &= h.shift(i) < h.shift(i + 1)
        if require_positive_start:
            cond &= h.shift(bars) > 0
        cond &= h.notna() & h.shift(bars).notna()
        return cond.fillna(False).astype(bool)
    if mode == "dead_cross":
        cond = (dif < dea) & (dif.shift(1) >= dea.shift(1))
        return cond.fillna(False).astype(bool)
    if mode == "dif_decline":
        cond = pd.Series(True, index=h.index)
        for i in range(bars):
            cond &= dif.shift(i) < dif.shift(i + 1)
        cond &= dif.notna() & dif.shift(bars).notna()
        return cond.fillna(False).astype(bool)
    raise ValueError(f"unknown macd_fade.mode: {mode!r}")


def rsi_lower_highs(r: pd.Series, close: pd.Series, *, pivot_left: int, pivot_right: int,
                    min_peak_rsi: float, max_age_bars: int, require_price_higher: bool) -> pd.DataFrame:
    """回傳 DataFrame：lower_highs(bool)、peak_prev、peak_last（供報表說「哪兩波」）。

    定義：到第 t 根為止**已確認**的最近兩個 RSI 波峰 p1（前）、p2（後），
      p2 < p1，且 p1 ≥ min_peak_rsi（低檔小波不算「潮」），
      且 p2 的確認距今 ≤ max_age_bars（太久以前的對比不算現況）。
    require_price_higher=True 時再加「p2 那根的收盤 ≥ p1 那根的收盤」（教科書背離）。
    """
    raw = ind.pivot_highs(r, pivot_left, pivot_right)
    conf = confirmed_pivots(raw, pivot_right)
    idx = r.index
    n = len(idx)
    rv = r.to_numpy(dtype=float)
    cv = close.to_numpy(dtype=float)
    lh = np.zeros(n, dtype=bool)
    p_prev = np.full(n, np.nan)
    p_last = np.full(n, np.nan)
    peaks: list[tuple[int, int]] = []  # (peak_bar, confirm_bar)
    conf_v = conf.to_numpy()
    for t in range(n):
        if conf_v[t]:
            peaks.append((t - pivot_right, t))
        if len(peaks) >= 2:
            (b1, _), (b2, c2) = peaks[-2], peaks[-1]
            p1, p2 = rv[b1], rv[b2]
            p_prev[t], p_last[t] = p1, p2
            ok = (p2 < p1) and (p1 >= min_peak_rsi) and (t - c2 <= max_age_bars)
            if ok and require_price_higher:
                ok = cv[b2] >= cv[b1]
            lh[t] = ok
    return pd.DataFrame({"rsi_lower_highs": lh, "rsi_peak_prev": p_prev, "rsi_peak_last": p_last}, index=idx)


def entry_signal(bars: pd.DataFrame, ma: pd.Series, *, mode: str, touch_tolerance_pct: float,
                 use_low: bool) -> pd.Series:
    close = bars["close"]
    probe = bars["low"] if (use_low and "low" in bars.columns) else close
    tol = 1.0 + touch_tolerance_pct / 100.0
    touch = (probe <= ma * tol) & (close >= ma)
    reclaim = (close > ma) & (close.shift(1) <= ma.shift(1))
    if mode == "touch_or_reclaim":
        sig = touch | reclaim
    elif mode == "reclaim_only":
        sig = reclaim
    elif mode == "touch_only":
        sig = touch
    else:
        raise ValueError(f"unknown entry.mode: {mode!r}")
    return (sig & ma.notna()).fillna(False).astype(bool)


def compute(bars: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """輸入週／月 K（open/high/low/close），輸出含所有指標與訊號欄位的表。"""
    if not cfg.get("ma_windows") or cfg.get("support_ma") is None:
        resolve_windows(cfg)
    out = bars.copy()
    close = out["close"]
    for w in cfg["ma_windows"]:
        out[f"ma{int(w)}"] = ind.sma(close, int(w))
    m = ind.macd(close, **cfg["macd"])
    out[["macd_dif", "macd_dea", "macd_hist"]] = m[["dif", "dea", "hist"]]
    r = ind.rsi(close, int(cfg["rsi"]["period"]))
    out["rsi"] = r
    out["macd_fading"] = macd_fading(m, **cfg["macd_fade"])
    lh = rsi_lower_highs(r, close, **cfg["rsi_lower_highs"])
    out[lh.columns] = lh
    xc = cfg.get("exit", {})
    within = int(xc.get("macd_within_bars", 1) or 1)
    # 預設 1＝兩條件同一根成立（原始口述）。>1＝MACD 退潮在最近 within 根內出現過即可。
    fade_recent = out["macd_fading"].astype(int).rolling(within, min_periods=1).max().astype(bool)
    rule_exit = fade_recent & out["rsi_lower_highs"]
    out["exit_signal"] = rule_exit
    out["exit_reason"] = np.where(rule_exit, "macd_fade+rsi_lower_highs", "")
    stop_ma = xc.get("stop_below_ma")
    if stop_ma:  # 選用停損：收盤跌破指定均線（預設關；開了＝改變規則，報表會寫明）
        col = f"ma{int(stop_ma)}"
        if col not in out:
            out[col] = ind.sma(close, int(stop_ma))
        stop = (close < out[col]) & out[col].notna()
        out["stop_signal"] = stop
        out["exit_signal"] = out["exit_signal"] | stop
        out["exit_reason"] = np.where(rule_exit, "macd_fade+rsi_lower_highs",
                                      np.where(stop, f"stop_below_{col}", ""))
    ma_s = out[f"ma{int(cfg['support_ma'])}"]
    e = cfg["entry"]
    out["entry_signal"] = entry_signal(out, ma_s, mode=e["mode"],
                                       touch_tolerance_pct=float(e["touch_tolerance_pct"]),
                                       use_low=bool(e["use_low"]))
    out["above_support"] = (close > ma_s).where(ma_s.notna())
    return out
