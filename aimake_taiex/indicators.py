"""技術指標（純 pandas，確定性，無外部指標庫）。

所有函式輸入 pd.Series（index 為 DatetimeIndex），輸出對齊同一 index。
暖機期（資料不足）一律回 NaN，不補零——補零會讓回測在資料開頭偽造訊號。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# 週／月重取樣：pandas 2.2+ 改名 'ME'；舊版用 'M'。這裡自己判。
_MONTH_RULE = "ME" if pd.__version__ >= "2.2" else "M"
_WEEK_RULE = "W-FRI"


def resample_ohlc(daily: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """日資料 → 週（W，週五收）或月（M，月末收）K 棒。

    daily 需含 close；open/high/low 若缺就用 close 代（只剩收盤價來源時）。
    回傳欄位固定 open/high/low/close，index 為該期最後一個**實際交易日**。
    """
    tf = timeframe.upper()
    if tf in ("D", "DAY", "DAILY"):
        out = daily.copy()
        # 只有收盤的日子（證交所 1999 前）一樣用收盤代開高低：不然日線 K 棒有空值，圖畫不出來、
        # 回測在空的開盤價成交整條變 NaN（2026-12-03 GX10 日線整片空白，實錘）
        for c in ("open", "high", "low"):
            out[c] = out[c].fillna(out["close"]) if c in out.columns else out["close"]
    else:
        rule = _MONTH_RULE if tf in ("M", "MONTH", "MONTHLY") else _WEEK_RULE if tf in ("W", "WEEK", "WEEKLY") else None
        if rule is None:
            raise ValueError(f"unknown timeframe: {timeframe!r} (use D/W/M)")
        d = daily.copy()
        for c in ("open", "high", "low"):
            if c not in d.columns:
                d[c] = d["close"]
            else:  # 只有收盤的那幾日（例如證交所 1999 前的資料）逐日用收盤代，不然整月的低點會是 NaN
                d[c] = d[c].fillna(d["close"])
        g = d.resample(rule)
        out = pd.DataFrame({
            "open": g["open"].first(),
            "high": g["high"].max(),
            "low": g["low"].min(),
            "close": g["close"].last(),
            "last_day": g["close"].apply(lambda s: s.index[-1] if len(s) else pd.NaT),
        }).dropna(subset=["close"])
        out.index = pd.DatetimeIndex(out["last_day"])
        out = out.drop(columns=["last_day"])
        out.index.name = "date"
    return out[["open", "high", "low", "close"]] if {"open", "high", "low"} <= set(out.columns) else out


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    # adjust=False ＝ 傳統遞迴 EMA；前 n-1 根設 NaN 當暖機（pandas 預設不會）
    e = s.ewm(span=n, adjust=False, min_periods=n).mean()
    return e


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    """回傳 dif（快慢 EMA 差）、dea（dif 的 EMA，台灣慣稱 MACD 線）、hist（柱＝dif−dea）。

    注意：台灣看盤軟體的「MACD 柱」有的畫 dif−dea、有的畫 2×(dif−dea)（OSC）。
    本工具用 dif−dea；只影響柱高比例，不影響「退潮」判定（只看方向）。
    """
    dif = ema(close, fast) - ema(close, slow)
    dea = dif.ewm(span=signal, adjust=False, min_periods=signal).mean()
    hist = dif - dea
    return pd.DataFrame({"dif": dif, "dea": dea, "hist": hist})


def _wilder(x: np.ndarray, n: int) -> np.ndarray:
    """Wilder 平滑：前 n 個有效值簡單平均起步，其後 (prev*(n-1)+cur)/n。NaN 暖機。"""
    out = np.full(len(x), np.nan)
    valid = np.flatnonzero(~np.isnan(x))
    if len(valid) < n:
        return out
    k = valid[0]
    seg = x[k:k + n]
    if np.isnan(seg).any():  # 中段有洞就不算（資料品質問題要浮出，不要蓋過去）
        return out
    prev = seg.mean()
    out[k + n - 1] = prev
    for i in range(k + n, len(x)):
        if np.isnan(x[i]):
            out[i:] = np.nan
            return out
        prev = (prev * (n - 1) + x[i]) / n
        out[i] = prev
    return out


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI（前 n 根簡單平均起步＋Wilder 遞迴，與多數看盤軟體一致）。

    用 pandas ewm(alpha=1/n) 會少掉「簡單平均起步」那一步，數值會與看盤軟體
    差到小數點前（本工具 selftest 以手算迴圈當控制組抓到過），所以自己寫。
    """
    delta = close.diff().to_numpy(dtype=float)
    up = np.where(delta > 0, delta, 0.0)
    dn = np.where(delta < 0, -delta, 0.0)
    up[np.isnan(delta)] = np.nan
    dn[np.isnan(delta)] = np.nan
    au = _wilder(up, n)
    ad = _wilder(dn, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = au / ad
        out = 100.0 - 100.0 / (1.0 + rs)
    out = np.where((ad == 0) & ~np.isnan(au), 100.0, out)
    return pd.Series(out, index=close.index, name=f"rsi{n}")


def pivot_highs(s: pd.Series, left: int = 2, right: int = 2) -> pd.Series:
    """標出區間高點：s[t] 嚴格大於左 left 根、且 ≥ 右 right 根（右側用 ≥ 容忍平頂）。

    回傳 bool Series，**標在高點那一根**。但那一根要等右側 right 根走完才確認——
    使用者（回測）必須自己把它往後挪 right 根再用，否則偷看未來。見 signals.confirmed_pivots。
    """
    v = s.to_numpy(dtype=float)
    n = len(v)
    out = np.zeros(n, dtype=bool)
    for i in range(left, n - right):
        c = v[i]
        if np.isnan(c):
            continue
        lw = v[i - left:i]
        rw = v[i + 1:i + 1 + right]
        if np.isnan(lw).any() or np.isnan(rw).any():
            continue
        if (c > lw).all() and (c >= rw).all():
            out[i] = True
    return pd.Series(out, index=s.index, name="pivot_high")
