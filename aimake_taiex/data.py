"""資料層：抓台灣加權指數日資料、快取成 CSV、支援匯入自己的 CSV。

來源優先序（--source 可指定）：
  twse   證交所官方，逐月 JSON、一個月一請求、禮貌性間隔（預設 3 秒）：
           1999-01-05 起 「發行量加權股價指數歷史資料」MI_5MINS_HIST，開高低收俱全；
           1990-01-04 ～ 1998-12 「每日市場成交資訊」FMTQIK，**只有收盤**（該端點沒有開高低）。
         首次全抓約 440 請求（約 25 分鐘）；之後增量只補最後快取月之後的。
         1990-01-04 之前證交所網站沒有日資料（兩支端點都回「查詢日期小於…」）。
  stooq  stooq.com 單一 CSV（^twii），一次到位、OHLC 俱全，第三方。
  yahoo  Yahoo Finance chart API（^TWII），第三方；歷史約自 1997-07。
  csv    匯入你自己的檔（例如 Google Sheets 用 GOOGLEFINANCE 匯出），
         欄名自動辨識（date/日期、close/收盤…）。

快取：data/taiex_daily.csv（欄位 date,open,high,low,close,source）。
覆蓋率誠實原則：每份輸出都會印「資料自 X 到 Y、N 個交易日、來源」——
均線要 60／120／240 個月，資料不夠長時對應欄位就是 NaN，不補。
"""
from __future__ import annotations

import csv
import io
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

UA = "aimake-taiex/0.1 (+https://github.com/ ; open-source backtester)"
CACHE = Path("data") / "taiex_daily.csv"
TWSE_START = date(1990, 1, 1)        # FMTQIK 最早一天＝1990-01-04（79/01/04）；再往前兩支端點都回「查詢日期小於…」
TWSE_OHLC_START = date(1999, 1, 1)   # MI_5MINS_HIST 最早一天＝1999-01-05；之前只能用 FMTQIK 的收盤


def _get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def roc_to_date(s: str) -> date:
    """'88/01/05' 或 '113/1/5' → date。證交所 JSON 用民國年。"""
    y, m, d = [int(x) for x in s.strip().split("/")]
    return date(y + 1911, m, d)


def _num(s: str) -> float:
    s = str(s).replace(",", "").strip()
    if s in ("", "--", "-"):
        return float("nan")
    return float(s)


# ── TWSE ───────────────────────────────────────────────────────────────
def twse_month_url(d: date) -> str:
    """該月該用哪支端點：1999-01 起 MI_5MINS_HIST（開高低收）；之前 FMTQIK（只有收盤）。"""
    ep = "TAIEX/MI_5MINS_HIST" if d >= TWSE_OHLC_START else "afterTrading/FMTQIK"
    return ("https://www.twse.com.tw/rwd/zh/" + ep + "?"
            + urllib.parse.urlencode({"date": d.strftime("%Y%m01"), "response": "json"}))


def fetch_twse_month(d: date, pause: float = 3.0) -> pd.DataFrame:
    """抓某月的加權指數日 K。回傳可能為空（該月無資料／查詢範圍外）。
    1999-01 前走 FMTQIK，只有 close 欄（open/high/low 為 NaN）。"""
    raw = _get(twse_month_url(d))
    time.sleep(pause)
    return parse_twse_any(json.loads(raw.decode("utf-8")))


def parse_twse_any(j: dict) -> pd.DataFrame:
    """依 fields 判斷是哪支端點的回應：有「開盤」欄走 MI_5MINS_HIST，否則走 FMTQIK。"""
    fields = j.get("fields") or []
    if any("開盤" in f for f in fields):
        return parse_twse_json(j)
    return parse_twse_fmtqik_json(j)


def parse_twse_fmtqik_json(j: dict) -> pd.DataFrame:
    """證交所 FMTQIK「每日市場成交資訊」→ 只有收盤的日 K（open/high/low＝NaN）。
    fields 長這樣：日期／成交股數／成交金額／成交筆數／發行量加權股價指數／漲跌點數。
    stat≠OK 或無 data ＝ 空表（不是錯誤）。"""
    if j.get("stat") != "OK" or not j.get("data"):
        return pd.DataFrame(columns=["open", "high", "low", "close"])
    fields = j.get("fields", [])
    def col(name_part: str) -> int:
        for i, f in enumerate(fields):
            if name_part in f:
                return i
        raise KeyError(f"TWSE FMTQIK fields 沒有 {name_part!r}: {fields}")
    di, ci = col("日期"), col("加權股價指數")
    rows = [{"date": roc_to_date(r[di]), "close": _num(r[ci])} for r in j["data"]]
    df = pd.DataFrame(rows).set_index("date")
    df.index = pd.to_datetime(df.index)
    for c in ("open", "high", "low"):
        df[c] = float("nan")
    return df[["open", "high", "low", "close"]]


def parse_twse_json(j: dict) -> pd.DataFrame:
    """證交所 MI_5MINS_HIST 回應 → 日 K。stat≠OK 或無 data ＝ 空表（不是錯誤）。"""
    if j.get("stat") != "OK" or not j.get("data"):
        return pd.DataFrame(columns=["open", "high", "low", "close"])
    fields = j.get("fields", [])
    # 欄位依名稱對，不依位置猜（證交所改過欄位順序）
    def col(name_part: str) -> int:
        for i, f in enumerate(fields):
            if name_part in f:
                return i
        raise KeyError(f"TWSE fields 沒有 {name_part!r}: {fields}")
    ci = {"date": col("日期"), "open": col("開盤"), "high": col("最高"), "low": col("最低"), "close": col("收盤")}
    rows = []
    for r in j["data"]:
        rows.append({"date": roc_to_date(r[ci["date"]]), "open": _num(r[ci["open"]]), "high": _num(r[ci["high"]]),
                     "low": _num(r[ci["low"]]), "close": _num(r[ci["close"]])})
    df = pd.DataFrame(rows).set_index("date")
    df.index = pd.to_datetime(df.index)
    return df


def fetch_twse(since: date | None = None, until: date | None = None, pause: float = 3.0, log=print) -> pd.DataFrame:
    since = since or TWSE_START
    until = until or date.today()
    cur = date(since.year, since.month, 1)
    parts = []
    empty_streak = 0
    while cur <= until:
        try:
            m = fetch_twse_month(cur, pause=pause)
        except Exception as e:  # 一個月失敗不吞：印出來、記下、繼續（最後報缺月）
            log(f"  ! {cur:%Y-%m} 失敗：{e}")
            m = pd.DataFrame()
        if m.empty:
            empty_streak += 1
            log(f"  - {cur:%Y-%m} 無資料")
        else:
            empty_streak = 0
            parts.append(m)
            log(f"  + {cur:%Y-%m} {len(m)} 日")
        cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
    if not parts:
        return pd.DataFrame(columns=["open", "high", "low", "close"])
    if empty_streak:
        log(f"  ⚠ 最後 {empty_streak} 個月回空（本月尚未開盤屬正常；否則檢查網路或證交所格式）")
    df = pd.concat(parts).sort_index()
    df["source"] = "twse"
    return df


# ── stooq ──────────────────────────────────────────────────────────────
def fetch_stooq(symbol: str = "^twii") -> pd.DataFrame:
    url = "https://stooq.com/q/d/l/?" + urllib.parse.urlencode({"s": symbol, "i": "d"})
    raw = _get(url).decode("utf-8", errors="replace")
    df = parse_csv_text(raw)
    df["source"] = "stooq"
    return df


# ── yahoo ──────────────────────────────────────────────────────────────
def fetch_yahoo(symbol: str = "^TWII") -> pd.DataFrame:
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(symbol)
           + "?" + urllib.parse.urlencode({"period1": 0, "period2": int(time.time()), "interval": "1d"}))
    j = json.loads(_get(url).decode("utf-8"))
    res = j["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({"open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"]},
                      index=pd.to_datetime(ts, unit="s").normalize())
    df.index.name = "date"
    df = df.dropna(subset=["close"])
    df["source"] = "yahoo"
    return df


# ── CSV 匯入（自己的檔、Google Sheets 匯出等）──────────────────────────
_ALIASES = {
    "date": ["date", "日期", "time", "datetime", "交易日"],
    "open": ["open", "開盤", "開盤指數", "開盤價"],
    "high": ["high", "最高", "最高指數", "最高價"],
    "low": ["low", "最低", "最低指數", "最低價"],
    "close": ["close", "收盤", "收盤指數", "收盤價", "adj close", "price", "指數"],
}


def parse_csv_text(text: str) -> pd.DataFrame:
    raw = pd.read_csv(io.StringIO(text))
    cols = {c: c.strip().lower() for c in raw.columns}
    found: dict[str, str] = {}
    for std, names in _ALIASES.items():
        for c, lc in cols.items():
            if lc in names or c.strip() in names:
                found[std] = c
                break
    if "date" not in found or "close" not in found:
        raise ValueError(f"CSV 認不出 date／close 欄位，現有欄位：{list(raw.columns)}")
    # Google Sheets GOOGLEFINANCE 匯出的日期長這樣：「2008/10/2 下午 1:30:00」——先把日期部分切出來
    dstr = raw[found["date"]].astype(str).str.strip().str.extract(r"^(\d{4}[/-]\d{1,2}[/-]\d{1,2})", expand=False)
    dstr = dstr.fillna(raw[found["date"]].astype(str).str.strip())
    out = pd.DataFrame(index=pd.to_datetime(dstr, errors="coerce"))
    out.index.name = "date"
    for std in ("open", "high", "low", "close"):
        if std in found:
            out[std] = pd.to_numeric(raw[found[std]].astype(str).str.replace(",", ""), errors="coerce").to_numpy()
    out = out[~out.index.isna()].dropna(subset=["close"]).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out


def import_csv(path: str | Path) -> pd.DataFrame:
    df = parse_csv_text(Path(path).read_text(encoding="utf-8-sig"))
    df["source"] = f"csv:{Path(path).name}"
    return df


# ── 快取 ───────────────────────────────────────────────────────────────
def load_cache(path: Path = CACHE) -> pd.DataFrame | None:
    if not Path(path).exists():
        return None
    df = pd.read_csv(path, parse_dates=["date"], index_col="date").sort_index()
    return df


def save_cache(df: pd.DataFrame, path: Path = CACHE) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df.to_csv(path, index_label="date", float_format="%.2f")
    return path


def merge(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    if old is None or old.empty:
        return new.sort_index()
    both = pd.concat([old, new])
    both = both[~both.index.duplicated(keep="last")].sort_index()
    return both


def coverage(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "資料：空"
    src = ",".join(sorted(set(str(s) for s in df.get("source", pd.Series(["?"])).dropna().unique())))
    if {"open", "high", "low"} <= set(df.columns):
        n_close_only = int(df["low"].isna().sum())
    else:
        n_close_only = len(df)
    if n_close_only == 0:
        ohlc = "開高低收俱全"
    elif n_close_only == len(df):
        ohlc = "只有收盤（觸線判定用收盤代低點）"
    else:
        last = df.index[df["low"].isna()].max()
        ohlc = f"{last:%Y-%m-%d} 以前 {n_close_only} 日只有收盤（那段觸線判定用收盤代低點），之後開高低收俱全"
    return (f"資料 {df.index.min():%Y-%m-%d} ～ {df.index.max():%Y-%m-%d}，{len(df)} 個交易日，"
            f"來源 {src}，{ohlc}")


def fetch(source: str, csv_path: str | None = None, since: str | None = None, pause: float = 3.0,
          cache: Path = CACHE, log=print) -> pd.DataFrame:
    old = load_cache(cache)
    if source == "csv":
        if not csv_path:
            raise SystemExit("--source csv 需要 --csv <檔>")
        new = import_csv(csv_path)
    elif source == "twse":
        s = date.fromisoformat(since) if since else None
        if s is None and old is not None and not old.empty and "twse" in set(old.get("source", [])):
            s = (old.index.max().date().replace(day=1))  # 增量：從最後快取月重抓一次
            log(f"增量抓取：自 {s:%Y-%m} 起")
        new = fetch_twse(since=s, pause=pause, log=log)
    elif source == "stooq":
        new = fetch_stooq()
    elif source == "yahoo":
        new = fetch_yahoo()
    else:
        raise SystemExit(f"未知來源 {source!r}（twse／stooq／yahoo／csv）")
    if new.empty:
        raise SystemExit("抓到 0 筆，快取不動")
    merged = merge(old, new)
    p = save_cache(merged, cache)
    log(f"已存 {p}；{coverage(merged)}")
    return merged
