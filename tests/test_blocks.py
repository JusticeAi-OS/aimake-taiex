import copy

import numpy as np
import pandas as pd
import pytest

from aimake_taiex import backtest, blocks, signals
from aimake_taiex.indicators import resample_ohlc
from aimake_taiex.synth import synthetic_daily

ORIGINAL = {"name": "原規則", "rules": [
    {"do": "sell", "to": 0, "when": {"all": [{"is": "macd_fade"}, {"is": "rsi_lower_highs"}]}},
    {"do": "buy", "to": 1, "when": {"is": "support_touch"}},
]}


def _sig(tf="M", **cfg_over):
    cfg = signals.load_config(None)
    for k, v in cfg_over.items():
        cfg[k].update(v)
    signals.resolve_windows(cfg, tf)
    return signals.compute(resample_ohlc(synthetic_daily(), tf), cfg), cfg


# ── 原規則用積木寫，必須和 backtest 同一條權益曲線 ──────────────────────
@pytest.mark.parametrize("tf", ["M", "W"])
@pytest.mark.parametrize("fill", ["next_open", "close"])
def test_original_rule_as_blocks_equals_backtest(tf, fill):
    sig, cfg = _sig(tf, execution={"fill": fill, "fee_bps": 10.0})
    a = backtest.run(sig, cfg)
    b = blocks.run(sig, cfg, ORIGINAL)
    assert len(a.trades) >= 3, "合成資料至少要有幾筆交易，否則這個比對沒意義"
    np.testing.assert_allclose(a.frame["equity"].to_numpy(), b.frame["equity"].to_numpy(), rtol=1e-12, equal_nan=True)
    assert list(a.frame["position"]) == [int(round(h)) for h in b.frame["held"]]


def test_within_equals_legacy_macd_within_bars():
    sig, cfg = _sig("M", exit={"macd_within_bars": 3})
    spec = copy.deepcopy(ORIGINAL)
    spec["rules"][0]["when"]["all"][0]["within"] = 3
    a = backtest.run(sig, cfg)
    b = blocks.run(sig, cfg, spec)
    np.testing.assert_allclose(a.frame["equity"].to_numpy(), b.frame["equity"].to_numpy(), rtol=1e-12, equal_nan=True)


# ── 手算控制組：半倉 ──────────────────────────────────────────────────
def _frame(close, rsi):
    idx = pd.date_range("2000-01-31", periods=len(close), freq="ME")
    c = np.asarray(close, dtype=float)
    df = pd.DataFrame({"open": c, "high": c, "low": c, "close": c}, index=idx)
    df["ma3"] = 100.0
    df["macd_hist"] = 1.0
    df["rsi"] = np.asarray(rsi, dtype=float)
    df["macd_fading"] = False
    df["rsi_lower_highs"] = False
    df["entry_signal"] = False
    return df


def _cfg(fill="close", bps=0.0):
    return {"execution": {"fill": fill, "fee_bps": bps, "slippage_bps": 0.0}, "start_cash": 1000.0,
            "support_ma": 3, "ma_windows": [3], "ma_labels": {}}


HALF = {"name": "半倉", "rules": [
    {"do": "sell", "to": 0.5, "when": {"is": "rsi_level", "op": ">=", "value": 80}},
    {"do": "buy", "to": 1, "when": {"is": "rsi_level", "op": "<=", "value": 30}},
]}


def test_half_position_by_hand():
    # 收盤成交：第 0 根 RSI 20 → 買滿 @100（10 單位）；第 2 根 RSI 85 → 賣到五成 @200
    # 賣前權益 2000，賣 5 單位得 1000 現金、留 5 單位；第 3 根 @100 → 權益 1000+500=1500
    # 第 4 根 RSI 25 → 買回滿倉 @100：1000 現金買 10 單位 → 15 單位；第 5 根 @120 → 1800
    df = _frame([100, 150, 200, 100, 100, 120], [20, 60, 85, 60, 25, 60])
    r = blocks.run(df, _cfg(), HALF)
    np.testing.assert_allclose(r.frame["equity"].to_numpy(), [1000, 1500, 2000, 1500, 1500, 1800])
    np.testing.assert_allclose(r.frame["held"].to_numpy(), [1, 1, 0.5, 1 / 3, 1, 1])
    assert list(r.fills["side"]) == ["buy", "sell", "buy"]
    assert list(r.fills["rule"]) == [2, 1, 2]


def test_condition_staying_true_does_not_repeat_trades():
    df = _frame([100, 200, 210, 220, 230], [20, 85, 90, 95, 99])
    r = blocks.run(df, _cfg(), HALF)
    assert list(r.fills["side"]) == ["buy", "sell"]


def test_sell_rule_never_buys_and_buy_rule_never_sells():
    # 空手時「賣到五成」不會變成買進五成
    df = _frame([100, 100, 100], [85, 85, 85])
    assert blocks.run(df, _cfg(), HALF).fills.empty


def test_fees_on_partial_trade():
    df = _frame([100, 200], [20, 85])
    r = blocks.run(df, _cfg(bps=100.0), HALF)   # 1%
    # 買：@101 → 1000/101 單位；賣到五成：@198，賣出 (u - 0.5*eq/200) 單位
    u = 1000 / 101
    eq = u * 200
    sell = u - 0.5 * eq / 200
    expect = sell * 198 + (u - sell) * 200
    assert r.frame["equity"].iloc[-1] == pytest.approx(expect)


def test_next_open_fill_waits_one_bar():
    df = _frame([100, 200, 300], [20, 60, 60])
    df["open"] = [90.0, 110.0, 290.0]
    r = blocks.run(df, _cfg(fill="next_open"), HALF)
    assert r.fills.iloc[0]["date"] == df.index[1] and r.fills.iloc[0]["price"] == 110


# ── 積木：離均線 ───────────────────────────────────────────────────────
def test_ma_gap_support_alias_and_threshold():
    df = _frame([100, 159, 160, 161], [50, 50, 50, 50])
    c = {"is": "ma_gap", "ma": "support", "op": ">=", "pct": 60}
    assert list(blocks.evaluate(c, df, _cfg())) == [False, False, True, True]
    c2 = {"is": "ma_gap", "ma": 3, "op": "<=", "pct": 0}
    assert list(blocks.evaluate(c2, df, _cfg())) == [True, False, False, False]


def test_ma_gap_is_false_during_warmup():
    df = _frame([100] * 5, [50] * 5)
    c = {"is": "ma_gap", "ma": 4, "op": "<=", "pct": 10}
    assert list(blocks.evaluate(c, df, _cfg())) == [False, False, False, True, True]


# ── 不偷看未來 ────────────────────────────────────────────────────────
def test_no_lookahead_truncation_keeps_earlier_positions():
    spec = blocks.load_spec("gap60_half")
    sig, cfg = _sig("M")
    full = blocks.run(sig, cfg, spec).frame["held"]
    cut = len(sig) - 40
    daily = synthetic_daily()
    cfg2 = signals.load_config(None)
    signals.resolve_windows(cfg2, "M")
    bars = resample_ohlc(daily, "M").iloc[:cut]
    part = blocks.run(signals.compute(bars, cfg2), cfg2, spec).frame["held"]
    np.testing.assert_allclose(part.to_numpy(), full.iloc[:cut].to_numpy())


# ── 驗證：寫錯要講得出哪裡錯 ──────────────────────────────────────────
@pytest.mark.parametrize("bad, words", [
    ({"rules": []}, "至少一條"),
    ({"rules": [{"do": "hold", "to": 1, "when": {"is": "macd_fade"}}]}, "buy 或 sell"),
    ({"rules": [{"do": "buy", "to": 1.5, "when": {"is": "macd_fade"}}]}, "0～1"),
    ({"rules": [{"do": "buy", "to": 1, "when": {"is": "moon_phase"}}]}, "不認得的積木"),
    ({"rules": [{"do": "buy", "to": 1, "when": {"is": "ma_gap", "ma": 60, "op": ">="}}]}, "缺參數 pct"),
    ({"rules": [{"do": "buy", "to": 1, "when": {"is": "ma_gap", "ma": 60, "op": ">", "pct": 1}}]}, ">= 或 <="),
    ({"rules": [{"do": "buy", "to": 1, "when": {"is": "macd_fade", "bars": 3}}]}, "不認得的參數"),
    ({"rules": [{"do": "buy", "to": 1, "when": {"is": "macd_fade"}, "stop": 1}]}, "不認得的欄位"),
    ({"rules": [{"do": "buy", "to": 1, "when": {"all": []}}]}, "至少一個條件"),
    ({"rules": [{"do": "buy", "to": 1, "when": {"is": "macd_fade", "within": 0}}]}, "within"),
])
def test_validate_rejects_with_readable_message(bad, words):
    with pytest.raises(blocks.RuleError, match=words):
        blocks.validate(bad)


def test_shipped_rule_sheets_are_valid_and_described():
    names = blocks.list_specs()
    assert {"original", "gap60_half"} <= set(names)
    for n in names:
        blocks.load_spec(n)
    lines = blocks.describe(blocks.load_spec("gap60_half"))
    assert "賣到剩 50% 持股" in lines[1] and "+60% 以上" in lines[1]
    assert "全部賣出" in lines[0]


def test_within_extends_condition_n_bars_by_hand():
    df = _frame([100] * 6, [50, 85, 50, 50, 50, 50])
    c = {"is": "rsi_level", "op": ">=", "value": 80, "within": 3}
    assert list(blocks.evaluate(c, df, _cfg())) == [False, True, True, True, False, False]
    c1 = {"is": "rsi_level", "op": ">=", "value": 80}
    assert list(blocks.evaluate(c1, df, _cfg())) == [False, True, False, False, False, False]
