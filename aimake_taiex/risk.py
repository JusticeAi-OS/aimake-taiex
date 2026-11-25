"""「買在支撐線（5 年線）或以下，風險多大」——條件式前瞻報酬研究。

不是回測一套進出規則，是回答一個更原始的問題：
  在歷史上每一個「收盤 ≤ 5 年線」的月份買進，之後 1／3／5 年會怎樣？
  買進後最深還會再跌多少？多久回到買價？
並與「隨便一個月買」（無條件基準）並排——條件若沒讓分布變好，那條線就只是一條線。

誠實原則（寫死在輸出裡）：
- 月份數不是樣本數。連續好幾個月都在線下＝同一次事件，**事件數（episodes）才是真 n**。
- 前瞻 k 個月需要 k 個月之後的資料；靠近資料尾端的月份算不出來，不補、不猜。
- 回撤用「之後 N 個月內的最低收盤」算（有最低價就用最低價），回本用收盤。
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from . import indicators as ind


def episodes(mask: pd.Series) -> int:
    """連續 True 區段的數目。"""
    m = mask.fillna(False).astype(bool).to_numpy()
    if not m.any():
        return 0
    return int(((m[1:] & ~m[:-1]).sum()) + (1 if m[0] else 0))


def study(bars: pd.DataFrame, support: int, horizons=(12, 36, 60), tol_pct: float = 0.0,
          dd_window: int | None = None) -> dict[str, Any]:
    """bars＝週／月 K（open/high/low/close）。support＝支撐線根數。horizons＝前瞻根數。

    回傳 dict：rows（每個條件月一列）、summary（條件 vs 基準各 horizon 的分布）、n、episodes。
    """
    close = bars["close"]
    low = bars["low"] if "low" in bars else close
    ma = ind.sma(close, support)
    cond = (close <= ma * (1 + tol_pct / 100.0)) & ma.notna()
    dd_window = dd_window or max(horizons)
    n = len(close)
    c = close.to_numpy(dtype=float)
    lo = low.to_numpy(dtype=float)

    def fwd(i: int, k: int):
        return (c[i + k] / c[i] - 1.0) * 100 if i + k < n else np.nan

    def max_dd(i: int, k: int):
        j = min(n, i + k + 1)
        # 「最深再跌」上限 0：買了之後從沒跌破買價就是 0，不是正數
        return min(0.0, (lo[i + 1:j].min() / c[i] - 1.0) * 100) if j > i + 1 else np.nan

    def recover(i: int):
        """之後第一次收盤 ≥ 買價的根數；到資料尾還沒回本回 NaN（不是「永遠」，是「還不知道」）。"""
        above = np.flatnonzero(c[i + 1:] >= c[i])
        return int(above[0] + 1) if len(above) else np.nan

    rows = []
    for i in range(n):
        if not cond.iloc[i]:
            continue
        r = {"date": bars.index[i].strftime("%Y-%m-%d"), "close": c[i], "ma": float(ma.iloc[i]),
             "below_pct": (c[i] / ma.iloc[i] - 1.0) * 100, "max_dd_pct": max_dd(i, dd_window), "recover_bars": recover(i)}
        for k in horizons:
            r[f"fwd{k}_pct"] = fwd(i, k)
        rows.append(r)
    rows_df = pd.DataFrame(rows)

    def dist(vals: pd.Series) -> dict[str, Any]:
        v = pd.Series(vals, dtype=float).dropna()
        if v.empty:
            return {"n": 0}
        return {"n": int(len(v)), "min": round(float(v.min()), 1), "p25": round(float(v.quantile(.25)), 1),
                "median": round(float(v.median()), 1), "p75": round(float(v.quantile(.75)), 1),
                "max": round(float(v.max()), 1), "pos_pct": round(float((v > 0).mean() * 100), 0)}

    summary = {"conditional": {}, "baseline": {}}
    base_idx = np.flatnonzero(ma.notna().to_numpy())
    for k in horizons:
        summary["conditional"][f"fwd{k}"] = dist(rows_df[f"fwd{k}_pct"]) if not rows_df.empty else {"n": 0}
        summary["baseline"][f"fwd{k}"] = dist(pd.Series([fwd(i, k) for i in base_idx]))
    summary["conditional"]["max_dd"] = dist(rows_df["max_dd_pct"]) if not rows_df.empty else {"n": 0}
    summary["baseline"]["max_dd"] = dist(pd.Series([max_dd(i, dd_window) for i in base_idx]))
    rec = rows_df["recover_bars"] if not rows_df.empty else pd.Series(dtype=float)
    summary["conditional"]["recover_bars"] = dist(rec)
    summary["conditional"]["still_underwater"] = int(rec.isna().sum()) if not rows_df.empty else 0
    return {
        "support": support, "tol_pct": tol_pct, "horizons": list(horizons), "dd_window": dd_window,
        "bars_total": int(n), "bars_with_ma": int(len(base_idx)),
        "first_ma_date": bars.index[base_idx[0]].strftime("%Y-%m-%d") if len(base_idx) else None,
        "n_months": int(len(rows_df)), "episodes": episodes(cond),
        "rows": rows_df, "summary": summary,
    }


def to_markdown(res: dict[str, Any], unit: str, coverage_line: str, label: str) -> str:
    L = [f"# 買在{label}或以下，之後會怎樣（{unit}線）", "", f"> {coverage_line}",
         f"> {label} 自 {res['first_ma_date']} 起有值；可評估 {res['bars_with_ma']} 根。條件＝收盤 ≤ {label}"
         + (f" × (1+{res['tol_pct']}%)" if res["tol_pct"] else "") + "。",
         f"> **條件成立 {res['n_months']} 根，但只有 {res['episodes']} 次事件**（連續在線下的月份是同一次）。"
         f"事件數才是樣本數；{res['episodes']} 次事件的分布是這幾次的描述，不是機率。", ""]
    L.append("## 之後的報酬分布（%）：條件（線下買）vs 基準（任一根買）")
    L.append("")
    L.append("| 前瞻 | 誰 | n | 最差 | 25% | 中位 | 75% | 最好 | 正報酬比例 |")
    L.append("|---|---|--:|--:|--:|--:|--:|--:|--:|")
    for k in res["horizons"]:
        for who, key in (("線下買", "conditional"), ("基準", "baseline")):
            d = res["summary"][key][f"fwd{k}"]
            if d.get("n", 0) == 0:
                L.append(f"| {k} 根 | {who} | 0 | — | — | — | — | — | — |")
            else:
                L.append(f"| {k} 根 | {who} | {d['n']} | {d['min']} | {d['p25']} | {d['median']} | {d['p75']} | {d['max']} | {d['pos_pct']:.0f}% |")
    L.append("")
    L.append(f"## 買進後最深再跌多少（之後 {res['dd_window']} 根內最低點對買價，%）")
    L.append("")
    L.append("| 誰 | n | 最深 | 25% | 中位 | 75% | 最淺 |")
    L.append("|---|--:|--:|--:|--:|--:|--:|")
    for who, key in (("線下買", "conditional"), ("基準", "baseline")):
        d = res["summary"][key]["max_dd"]
        if d.get("n", 0):
            L.append(f"| {who} | {d['n']} | {d['min']} | {d['p25']} | {d['median']} | {d['p75']} | {d['max']} |")
    rec = res["summary"]["conditional"]["recover_bars"]
    L.append("")
    if rec.get("n", 0):
        L.append(f"回本（收盤回到買價）所需根數：中位 {rec['median']:.0f}、最久 {rec['max']:.0f}；"
                 f"到資料尾還沒回本 {res['summary']['conditional']['still_underwater']} 根。")
    L.append("")
    L.append("## 每一個條件成立的月份")
    L.append("")
    rows = res["rows"]
    if rows.empty:
        L.append("（無）")
    else:
        hs = res["horizons"]
        L.append("| 日期 | 收盤 | 線 | 距線 % | " + " | ".join(f"+{k} 根 %" for k in hs) + " | 最深再跌 % | 回本根數 |")
        L.append("|---|--:|--:|--:|" + "--:|" * len(hs) + "--:|--:|")
        f = lambda v, n=1: "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:.{n}f}"
        px = lambda v: f"{v:,.0f}" if v >= 1000 else f"{v:,.2f}"   # ETF 價位兩位小數，指數整數
        for _, r in rows.iterrows():
            L.append(f"| {r['date']} | {px(r['close'])} | {px(r['ma'])} | {r['below_pct']:+.1f} | "
                     + " | ".join(f(r[f'fwd{k}_pct']) for k in hs) + f" | {f(r['max_dd_pct'])} | {f(r['recover_bars'], 0)} |")
    L.append("")
    L.append("## 讀法與限制")
    L.append("")
    L.append("- 「—」＝還沒過那麼久，不知道；不是 0。")
    L.append("- 事件之間不獨立、事件數個位數：這張表告訴你「過去這幾次發生了什麼」，不告訴你「下次會怎樣」。")
    L.append("- 價格指數／價格型 ETF 不含股息；含息會比表上好一些，差多少看標的殖利率。")
    L.append("- 條件只看「在線下」，沒看「為什麼在線下」。2008 與 2020 都在線下，成因與後續完全不同。")
    return "\n".join(L)
