"""ETF（及個股）日資料與配息：證交所官方，原始價格、原始配息、分割另列。

為什麼不用 Yahoo（2026-11-28 實查）：
  0050 的配息只給到 2013 起（漏 2005–2012 共 8 次），分割調整前後不一致（2016 起除以 4、2013–2015 沒除），
  還多一筆證交所查不到的 2022-08-02。006208 漏第一次配息（2012-11-01）。拿這份算含息報酬會悄悄算錯。

來源（全部官方、免費、JSON）：
  STOCK_DAY  個股日成交資訊，一個月一請求，**最早 2010-01-04**（再往前回「查詢日期小於 99年1月4日」）。
  TWT49U     除權息計算結果表，一次給一段期間所有股票；從 2005 起可查。

價格口徑：**原始成交價，不做任何調整**。配息也是原始每股金額。分割（例如 0050 於 2025-06 一拆四）
登記在 SPLITS，由引擎在生效日把股數乘上倍數——這和投資人實際拿到的一模一樣，不需要回頭改歷史價格。
沒登記的分割會被 `check_unregistered_jumps` 抓出來（單日價格比 ≤ 0.4 或 ≥ 2.5）直接報錯，不靜默。

快取：data/etf/<代號>_daily.csv、data/etf/<代號>_div.csv。增量：日資料只補最後快取月之後；
配息只重查「最後一次除息的前一年 1/1 起」（`div_window_start`），舊的留著、重疊日以新抓為準。
（2026-12-01 GX10 實錘：TWT49U 從 2005 查到今天是全市場二十年的除權息，回應慢到 30 秒逾時，連兩次；
  所以這支請求逾時放寬到 DIV_TIMEOUT，且首次之後不再整段重抓。）

傳輸：預設 urllib。Python ≥ 3.13 的 urllib 會因 TLS 嚴格模式拒絕證交所憑證鏈（缺 SKI），
可用 `via="curl"` 改走系統 curl（Windows 內建、Schannel 驗證）——**憑證照驗，不關任何檢查**。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .data import UA, _get, _num, roc_to_date

ETF_DIR = Path("data") / "etf"
STOCK_DAY_START = date(2010, 1, 1)   # STOCK_DAY 最早 2010-01-04
DIV_START = date(2005, 1, 1)         # TWT49U 實測可查到 2005
DIV_TIMEOUT = 120                    # TWT49U 一次回全市場，慢；一般請求 30 秒

# 分割登記：代號 → [(生效日＝分割後第一個交易日, 每 1 股變幾股, 來源說明)]
SPLITS: dict[str, list[tuple[str, float, str]]] = {
    "0050": [("2025-06-18", 4.0, "元大台灣50 一拆四；停止交易 2025-06-11～06-17，06-18 以新價恢復交易（證交所 STOCK_DAY 實測 06-10 收 188.65、06-18 收 47.57，比 0.252）")],
}

# 上市日（第一個交易日之前沒有資料是正常，不是缺）
LISTED = {"0050": date(2003, 6, 30), "006208": date(2012, 7, 17)}


# ── 傳輸 ───────────────────────────────────────────────────────────────
def _fetch_json(url: str, via: str = "urllib", timeout: int = 30) -> dict:
    if via == "curl":
        exe = shutil.which("curl")
        if not exe:
            raise SystemExit("找不到 curl（Windows 10 以上內建於 C:\\Windows\\System32\\curl.exe）")
        out = subprocess.run([exe, "-sS", "--fail", "-A", UA, url], capture_output=True, timeout=timeout + 30)
        if out.returncode != 0:
            raise RuntimeError(f"curl rc={out.returncode}: {out.stderr.decode('utf-8', 'replace').strip()}")
        raw = out.stdout
    else:
        raw = _get(url, timeout=timeout)
    return json.loads(raw.decode("utf-8"))


def stock_day_url(code: str, d: date) -> str:
    return ("https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?"
            + urllib.parse.urlencode({"date": d.strftime("%Y%m01"), "stockNo": code, "response": "json"}))


def ex_right_url(start: date, end: date) -> str:
    return ("https://www.twse.com.tw/rwd/zh/exRight/TWT49U?"
            + urllib.parse.urlencode({"startDate": start.strftime("%Y%m%d"), "endDate": end.strftime("%Y%m%d"),
                                      "response": "json"}))


# ── 解析 ───────────────────────────────────────────────────────────────
def _col(fields: list[str], part: str, what: str) -> int:
    for i, f in enumerate(fields):
        if part in f:
            return i
    raise KeyError(f"{what} fields 沒有 {part!r}: {fields}")


def parse_stock_day(j: dict) -> pd.DataFrame:
    """STOCK_DAY → 日 K（原始價）。stat≠OK 或無 data ＝ 空表。停牌日的 '--' 變 NaN 後丟掉。"""
    cols = ["open", "high", "low", "close", "volume"]
    if j.get("stat") != "OK" or not j.get("data"):
        return pd.DataFrame(columns=cols)
    f = j.get("fields", [])
    ci = {"date": _col(f, "日期", "STOCK_DAY"), "volume": _col(f, "成交股數", "STOCK_DAY"),
          "open": _col(f, "開盤", "STOCK_DAY"), "high": _col(f, "最高", "STOCK_DAY"),
          "low": _col(f, "最低", "STOCK_DAY"), "close": _col(f, "收盤", "STOCK_DAY")}
    rows = [{"date": roc_to_date(r[ci["date"]]), **{k: _num(r[ci[k]]) for k in cols}} for r in j["data"]]
    df = pd.DataFrame(rows).set_index("date")
    df.index = pd.to_datetime(df.index)
    return df.dropna(subset=["close"])[cols]


def _roc_cn_date(s: str):
    """TWT49U 的日期長「101年10月24日」。"""
    s = s.strip().replace("年", "/").replace("月", "/").replace("日", "")
    return roc_to_date(s)


def parse_ex_right(j: dict, code: str) -> pd.DataFrame:
    """TWT49U → 某代號的現金配息表（原始每股金額）。遇到「權」（配股）直接報錯：目前引擎只處理現金息。"""
    cols = ["cash", "close_before", "ref_price"]
    if j.get("stat") != "OK" or not j.get("data"):
        return pd.DataFrame(columns=cols)
    f = j.get("fields", [])
    ci = {"date": _col(f, "資料日期", "TWT49U"), "code": _col(f, "股票代號", "TWT49U"),
          "before": _col(f, "除權息前收盤價", "TWT49U"), "ref": _col(f, "除權息參考價", "TWT49U"),
          "value": _col(f, "權值+息值", "TWT49U"), "kind": _col(f, "權/息", "TWT49U")}
    rows = []
    for r in j["data"]:
        if r[ci["code"]].strip() != code:
            continue
        kind = r[ci["kind"]].strip()
        if kind != "息":
            raise ValueError(f"{code} 在 {r[ci['date']]} 有「{kind}」（配股或權息併計）；引擎目前只處理純現金息，不能假裝它是現金")
        rows.append({"date": _roc_cn_date(r[ci["date"]]), "cash": _num(r[ci["value"]]),
                     "close_before": _num(r[ci["before"]]), "ref_price": _num(r[ci["ref"]])})
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows).set_index("date").sort_index()
    df.index = pd.to_datetime(df.index)
    df.index.name = "date"
    return df[cols]


def div_window_start(old_div: pd.DataFrame | None) -> date:
    """配息要從哪天重查：沒有快取＝DIV_START；有＝最後一次除息的前一年 1/1（給證交所事後更正留餘地）。"""
    if old_div is None or old_div.empty:
        return DIV_START
    return max(DIV_START, date(old_div.index.max().year - 1, 1, 1))


def merge_div(old_div: pd.DataFrame | None, new_div: pd.DataFrame, window_start: date) -> pd.DataFrame:
    """窗口前的舊配息保留；窗口內以新抓為準（新抓沒有的舊列也丟掉——那是證交所撤掉的）。"""
    if old_div is None or old_div.empty:
        return new_div.sort_index()
    keep = old_div[old_div.index < pd.Timestamp(window_start)]
    out = pd.concat([keep, new_div]) if not new_div.empty else keep
    return out[~out.index.duplicated(keep="last")].sort_index()


def splits_for(code: str) -> list[tuple[pd.Timestamp, float]]:
    return [(pd.Timestamp(d), r) for d, r, _ in SPLITS.get(code, [])]


def check_unregistered_jumps(code: str, daily: pd.DataFrame) -> None:
    """單日收盤比 ≤ 0.4 或 ≥ 2.5 而沒登記在 SPLITS → 報錯。登記了的，檢查倍數對得上（±15%）。"""
    c = daily["close"].dropna()
    ratio = c / c.shift(1)
    reg = dict(splits_for(code))
    for d, r in ratio.items():
        if pd.isna(r):
            continue
        if d in reg:
            expect = 1.0 / reg[d]
            if not (expect * 0.85 <= r <= expect * 1.15):
                raise ValueError(f"{code} 分割登記 {d:%Y-%m-%d} 倍數 {reg[d]}，但價格比是 {r:.3f}，對不上")
        elif r <= 0.4 or r >= 2.5:
            raise ValueError(f"{code} 在 {d:%Y-%m-%d} 單日價格比 {r:.3f}，疑似分割或合併但沒登記在 etf_data.SPLITS")
    for d in reg:
        if len(c) and c.index.min() < d <= c.index.max() and d not in c.index:
            raise ValueError(f"{code} 分割生效日 {d:%Y-%m-%d} 不是交易日（資料裡沒有這天），登記日期有誤")


# ── 快取 ───────────────────────────────────────────────────────────────
def paths(code: str, root: Path = ETF_DIR) -> tuple[Path, Path]:
    return root / f"{code}_daily.csv", root / f"{code}_div.csv"


def load(code: str, root: Path = ETF_DIR) -> tuple[pd.DataFrame | None, pd.DataFrame | None]:
    pd_, pv = paths(code, root)
    daily = pd.read_csv(pd_, parse_dates=["date"], index_col="date").sort_index() if pd_.exists() else None
    div = pd.read_csv(pv, parse_dates=["date"], index_col="date").sort_index() if pv.exists() else None
    return daily, div


def coverage(code: str, daily: pd.DataFrame | None, div: pd.DataFrame | None) -> str:
    if daily is None or daily.empty:
        return f"{code}：沒有日資料"
    sp = "；".join(f"{d:%Y-%m-%d} 一股變 {r:g} 股" for d, r in splits_for(code)) or "無"
    nd = 0 if div is None else len(div)
    first_div = "" if not nd else f"，{div.index.min():%Y-%m-%d} ～ {div.index.max():%Y-%m-%d}"
    lst = LISTED.get(code)
    note = ""
    if lst and daily.index.min().date() > lst + timedelta(days=10):
        note = f"（上市 {lst:%Y-%m-%d}，{daily.index.min():%Y-%m-%d} 前證交所個股日資料查不到）"
    return (f"{code} 日資料 {daily.index.min():%Y-%m-%d} ～ {daily.index.max():%Y-%m-%d}，{len(daily)} 個交易日{note}；"
            f"現金配息 {nd} 次{first_div}；分割：{sp}；來源 證交所 STOCK_DAY／TWT49U，原始價格")


def fetch(code: str, via: str = "urllib", pause: float = 3.0, root: Path = ETF_DIR, log=print,
          until: date | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """抓（或增量補）某代號的日資料與配息，存快取。回傳 (daily, div)。"""
    until = until or date.today()
    root.mkdir(parents=True, exist_ok=True)
    old, old_div = load(code, root)
    start = max(STOCK_DAY_START, LISTED.get(code, STOCK_DAY_START).replace(day=1))
    if old is not None and not old.empty:
        start = old.index.max().date().replace(day=1)
        log(f"{code} 增量：自 {start:%Y-%m} 起")
    parts, failed = [], []
    cur = start
    while cur <= until:
        try:
            m = parse_stock_day(_fetch_json(stock_day_url(code, cur), via))
        except Exception as e:
            log(f"  ! {code} {cur:%Y-%m} 失敗：{e}")
            failed.append(cur)
            m = pd.DataFrame()
        if not m.empty:
            parts.append(m)
            log(f"  + {code} {cur:%Y-%m} {len(m)} 日")
        else:
            log(f"  - {code} {cur:%Y-%m} 無資料")
        time.sleep(pause)
        cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
    if failed:
        raise SystemExit(f"{code} 有 {len(failed)} 個月抓取失敗（{', '.join(f'{d:%Y-%m}' for d in failed[:6])}…），快取不動。"
                         f"Python ≥ 3.13 遇到 CERTIFICATE_VERIFY_FAILED 時加 --via curl")
    new = pd.concat(parts) if parts else pd.DataFrame()
    daily = pd.concat([old, new]) if old is not None else new
    daily = daily[~daily.index.duplicated(keep="last")].sort_index()
    daily["source"] = "twse"
    if daily.empty:
        raise SystemExit(f"{code} 抓到 0 筆日資料，快取不動")
    check_unregistered_jumps(code, daily)

    ws = div_window_start(old_div)
    try:
        j = _fetch_json(ex_right_url(ws, until), via, timeout=DIV_TIMEOUT)
    except Exception as e:
        raise SystemExit(f"{code} 配息（TWT49U {ws:%Y-%m-%d} 起）抓取失敗：{e}。日資料與配息都不存，快取不動；稍後重跑即可")
    new_div = parse_ex_right(j, code)
    new_div["source"] = "twse"
    div = merge_div(old_div, new_div, ws)
    pdaily, pdiv = paths(code, root)
    daily.to_csv(pdaily, index_label="date", float_format="%.4f")
    div.to_csv(pdiv, index_label="date", float_format="%.4f")
    log(f"已存 {pdaily}、{pdiv}")
    log(coverage(code, daily, div))
    return daily, div
