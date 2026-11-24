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
