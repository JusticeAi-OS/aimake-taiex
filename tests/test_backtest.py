import numpy as np
import pandas as pd
import pytest

from aimake_taiex import backtest as bt


def _idx(n):
    try:
        return pd.date_range("2000-01-31", periods=n, freq="ME")
    except ValueError:
        return pd.date_range("2000-01-31", periods=n, freq="M")


def _sig(n=8, entry_at=(1,), exit_at=(4,)):
    idx = _idx(n)
    close = np.array([100, 100, 110, 120, 130, 125, 120, 115], dtype=float)[:n]
    df = pd.DataFrame({"open": close, "high": close, "low": close, "close": close}, index=idx)
    df["ma60"] = 90.0
    df["macd_hist"] = 1.0
    df["rsi"] = 50.0
    df["macd_fading"] = False
    df["rsi_lower_highs"] = False
    df["entry_signal"] = [i in entry_at for i in range(n)]
    df["exit_signal"] = [i in exit_at for i in range(n)]
    return df


def _cfg(**ex):
    e = {"fill": "next_open", "fee_bps": 0.0, "slippage_bps": 0.0}
    e.update(ex)
    return {"execution": e, "start_cash": 1000.0, "entry": {"initial_position": "flat"}, "ma_windows": [60], "support_ma": 60}


def test_next_open_fill_buys_bar_after_signal_and_sells_bar_after_exit():
    res = bt.run(_sig(), _cfg())
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.entry_date == _idx(8)[2] and t.entry_price == 110
    assert t.exit_date == _idx(8)[5] and t.exit_price == 125
    assert t.ret == pytest.approx(125 / 110 - 1)
    assert list(res.frame["position"]) == [0, 0, 1, 1, 1, 0, 0, 0]
    assert res.frame["equity"].iloc[-1] == pytest.approx(1000 * 125 / 110)
    assert res.metrics["trades_closed"] == 1 and res.metrics["win_rate_pct"] == 100.0


def test_close_fill_is_same_bar():
    res = bt.run(_sig(), _cfg(fill="close"))
    t = res.trades[0]
    assert t.entry_price == 100 and t.exit_price == 130


def test_fees_reduce_return_symmetrically():
    r0 = bt.run(_sig(), _cfg()).trades[0].ret
    r1 = bt.run(_sig(), _cfg(fee_bps=50)).trades[0].ret
    assert r1 < r0
    assert r1 == pytest.approx((125 * (1 - 0.005)) / (110 * (1 + 0.005)) - 1)


def test_open_position_reported_not_closed():
    res = bt.run(_sig(exit_at=()), _cfg())
    assert res.metrics["trades_open"] == 1 and res.metrics["trades_closed"] == 0
    assert res.trades[0].exit_date is None


def test_warmup_nan_blocks_trading_and_benchmark_starts_same_bar():
    s = _sig()
    s.loc[s.index[:3], "ma60"] = np.nan
    res = bt.run(s, _cfg())
    assert res.metrics["tradable_from"] == str(s.index[3].date())
    assert res.frame["benchmark_equity"].iloc[2] != res.frame["benchmark_equity"].iloc[2]  # NaN
    assert res.frame["benchmark_equity"].iloc[3] == 1000.0


def test_all_nan_raises():
    s = _sig()
    s["ma60"] = np.nan
    with pytest.raises(ValueError):
        bt.run(s, _cfg())


def test_display_only_long_ma_nan_does_not_block_trading():
    s = _sig()
    s["ma240"] = np.nan  # 只拿來看的 20 年線整欄算不出來
    cfg = _cfg(); cfg["ma_windows"] = [60, 240]
    res = bt.run(s, cfg)
    assert res.metrics["trades_closed"] == 1


def test_bar_is_complete_month_and_week():
    from aimake_taiex.report import bar_is_complete
    import pandas as pd
    assert bar_is_complete(pd.Timestamp("2026-10-30"), "M", today=pd.Timestamp("2026-11-24"))
    assert not bar_is_complete(pd.Timestamp("2026-11-24"), "M", today=pd.Timestamp("2026-11-24"))
    assert not bar_is_complete(pd.Timestamp("2026-11-24"), "M", today=pd.Timestamp("2026-11-30"))
    assert bar_is_complete(pd.Timestamp("2026-11-24"), "M", today=pd.Timestamp("2026-12-01"))
    assert bar_is_complete(pd.Timestamp("2026-11-20"), "W", today=pd.Timestamp("2026-11-24"))   # 上週五
    assert not bar_is_complete(pd.Timestamp("2026-11-24"), "W", today=pd.Timestamp("2026-11-25"))  # 本週二，週五未到


def test_cli_parser_builds_under_strict_argparse():
    """Python 3.14 的 argparse 在 add_argument 時就檢查 help 字串的 %；裸 % 會讓整支 CLI 起不來。"""
    from aimake_taiex.cli import build_parser
    p = build_parser()
    assert p.parse_args(["risk", "--tol", "1"]).tol == "1"
