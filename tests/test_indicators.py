import numpy as np
import pandas as pd
import pytest

from aimake_taiex import indicators as ind


def _s(vals, start="2020-01-31", freq="ME"):
    try:
        idx = pd.date_range(start, periods=len(vals), freq=freq)
    except ValueError:
        idx = pd.date_range(start, periods=len(vals), freq="M")
    return pd.Series(vals, index=idx, dtype=float)


def test_sma_matches_hand_computation_and_warmup_is_nan():
    s = _s([1, 2, 3, 4, 5])
    m = ind.sma(s, 3)
    assert np.isnan(m.iloc[0]) and np.isnan(m.iloc[1])
    assert m.iloc[2] == pytest.approx(2.0)
    assert m.iloc[4] == pytest.approx(4.0)


def test_rsi_wilder_against_manual_loop():
    rng = np.random.default_rng(1)
    s = _s(100 + np.cumsum(rng.normal(0, 1, 60)))
    n = 14
    r = ind.rsi(s, n)
    # 手算 Wilder：首值簡單平均，其後 (prev*(n-1)+cur)/n
    d = s.diff().to_numpy()
    up = np.where(d > 0, d, 0.0)[1:]
    dn = np.where(d < 0, -d, 0.0)[1:]
    au, ad = up[:n].mean(), dn[:n].mean()
    for i in range(n, len(up)):
        au = (au * (n - 1) + up[i]) / n
        ad = (ad * (n - 1) + dn[i]) / n
    manual = 100 - 100 / (1 + au / ad)
    assert r.iloc[-1] == pytest.approx(manual, rel=1e-9)
    assert np.isnan(r.iloc[n - 1]) and not np.isnan(r.iloc[n])


def test_rsi_all_up_is_100_and_bounded():
    s = _s(np.arange(1, 40, dtype=float))
    r = ind.rsi(s, 14).dropna()
    assert (r == 100.0).all()
    rng = np.random.default_rng(2)
    r2 = ind.rsi(_s(100 + np.cumsum(rng.normal(0, 1, 200))), 14).dropna()
    assert ((r2 >= 0) & (r2 <= 100)).all()


def test_macd_sign_follows_trend():
    up = _s(np.linspace(100, 300, 80))
    m = ind.macd(up)
    assert m["dif"].dropna().iloc[-1] > 0
    down = _s(np.linspace(300, 100, 80))
    assert ind.macd(down)["dif"].dropna().iloc[-1] < 0
    assert np.isnan(m["hist"].iloc[26 + 9 - 3])  # 暖機期 NaN，不補零


def test_resample_month_uses_last_trading_day_and_ohlc_rules():
    idx = pd.bdate_range("2024-01-01", "2024-02-29")
    close = pd.Series(np.arange(len(idx), dtype=float) + 100, index=idx)
    df = pd.DataFrame({"open": close - 0.5, "high": close + 1, "low": close - 1, "close": close}, index=idx)
    m = ind.resample_ohlc(df, "M")
    assert list(m.index) == [pd.Timestamp("2024-01-31"), pd.Timestamp("2024-02-29")]
    jan = df.loc["2024-01"]
    assert m.iloc[0]["open"] == jan["open"].iloc[0]
    assert m.iloc[0]["close"] == jan["close"].iloc[-1]
    assert m.iloc[0]["high"] == jan["high"].max()
    assert m.iloc[0]["low"] == jan["low"].min()
    # 只有收盤的來源：open/high/low 用 close 代
    m2 = ind.resample_ohlc(df[["close"]], "M")
    assert m2.iloc[0]["low"] == jan["close"].min()
    w = ind.resample_ohlc(df, "W")
    assert all(d.weekday() <= 4 for d in w.index)


def test_pivot_highs_marks_peak_bar_only():
    s = _s([1, 2, 5, 3, 2, 4, 6, 5, 4])
    p = ind.pivot_highs(s, 2, 2)
    assert list(np.flatnonzero(p.to_numpy())) == [2, 6]


def test_resample_fills_rowwise_missing_ohl_from_close():
    """只有收盤的那幾日（證交所 1999 前）逐日用收盤代，整月低點不得因此變 NaN。"""
    import numpy as np
    import pandas as pd
    from aimake_taiex.indicators import resample_ohlc
    idx = pd.to_datetime(["1998-12-29", "1998-12-30", "1999-01-05", "1999-01-06"])
    daily = pd.DataFrame({"open": [np.nan, np.nan, 6310.41, 6082.02], "high": [np.nan, np.nan, 6310.41, 6280.93],
                          "low": [np.nan, np.nan, 6111.64, 5988.06], "close": [6400.0, 6418.43, 6152.43, 6199.91]}, index=idx)
    m = resample_ohlc(daily, "M")
    assert len(m) == 2
    assert m.iloc[0]["low"] == 6400.0 and m.iloc[0]["high"] == 6418.43 and m.iloc[0]["open"] == 6400.0
    assert m.iloc[1]["low"] == 5988.06


def test_daily_timeframe_fills_close_only_days():
    """證交所 1999 前只有收盤：日線也要用收盤代開高低（否則圖畫不出來、回測整條 NaN）。"""
    import numpy as np
    import pandas as pd
    from aimake_taiex.indicators import resample_ohlc
    idx = pd.to_datetime(["1998-12-30", "1998-12-31", "1999-01-05"])
    d = pd.DataFrame({"open": [np.nan, np.nan, 10.0], "high": [np.nan, np.nan, 12.0],
                      "low": [np.nan, np.nan, 9.0], "close": [7.0, 8.0, 11.0]}, index=idx)
    out = resample_ohlc(d, "D")
    assert out.loc["1998-12-31"].tolist() == [8.0, 8.0, 8.0, 8.0]
    assert out.loc["1999-01-05"].tolist() == [10.0, 12.0, 9.0, 11.0]
    assert not out.isna().any().any()
