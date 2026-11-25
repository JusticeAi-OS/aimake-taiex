import pandas as pd
import pytest

from aimake_taiex import data


def test_roc_date():
    assert data.roc_to_date("88/01/05").isoformat() == "1999-01-05"
    assert data.roc_to_date("113/1/5").isoformat() == "2024-01-05"


def test_parse_twse_json_by_field_name_not_position():
    j = {"stat": "OK", "fields": ["日期", "收盤指數", "開盤指數", "最高指數", "最低指數"],
         "data": [["88/01/05", "6,310.41", "6,300.00", "6,350.10", "6,280.55"],
                  ["88/01/06", "6,400.00", "6,320.00", "6,410.00", "6,300.00"]]}
    df = data.parse_twse_json(j)
    assert list(df.index) == [pd.Timestamp("1999-01-05"), pd.Timestamp("1999-01-06")]
    assert df.iloc[0]["close"] == 6310.41 and df.iloc[0]["open"] == 6300.0 and df.iloc[0]["low"] == 6280.55


def test_parse_twse_json_empty_month_is_empty_not_error():
    assert data.parse_twse_json({"stat": "很抱歉，沒有符合條件的資料!"}).empty
    assert data.parse_twse_json({"stat": "OK", "fields": [], "data": []}).empty


def test_parse_csv_chinese_headers_and_commas():
    text = "日期,開盤指數,最高指數,最低指數,收盤指數\n2024/01/02,\"17,800.1\",\"17,900\",\"17,700\",\"17,850.5\"\n2024/01/03,17851,17900,17800,17820\n"
    df = data.parse_csv_text(text)
    assert len(df) == 2 and df.iloc[0]["close"] == 17850.5 and df.iloc[0]["high"] == 17900.0


def test_parse_csv_close_only_google_sheets_style():
    text = "Date,Close\n1/2/2024 16:00:00,17850.5\n1/3/2024 16:00:00,17820\n"
    df = data.parse_csv_text(text)
    assert list(df.columns) == ["close"] and df.index[0] == pd.Timestamp("2024-01-02 16:00")


def test_parse_csv_missing_columns_raises():
    with pytest.raises(ValueError):
        data.parse_csv_text("a,b\n1,2\n")


def test_merge_and_cache_roundtrip(tmp_path):
    old = data.parse_csv_text("date,close\n2024-01-02,100\n2024-01-03,101\n"); old["source"] = "x"
    new = data.parse_csv_text("date,close\n2024-01-03,999\n2024-01-04,102\n"); new["source"] = "y"
    m = data.merge(old, new)
    assert len(m) == 3 and m.loc["2024-01-03", "close"] == 999
    p = data.save_cache(m, tmp_path / "c.csv")
    back = data.load_cache(p)
    assert len(back) == 3 and "只有收盤" in data.coverage(back)


def test_parse_csv_googlefinance_chinese_ampm_time():
    text = "Date,Open,High,Low,Close,Volume\n2008/10/2 下午 1:30:00,5764.01,5840.09,5656.54,5703.72,0\n2008/10/3 下午 1:30:00,5703.72,5814.31,5558.35,5742.23,0\n"
    df = data.parse_csv_text(text)
    assert list(df.index) == [pd.Timestamp("2008-10-02"), pd.Timestamp("2008-10-03")]
    assert df.iloc[1]["low"] == 5558.35


# ── 證交所 1999 前的 FMTQIK（每日市場成交資訊，只有收盤）────────────────
# 控制組取自真回應（2026-11-26 抓，date=19900101）；欄位順序與字串格式照抄，含前置空白與千分位。
_FMTQIK_199001 = {"stat": "OK", "title": "79年01月市場成交資訊",
                  "fields": ["日期", "成交股數", "成交金額", "成交筆數", "發行量加權股價指數", "漲跌點數"],
                  "data": [[" 79/01/04", "1,134,514,582", "121,774,345,167", "351,190", "9,853.15", "0.00"],
                           [" 79/01/05", "1,248,394,785", "128,358,011,368", "398,264", "9,862.42", "9.27"],
                           [" 79/01/31", "1,065,220,637", "138,658,018,554", "358,173", "12,054.35", "107.34"]]}


def test_parse_twse_fmtqik_close_only_real_sample():
    df = data.parse_twse_fmtqik_json(_FMTQIK_199001)
    assert list(df.index) == [pd.Timestamp("1990-01-04"), pd.Timestamp("1990-01-05"), pd.Timestamp("1990-01-31")]
    assert df.iloc[0]["close"] == 9853.15 and df.iloc[-1]["close"] == 12054.35
    assert list(df.columns) == ["open", "high", "low", "close"]
    assert df[["open", "high", "low"]].isna().all().all()   # 該端點沒有開高低，就是 NaN，不拿收盤假裝


def test_parse_twse_any_routes_by_fields():
    assert data.parse_twse_any(_FMTQIK_199001)["open"].isna().all()
    j = {"stat": "OK", "fields": ["日期", "開盤指數", "最高指數", "最低指數", "收盤指數"],
         "data": [[" 88/01/05", "6,310.41", "6,310.41", "6,111.64", "6,152.43"]]}
    assert data.parse_twse_any(j).iloc[0]["low"] == 6111.64
    out_of_range = {"stat": "查詢日期小於79年1月4日，請重新查詢!"}
    assert data.parse_twse_any(out_of_range).empty


def test_twse_month_url_switches_endpoint_at_1999():
    from datetime import date
    assert "FMTQIK" in data.twse_month_url(date(1998, 12, 1))
    assert "MI_5MINS_HIST" in data.twse_month_url(date(1999, 1, 1))
    assert data.TWSE_START == date(1990, 1, 1)


def test_coverage_reports_partial_close_only_span():
    a = data.parse_twse_fmtqik_json(_FMTQIK_199001)
    b = data.parse_csv_text("date,open,high,low,close\n1999-01-05,6310.41,6310.41,6111.64,6152.43\n")
    m = data.merge(a, b)
    s = data.coverage(m)
    assert "1990-01-31 以前 3 日只有收盤" in s and "之後開高低收俱全" in s
    assert "開高低收俱全" in data.coverage(b) and "以前" not in data.coverage(b)
