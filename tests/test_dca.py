"""定期定額引擎：手算控制組＋證交所真回應取樣。

控制組刻意小到能在紙上算：三個月、一次配息、一次一拆四分割。
"""
import math
from datetime import date

import pandas as pd
import pytest

from aimake_taiex import dca, etf_data


def _px(rows):
    df = pd.DataFrame(rows, columns=["date", "open", "close"]).set_index("date")
    df.index = pd.to_datetime(df.index)
    return df


# 2024-01-08(一) 買；2024-02-06 買；2024-02-20 除息每股 2 元；2024-03-04 分割一拆四；2024-03-06 買；估值 2024-03-08
PX = _px([
    ("2024-01-08", 100, 100.0), ("2024-01-09", 101, 101.0),
    ("2024-02-06", 120, 120.0), ("2024-02-20", 110, 110.0),
    ("2024-03-01", 115, 116.0), ("2024-03-04", 29, 29.0), ("2024-03-06", 30, 30.0), ("2024-03-08", 31, 31.0),
])
DIV = pd.DataFrame({"cash": [2.0]}, index=pd.to_datetime(["2024-02-20"]))
SPL = [(pd.Timestamp("2024-03-04"), 4.0)]


def test_hand_computed_whole_shares_reinvest():
    p = dca.DcaParams(amount=10000, day=6, start="2024-01", fee_rate=0.001425, fee_discount=1.0, min_fee=1)
    r = dca.run(PX, DIV, SPL, p)
    b = r.buys
    # 1 月：6 號是週六 → 順延 1/8，價 100：買 99 股（99×100=9900、費 floor(14.1075)=14、共 9914；100 股要 10014 超過）
    assert list(b.index) == list(pd.to_datetime(["2024-01-08", "2024-02-06", "2024-03-06"]))
    assert b.iloc[0]["shares"] == 99 and b.iloc[0]["fee"] == 14
    carry1 = 10000 - 9900 - 14                                   # 86
    # 2 月：預算 10086，價 120：83 股＝9960、費 floor(14.193)=14 → 9974；84 股＝10080+14＝10094 超過
    assert b.iloc[1]["shares"] == 83 and b.iloc[1]["fee"] == 14
    carry2 = 10000 + carry1 - 9960 - 14                          # 112
    # 2/20 除息：持股 182 × 2 ＝ 364 入帳，併入下次扣款
    assert r.dividends.iloc[0]["cash"] == pytest.approx(364)
    # 3/4 分割：182 → 728 股
    # 3 月：預算 10000+112+364＝10476，價 30：347 股＝10410、費 floor(14.834)=14 → 10424；348 股＝10440+14＝10454 也買得起
    #       349 股＝10470+14＝10484 超過 → 348 股
    assert b.iloc[2]["shares"] == 348 and b.iloc[2]["fee"] == 14
    carry3 = 10476 - 10440 - 14                                  # 22
    m = r.metrics
    assert m["shares"] == 728 + 348
    assert m["invested"] == 30000
    assert m["final_value"] == pytest.approx((728 + 348) * 31 + carry3)
    assert m["n_dividends"] == 1 and m["dividends_total"] == pytest.approx(364)


def test_no_reinvest_keeps_dividend_cash():
    p = dca.DcaParams(amount=10000, day=6, start="2024-01", reinvest=False)
    r = dca.run(PX, DIV, SPL, p)
    # 3 月只用 10000+112＝10112 買：337 股＝10110+14 超過 → 336 股＝10080+14＝10094
    assert r.buys.iloc[2]["shares"] == 336
    assert r.metrics["cash_left"] == pytest.approx(364 + (10112 - 10094))


def test_split_multiplies_shares_not_price():
    p = dca.DcaParams(amount=10000, day=6, start="2024-01", end="2024-03-04")
    r = dca.run(PX, DIV, SPL, p)
    assert r.metrics["shares"] == 182 * 4          # 分割後股數乘 4，價格用原始 29


def test_xirr_known_values():
    t0 = pd.Timestamp("2020-01-01")
    assert dca.xirr([(t0, -100), (t0 + pd.Timedelta(days=365), 110)]) == pytest.approx(0.10, abs=1e-6)
    # 兩筆 100、一年後與兩年後；期末 230.0 → r 滿足 100(1+r)^2 + 100(1+r) = 230
    r = dca.xirr([(t0, -100), (t0 + pd.Timedelta(days=365), -100), (t0 + pd.Timedelta(days=730), 230)])
    assert 100 * (1 + r) ** 2 + 100 * (1 + r) == pytest.approx(230, abs=1e-4)


def test_simple_annual_understates_dca():
    """定期定額穩定上漲時，簡單年化一定低於 XIRR（後投入的錢被當成在場整段）。"""
    idx = pd.bdate_range("2015-01-01", "2020-12-31")
    close = 100 * (1.10 ** ((idx - idx[0]).days / 365.0))
    px = pd.DataFrame({"open": close, "close": close}, index=idx)
    r = dca.run(px, None, [], dca.DcaParams(amount=10000, day=6, start="2015-01", fractional=True, fee_rate=0, min_fee=0))
    assert r.metrics["xirr"] == pytest.approx(0.10, abs=0.002)
    assert r.metrics["simple_annual"] < r.metrics["xirr"] - 0.03


def test_shares_mode_pays_with_dividends_first():
    p = dca.DcaParams(amount=None, shares=10, day=6, start="2024-01", fee_rate=0, min_fee=0)
    r = dca.run(PX, DIV, SPL, p)
    # 3 月買 10 股 × 30 ＝ 300；配息 20 股 × 2 ＝ 40 先抵 → 實際扣款 260
    assert r.buys.iloc[2]["deposit"] == pytest.approx(300 - 40)


def test_start_before_data_refuses():
    with pytest.raises(ValueError, match="涵蓋不到"):
        dca.run(PX, DIV, SPL, dca.DcaParams(start="2023-06"))


def test_params_validation():
    with pytest.raises(ValueError):
        dca.DcaParams(amount=1000, shares=1).validate()
    with pytest.raises(ValueError):
        dca.DcaParams(day=31).validate()


# ── 證交所真回應取樣（2026-11-28 抓）────────────────────────────────────
_STOCK_DAY_0050_202506 = {
    "stat": "OK",
    "fields": ["日期", "成交股數", "成交金額", "開盤價", "最高價", "最低價", "收盤價", "漲跌價差", "成交筆數", "註記"],
    "data": [["114/06/03", "7,697,062", "1,367,269,242", "177.50", "178.80", "177.00", "177.15", "+1.25", "17,315", ""],
             ["114/06/10", "7,697,062", "1,367,269,242", "184.90", "189.00", "184.90", "188.65", "+4.95", "17,315", ""],
             ["114/06/18", "173,652,638", "8,194,338,293", "47.50", "47.55", "47.02", "47.57", "+0.00", "151,016", ""],
             ["114/06/19", "173,652,638", "8,194,338,293", "47.50", "47.55", "47.02", "47.10", "-0.47", "151,016", ""]],
}

_TWT49U = {
    "stat": "OK",
    "fields": ["資料日期", "股票代號", "股票名稱", "除權息前收盤價", "除權息參考價", "權值+息值", "權/息", "漲停價格",
               "跌停價格", "開盤競價基準", "減除股利參考價", "詳細資料", "最近一次申報資料 季別/日期",
               "最近一次申報每股 (單位)淨值", "最近一次申報每股 (單位)盈餘"],
    "data": [["94年05月19日", "0050", "元大台灣50", "46.69", "44.84", "1.850000", "息", "47.97", "41.71", "44.84", "44.84",
              "0050,20050519", "", "92.72", "N/A"],
             ["101年11月01日", "006208", "富邦台50", "30.43", "28.58", "1.844000", "息", "30.58", "26.58", "28.58", "28.58",
              "006208,20121101", "", "208.61", "N/A"],
             ["101年07月20日", "2330", "台積電", "80.0", "77.0", "3.000000", "息", "", "", "", "", "", "", "", ""]],
}


def test_parse_stock_day_real_sample():
    df = etf_data.parse_stock_day(_STOCK_DAY_0050_202506)
    assert df.index[0] == pd.Timestamp("2025-06-03") and df.iloc[0]["close"] == 177.15
    assert df.iloc[0]["volume"] == 7697062


def test_parse_ex_right_filters_code_and_parses_cn_date():
    d = etf_data.parse_ex_right(_TWT49U, "0050")
    assert list(d.index) == [pd.Timestamp("2005-05-19")] and d.iloc[0]["cash"] == 1.85
    d2 = etf_data.parse_ex_right(_TWT49U, "006208")
    assert d2.iloc[0]["cash"] == 1.844 and d2.index[0] == pd.Timestamp("2012-11-01")


def test_parse_ex_right_refuses_stock_dividend():
    j = {**_TWT49U, "data": [["99年08月01日", "9999", "X", "10", "9", "1.0", "權息", "", "", "", "", "", "", "", ""]]}
    with pytest.raises(ValueError, match="只處理純現金息"):
        etf_data.parse_ex_right(j, "9999")


def test_registered_split_passes_and_unregistered_jump_raises():
    df = etf_data.parse_stock_day(_STOCK_DAY_0050_202506)
    etf_data.check_unregistered_jumps("0050", df)           # 06-18 有登記，188.65 → 47.57 比 0.252 ≈ 1/4
    with pytest.raises(ValueError, match="沒登記"):
        etf_data.check_unregistered_jumps("006208", df)      # 同樣的跳空，換個沒登記的代號就要報錯


def test_max_drawdown_ignores_new_deposits():
    """價格先漲後跌 50% 再回來：扣掉新存的錢後，帳戶最大回落要接近 -50%，不能被每月新存的錢稀釋。"""
    idx = pd.bdate_range("2020-01-01", "2022-12-31")
    n = len(idx)
    import numpy as np
    close = np.concatenate([np.full(n // 3, 100.0), np.full(n // 3, 50.0), np.full(n - 2 * (n // 3), 100.0)])
    px = pd.DataFrame({"open": close, "close": close}, index=idx)
    r = dca.run(px, None, [], dca.DcaParams(amount=10000, day=6, start="2020-01", fractional=True, fee_rate=0, min_fee=0))
    assert r.metrics["max_dd"] == pytest.approx(-0.5, abs=1e-9)
    assert r.metrics["max_dd_recovered"] is not None


def test_max_drawdown_slow_decline_not_masked_by_deposits():
    """價格兩年從 100 慢慢跌到 60：帳戶回落應接近 -40%。若把新存的錢當成報酬，回落會被稀釋到很淺。"""
    import numpy as np
    idx = pd.bdate_range("2020-01-01", "2021-12-31")
    close = np.linspace(100.0, 60.0, len(idx))
    px = pd.DataFrame({"open": close, "close": close}, index=idx)
    r = dca.run(px, None, [], dca.DcaParams(amount=10000, day=6, start="2020-01", fractional=True, fee_rate=0, min_fee=0))
    assert r.metrics["max_dd"] == pytest.approx(-0.4, abs=0.01)
    assert r.metrics["max_dd_recovered"] is None


def test_div_window_start_full_then_incremental():
    from aimake_taiex import etf_data as ed
    assert ed.div_window_start(None) == ed.DIV_START
    old = pd.DataFrame({"cash": [1.0, 2.0]}, index=pd.to_datetime(["2007-07-01", "2026-07-20"]))
    assert ed.div_window_start(old) == date(2025, 1, 1)


def test_merge_div_keeps_old_outside_window_and_replaces_inside():
    from aimake_taiex import etf_data as ed
    old = pd.DataFrame({"cash": [1.0, 2.0, 3.0]}, index=pd.to_datetime(["2010-07-01", "2025-07-20", "2026-01-20"]))
    new = pd.DataFrame({"cash": [2.5, 4.0]}, index=pd.to_datetime(["2025-07-20", "2026-07-20"]))
    m = ed.merge_div(old, new, date(2025, 1, 1))
    assert list(m.index.strftime("%Y-%m-%d")) == ["2010-07-01", "2025-07-20", "2026-07-20"]
    assert list(m["cash"]) == [1.0, 2.5, 4.0]   # 窗口內以新抓為準；新抓沒有的 2026-01-20 視為撤銷


def test_fetch_div_failure_leaves_cache_untouched(tmp_path, monkeypatch):
    from aimake_taiex import etf_data as ed
    daily = pd.DataFrame({"open": [10.0], "high": [10.0], "low": [10.0], "close": [10.0], "volume": [1.0],
                          "source": ["twse"]}, index=pd.DatetimeIndex(["2026-11-03"], name="date"))
    div = pd.DataFrame({"cash": [1.0], "close_before": [10.0], "ref_price": [9.0], "source": ["twse"]},
                       index=pd.DatetimeIndex(["2026-07-20"], name="date"))
    pdaily, pdiv = ed.paths("0050", tmp_path)
    daily.to_csv(pdaily); div.to_csv(pdiv)
    before = (pdaily.read_bytes(), pdiv.read_bytes())
    calls = []

    def fake(url, via="urllib", timeout=30):
        calls.append((url, timeout))
        if "TWT49U" in url:
            raise TimeoutError("The read operation timed out")
        return {"stat": "OK", "fields": ["日期", "成交股數", "成交金額", "開盤價", "最高價", "最低價", "收盤價"],
                "data": [["115/11/04", "1", "1", "10", "10", "10", "10"]]}
    monkeypatch.setattr(ed, "_fetch_json", fake)
    with pytest.raises(SystemExit, match="快取不動"):
        ed.fetch("0050", root=tmp_path, pause=0, log=lambda *_: None, until=date(2026, 12, 1))
    assert (pdaily.read_bytes(), pdiv.read_bytes()) == before
    tw = [c for c in calls if "TWT49U" in c[0]][0]
    assert "startDate=20250101" in tw[0] and tw[1] == ed.DIV_TIMEOUT
