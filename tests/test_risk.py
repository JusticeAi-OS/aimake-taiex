import numpy as np
import pandas as pd
import pytest

from aimake_taiex import risk


def _idx(n):
    try:
        return pd.date_range("2000-01-31", periods=n, freq="ME")
    except ValueError:
        return pd.date_range("2000-01-31", periods=n, freq="M")


def test_episodes_counts_contiguous_runs():
    s = pd.Series([False, True, True, False, True, False, False, True])
    assert risk.episodes(s) == 3
    assert risk.episodes(pd.Series([True, True])) == 1
    assert risk.episodes(pd.Series([False, False])) == 0


def test_study_hand_checked_values():
    # 12 根：前 5 根 100，第 6 根跌到 80（低點 70），之後 90,100,110,120,130,140
    close = np.array([100, 100, 100, 100, 100, 80, 90, 100, 110, 120, 130, 140], dtype=float)
    low = close.copy(); low[5] = 70
    bars = pd.DataFrame({"open": close, "high": close, "low": low, "close": close}, index=_idx(12))
    res = risk.study(bars, support=5, horizons=(1, 3), dd_window=3)
    # ma5 自第 5 根（idx4）起有值；條件成立：idx4(100<=100)、idx5(80<=96)、idx6(90<=94)、idx7(100<=... ma=94) 否
    rows = res["rows"]
    assert list(rows["date"]) == ["2000-05-31", "2000-06-30", "2000-07-31"]
    assert res["episodes"] == 1 and res["n_months"] == 3
    r5 = rows.iloc[1]  # 買在 80
    assert r5["fwd1_pct"] == pytest.approx(12.5) and r5["fwd3_pct"] == pytest.approx(37.5)
    assert r5["max_dd_pct"] == pytest.approx(0.0)       # 之後 3 根最低 90 > 80 → 不再跌；用 low 但 low[6..8]=close
    assert r5["recover_bars"] == 1
    r4 = rows.iloc[0]  # 買在 100（idx4）：下一根低點 70 → -30%
    assert r4["max_dd_pct"] == pytest.approx(-30.0) and r4["recover_bars"] == 3
    # 尾端算不出來的要是 NaN，不是 0
    bars2 = bars.copy(); res2 = risk.study(bars2, support=5, horizons=(10,))
    assert np.isnan(res2["rows"]["fwd10_pct"]).all()
    assert res2["summary"]["conditional"]["fwd10"]["n"] == 0


def test_markdown_states_episodes_and_unknowns():
    close = np.linspace(100, 50, 30)
    bars = pd.DataFrame({"open": close, "high": close, "low": close, "close": close}, index=_idx(30))
    res = risk.study(bars, support=5, horizons=(12,))
    md = risk.to_markdown(res, "月", "資料 x", "5年線")
    assert "只有 1 次事件" in md and "—" in md and "不告訴你「下次會怎樣」" in md
