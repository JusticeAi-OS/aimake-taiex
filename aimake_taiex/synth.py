"""合成測試資料：長得像大盤的多空循環（不是真資料，只供 demo／selftest）。

為什麼要有：開發容器抓不到證交所；而且單元測試不該依賴網路。
用法：python -m aimake_taiex demo（跑完整管線在合成資料上）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def synthetic_daily(start: str = "1990-01-02", end: str = "2026-11-21", seed: int = 7,
                    base: float = 5000.0) -> pd.DataFrame:
    idx = pd.bdate_range(start, end)
    n = len(idx)
    rng = np.random.default_rng(seed)
    t = np.arange(n) / 252.0  # 年
    # 長期年化 ~6% 漂移 + 約 8 年與 3.5 年兩個景氣循環 + 日雜訊
    drift = 0.06 * t
    cycle = 0.35 * np.sin(2 * np.pi * t / 8.0) + 0.12 * np.sin(2 * np.pi * t / 3.5 + 1.0)
    noise = np.cumsum(rng.normal(0, 0.011, n))
    logp = np.log(base) + drift + cycle + noise
    close = np.exp(logp)
    # 日內高低：收盤 ± 0~1.2%
    hi = close * (1 + np.abs(rng.normal(0, 0.006, n)))
    lo = close * (1 - np.abs(rng.normal(0, 0.006, n)))
    op = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, 0.003, n))
    df = pd.DataFrame({"open": op, "high": np.maximum(hi, np.maximum(op, close)),
                       "low": np.minimum(lo, np.minimum(op, close)), "close": close}, index=idx)
    df.index.name = "date"
    df["source"] = "synthetic"
    return df
