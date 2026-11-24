import numpy as np
import pandas as pd
import pytest

from aimake_taiex import signals as sg
from aimake_taiex.synth import synthetic_daily
from aimake_taiex.indicators import resample_ohlc


def _idx(n):
    try:
        return pd.date_range("2000-01-31", periods=n, freq="ME")
    except ValueError:
        return pd.date_range("2000-01-31", periods=n, freq="M")


def _df(**cols):
    n = len(next(iter(cols.values())))
    return pd.DataFrame({k: np.asarray(v, dtype=float) for k, v in cols.items()}, index=_idx(n))


# ── MACD 退潮 ──────────────────────────────────────────────────────────
def test_macd_fading_hist_decline_two_bars_from_positive():
    m = _df(hist=[0.5, 1.0, 2.0, 1.5, 1.0], dif=[0] * 5, dea=[0] * 5)
    f = sg.macd_fading(m, "hist_decline", 2, True)
    assert list(f) == [False, False, False, False, True]


def test_macd_fading_negative_controls():
    # 只跌一根 → 不算
    m = _df(hist=[0.5, 1.0, 2.0, 1.5, 1.6], dif=[0] * 5, dea=[0] * 5)
    assert not sg.macd_fading(m, "hist_decline", 2, True).iloc[-1]
    # 從負值開始跌 → require_positive_start 擋掉；關掉就放行
    m = _df(hist=[-0.5, -1.0, -2.0, -2.5, -3.0], dif=[0] * 5, dea=[0] * 5)
    assert not sg.macd_fading(m, "hist_decline", 2, True).iloc[-1]
    assert sg.macd_fading(m, "hist_decline", 2, False).iloc[-1]


def test_macd_dead_cross_mode():
    m = _df(hist=[0] * 4, dif=[1, 1, 0.5, -0.5], dea=[0, 0, 0, 0])
    f = sg.macd_fading(m, "dead_cross", 2, True)
    assert list(f) == [False, False, False, True]


# ── RSI 一波比一波低 ────────────────────────────────────────────────────
def _lh(r, **kw):
    base = dict(pivot_left=2, pivot_right=2, min_peak_rsi=50.0, max_age_bars=6, require_price_higher=False)
    base.update(kw)
    r = pd.Series(r, index=_idx(len(r)), dtype=float)
    close = pd.Series(np.linspace(100, 200, len(r)), index=r.index)
    return sg.rsi_lower_highs(r, close, **base)


def test_rsi_lower_highs_fires_at_confirmation_not_at_peak():
    #            0   1   2   3   4   5   6   7   8   9   10
    r = _lh([40, 50, 75, 60, 50, 55, 65, 55, 50, 45, 40])
    # 峰1 在 idx2(75)、確認於 idx4；峰2 在 idx6(65)、確認於 idx8
    lh = r["rsi_lower_highs"].to_numpy()
    assert not lh[:8].any()
    assert lh[8] and lh[9] and lh[10]
    assert r["rsi_peak_prev"].iloc[8] == 75 and r["rsi_peak_last"].iloc[8] == 65


def test_rsi_lower_highs_negative_controls():
    # 一波比一波高 → False
    assert not _lh([40, 50, 65, 60, 50, 55, 75, 55, 50, 45, 40])["rsi_lower_highs"].any()
    # 前峰低於 min_peak_rsi（低檔小波）→ False；把門檻降到 40 就放行
    low = [20, 30, 45, 35, 30, 32, 40, 30, 25, 20, 15]
    assert not _lh(low)["rsi_lower_highs"].any()
    assert _lh(low, min_peak_rsi=40.0)["rsi_lower_highs"].iloc[-1]
    # 後峰確認太久以前 → 過期
    r = [40, 50, 75, 60, 50, 55, 65, 55, 50] + [45] * 10
    out = _lh(r, max_age_bars=3)["rsi_lower_highs"].to_numpy()
    assert out[8] and out[11] and not out[12]


def test_rsi_lower_highs_require_price_higher():
    r = [40, 50, 75, 60, 50, 55, 65, 55, 50, 45, 40]
    rs = pd.Series(r, index=_idx(len(r)), dtype=float)
    falling_price = pd.Series(np.linspace(200, 100, len(r)), index=rs.index)
    kw = dict(pivot_left=2, pivot_right=2, min_peak_rsi=50.0, max_age_bars=6)
    assert sg.rsi_lower_highs(rs, falling_price, require_price_higher=False, **kw)["rsi_lower_highs"].iloc[-1]
    assert not sg.rsi_lower_highs(rs, falling_price, require_price_higher=True, **kw)["rsi_lower_highs"].iloc[-1]


# ── 進場 ────────────────────────────────────────────────────────────────
def test_entry_touch_and_reclaim():
    ma = pd.Series([100.0] * 5, index=_idx(5))
    bars = _df(open=[110, 110, 110, 95, 102], high=[115, 112, 108, 99, 105],
               low=[105, 101, 99.5, 90, 98], close=[112, 108, 103, 95, 102])
    e = sg.entry_signal(bars, ma, mode="touch_or_reclaim", touch_tolerance_pct=1.0, use_low=True)
    # idx1: low 101 ≤ 100*1.01 且收盤≥ma → 觸線；idx2: low 99.5 觸線且收 103 ≥ 100 → 觸線
    # idx3: 收 95 < ma（跌破）→ 不進；idx4: 收 102 > ma 且前根 95 ≤ ma → 重新站回
    assert list(e) == [False, True, True, False, True]
    e2 = sg.entry_signal(bars, ma, mode="reclaim_only", touch_tolerance_pct=1.0, use_low=True)
    assert list(e2) == [False, False, False, False, True]
    e3 = sg.entry_signal(bars, ma, mode="touch_or_reclaim", touch_tolerance_pct=1.0, use_low=False)
    assert not e3.iloc[1]  # 用收盤判：108 沒觸到 101


# ── 不偷看未來 ─────────────────────────────────────────────────────────
def test_no_lookahead_signals_identical_when_series_truncated():
    cfg = sg.load_config(None)
    daily = synthetic_daily(start="1995-01-02", end="2026-11-21", seed=3)
    bars = resample_ohlc(daily, "M")
    full = sg.compute(bars, cfg)
    cols = ["macd_fading", "rsi_lower_highs", "exit_signal", "entry_signal"]
    for cut in (200, 260, 320, len(bars) - 1):
        part = sg.compute(bars.iloc[:cut], cfg)
        pd.testing.assert_frame_equal(full[cols].iloc[:cut], part[cols])


def test_load_config_merges_and_forces_support_in_windows(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"support_ma": 48, "ma_windows": [120], "macd_fade": {"bars": 3}}', encoding="utf-8")
    cfg = sg.resolve_windows(sg.load_config(p), "M")
    assert 48 in cfg["ma_windows"] and 120 in cfg["ma_windows"]
    assert cfg["macd_fade"]["bars"] == 3 and cfg["macd_fade"]["mode"] == "hist_decline"
    assert cfg["rsi"]["period"] == 14


# ── 退場選項（預設關＝原始規則）────────────────────────────────────────
def _bars_for_exit_options():
    cfg = sg.load_config(None)
    daily = synthetic_daily(start="1995-01-02", end="2026-11-21", seed=3)
    return cfg, resample_ohlc(daily, "M")


def test_exit_default_is_same_bar_conjunction():
    cfg, bars = _bars_for_exit_options()
    out = sg.compute(bars, cfg)
    assert (out["exit_signal"] == (out["macd_fading"] & out["rsi_lower_highs"])).all()
    assert "stop_signal" not in out.columns


def test_exit_macd_within_bars_is_superset_and_matches_rolling():
    cfg, bars = _bars_for_exit_options()
    base = sg.compute(bars, cfg)["exit_signal"]
    cfg["exit"]["macd_within_bars"] = 3
    out = sg.compute(bars, cfg)
    assert (out["exit_signal"] | ~base).all()  # base ⊆ widened
    expect = out["macd_fading"].astype(int).rolling(3, min_periods=1).max().astype(bool) & out["rsi_lower_highs"]
    assert (out["exit_signal"] == expect).all()
    assert out["exit_signal"].sum() >= base.sum()


def test_exit_stop_below_ma_adds_reason_and_fires_when_below():
    cfg, bars = _bars_for_exit_options()
    cfg["exit"]["stop_below_ma"] = 120
    out = sg.compute(bars, cfg)
    below = (out["close"] < out["ma120"]) & out["ma120"].notna()
    assert (out.loc[below, "exit_signal"]).all()
    assert set(out.loc[below & ~(out["macd_fading"] & out["rsi_lower_highs"]), "exit_reason"]) == {"stop_below_ma120"}
    assert (out.loc[~out["exit_signal"], "exit_reason"] == "").all()


# ── 年→根 換算 ──────────────────────────────────────────────────────────
def test_resolve_windows_by_timeframe():
    m = sg.resolve_windows(sg.load_config(None), "M")
    assert m["ma_windows"] == [60, 120, 240] and m["support_ma"] == 60
    assert m["ma_labels"]["60"].startswith("5年線")
    w = sg.resolve_windows(sg.load_config(None), "W")
    assert w["ma_windows"] == [260, 520, 1040] and w["support_ma"] == 260
    cfg = sg.load_config(None); cfg["timeframes"] = {}   # 沒有 per-tf 設定時日線也走年換算
    d = sg.resolve_windows(cfg, "D")
    assert d["support_ma"] == 1225


def test_explicit_bars_are_not_rescaled():
    cfg = sg.load_config(None)
    cfg["ma_windows"] = [60, 120]; cfg["support_ma"] = 60
    w = sg.resolve_windows(cfg, "W")
    assert w["ma_windows"] == [60, 120] and w["support_ma"] == 60
    assert w["ma_labels"]["60"] == "60週線"


def test_per_timeframe_bars_override_year_conversion():
    cfg = sg.load_config(None)
    d = sg.resolve_windows(dict(cfg), "D")
    assert d["ma_windows"] == [20, 60, 120, 240] and d["support_ma"] == 240
    assert d["ma_labels"]["240"] == "240日線"
    m = sg.resolve_windows(dict(cfg), "M")
    assert m["ma_windows"] == [60, 120, 240]  # M 沒列在 timeframes → 年換算
