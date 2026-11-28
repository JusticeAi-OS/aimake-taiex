"""定期定額（定期定股）回測：每月固定金額（或固定股數）買一檔，含息、含分割、含手續費。

回答的問題只有一個：「如果過去每個月照這樣買，到某天值多少？」
不判斷該不該買、不預測、不挑標的。

口徑（每一條都寫進報表）：
- **價格＝原始成交價**（證交所 STOCK_DAY，不調整）。買在扣款日當天收盤（可改開盤）；扣款日非交易日順延到下一個交易日。
- **配息＝原始每股現金**（證交所 TWT49U），以除息日前一天收盤後的持股計。實際入帳約晚 3～5 週，
  這裡簡化為除息日入帳：`reinvest=True` 時併入下一次扣款一起買，`False` 時留著現金、不生息。
- **分割＝生效日股數乘倍數**（etf_data.SPLITS），價格不回頭調整。
- **整股（預設）**：每次買得起的最大整數股，買不完的零頭留到下個月。`fractional=True` 改成可買小數股。
- **手續費**：成交金額 × 費率 × 折扣，無條件捨去到元，低於最低手續費以最低計。預設 0.1425%、不打折、最低 1 元
  ——這是「券商牌告」不是「你的券商」，請自己填。**賣出的證交稅（ETF 0.1%）與手續費沒扣**：期末是市值，不是賣掉拿到的錢。
- **二代健保補充保費**（單次股利 ≥ 2 萬元扣 2.11%）與股利所得稅沒算。
- **年化兩種都給**：
  - 資金加權年化（XIRR）：每一筆錢只算它真正在場的時間。**定期定額的正確算法。**
  - 簡單年化：(期末/總投入)^(1/總年數)，等於假設第一天就全部投入。坊間試算常用這個，會**低估**定期定額的年化。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd


@dataclass
class DcaParams:
    amount: float | None = 10000.0     # 每月扣款金額（元）；與 shares 二擇一
    shares: float | None = None        # 每月固定股數（定期定股）
    day: int = 6                       # 每月幾號扣款（1–28）
    start: str = "2010-01"             # YYYY-MM
    end: str | None = None             # YYYY-MM-DD 估值日（缺＝資料最後一天）
    reinvest: bool = True
    fractional: bool = False
    price_field: str = "close"         # close／open
    fee_rate: float = 0.001425
    fee_discount: float = 1.0
    min_fee: float = 1.0

    def validate(self) -> None:
        if (self.amount is None) == (self.shares is None):
            raise ValueError("amount 與 shares 只能給一個")
        if not 1 <= int(self.day) <= 28:
            raise ValueError("day 要在 1–28（29–31 號不是每個月都有）")
        if self.amount is not None and self.amount <= 0:
            raise ValueError("amount 要 > 0")
        if self.shares is not None and self.shares <= 0:
            raise ValueError("shares 要 > 0")


@dataclass
class DcaResult:
    params: DcaParams
    buys: pd.DataFrame                 # 每次扣款
    dividends: pd.DataFrame            # 每次配息入帳
    daily: pd.DataFrame                # 每日：持股、現金、投入累計、市值
    metrics: dict = field(default_factory=dict)


def fee_for(value: float, p: DcaParams) -> float:
    if value <= 0:
        return 0.0
    return float(max(p.min_fee, math.floor(value * p.fee_rate * p.fee_discount)))


def _buy_dates(idx: pd.DatetimeIndex, start: str, end: pd.Timestamp, day: int) -> list[pd.Timestamp]:
    """每月 day 號，非交易日順延到下一個交易日；同一個交易日不會被兩個月共用。"""
    out: list[pd.Timestamp] = []
    m = pd.Period(start, "M")
    last = pd.Period(end, "M")
    while m <= last:
        target = pd.Timestamp(m.year, m.month, day)
        pos = idx.searchsorted(target)
        if pos < len(idx):
            d = idx[pos]
            if d <= end and (not out or d > out[-1]):
                out.append(d)
        m += 1
    return out


def xirr(flows: list[tuple[pd.Timestamp, float]]) -> float:
    """資金加權年化（Actual/365）。投入為負、期末價值為正。二分法解 NPV=0，範圍 -99.99%～+1000%。"""
    if not flows:
        return float("nan")
    t0 = min(d for d, _ in flows)
    ts = np.array([(d - t0).days / 365.0 for d, _ in flows])
    cf = np.array([v for _, v in flows], dtype=float)
    if not (cf > 0).any() or not (cf < 0).any():
        return float("nan")

    def npv(r):
        return float((cf / (1.0 + r) ** ts).sum())

    lo, hi = -0.9999, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return float("nan")
    for _ in range(200):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if abs(fm) < 1e-9:
            break
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def run(prices: pd.DataFrame, dividends: pd.DataFrame | None, splits: list[tuple[pd.Timestamp, float]],
        p: DcaParams) -> DcaResult:
    p.validate()
    px = prices.dropna(subset=["close"]).sort_index()
    end = pd.Timestamp(p.end) if p.end else px.index.max()
    px = px[px.index <= end]
    if px.empty:
        raise ValueError("估值日之前沒有價格")
    end = px.index.max()
    first_needed = pd.Timestamp(pd.Period(p.start, "M").start_time)
    if px.index.min() > first_needed + pd.Timedelta(days=10):
        raise ValueError(f"資料從 {px.index.min():%Y-%m-%d} 才開始，涵蓋不到起始月 {p.start}；起始月請設在資料起點之後")
    buy_dates = set(_buy_dates(px.index, p.start, end, int(p.day)))
    div = {} if dividends is None or dividends.empty else {d: float(v) for d, v in dividends["cash"].items()}
    spl = dict(splits)

    shares = 0.0
    carry = 0.0          # 整股買剩的零頭＋（再投入模式下）待買的配息
    div_cash = 0.0       # 不再投入模式下累積的配息
    invested = 0.0
    buys, divs, rows = [], [], []
    flows: list[tuple[pd.Timestamp, float]] = []

    for d, bar in px.iterrows():
        close = float(bar["close"])
        if d in spl:
            shares *= spl[d]
        if d in div and shares > 0:
            got = shares * div[d]
            divs.append({"date": d, "per_share": div[d], "shares": shares, "cash": got})
            if p.reinvest:
                carry += got
            else:
                div_cash += got
        if d in buy_dates:
            price = float(bar[p.price_field]) if p.price_field in bar and not pd.isna(bar[p.price_field]) else close
            if p.amount is not None:
                deposit = float(p.amount)
                budget = deposit + carry
                if p.fractional:
                    fee = fee_for(budget, p)
                    n = max(0.0, (budget - fee) / price)
                    cost = n * price
                    if n == 0:
                        fee = 0.0
                else:
                    n = math.floor(budget / price)
                    while n > 0 and n * price + fee_for(n * price, p) > budget + 1e-9:
                        n -= 1
                    cost = n * price
                    fee = fee_for(cost, p) if n > 0 else 0.0
                carry = budget - cost - fee
            else:
                n = float(p.shares)
                cost = n * price
                fee = fee_for(cost, p)
                need = cost + fee
                use = min(carry, need)          # 再投入的配息／零頭先拿來付
                deposit = need - use
                carry -= use
            shares += n
            invested += deposit
            flows.append((d, -deposit))
            buys.append({"date": d, "price": price, "shares": n, "cost": cost, "fee": fee,
                         "deposit": deposit, "total_shares": shares, "invested": invested})
        rows.append({"date": d, "close": close, "shares": shares, "cash": carry + div_cash,
                     "invested": invested, "value": shares * close + carry + div_cash})

    daily = pd.DataFrame(rows).set_index("date")
    buys_df = pd.DataFrame(buys).set_index("date") if buys else pd.DataFrame()
    divs_df = pd.DataFrame(divs).set_index("date") if divs else pd.DataFrame(columns=["per_share", "shares", "cash"])
    if buys_df.empty:
        raise ValueError("期間內沒有任何一次扣款")

    final = float(daily["value"].iloc[-1])
    flows_all = flows + [(end, final)]
    first = buys_df.index.min()
    years = (end - first).days / 365.0
    active = daily[daily["invested"] > 0]
    pl = (active["value"] - active["invested"]) / active["invested"]
    worst_d = pl.idxmin()
    loss_amt = active["value"] - active["invested"]
    worst_amt_d = loss_amt.idxmin()
    # 扣除新投入的帳戶淨值（時間加權）：當天市值減當天存入，對前一天市值的比。回落才不會被新存的錢掩蓋。
    dep = buys_df["deposit"].reindex(active.index).fillna(0.0)
    v = active["value"]
    growth = ((v - dep) / v.shift(1)).fillna(1.0)
    nav = growth.cumprod()
    peak = nav.cummax()
    dd = nav / peak - 1
    dd_d = dd.idxmin()
    peak_d = nav.loc[:dd_d].idxmax()
    after = nav.loc[dd_d:]
    rec = after[after >= nav.loc[peak_d]]
    m = {
        "first_buy": first, "end": end, "years": years, "n_buys": int(len(buys_df)),
        "n_dividends": int(len(divs_df)), "invested": invested, "final_value": final,
        "shares": shares, "cash_left": carry + div_cash, "dividends_total": float(divs_df["cash"].sum()) if len(divs_df) else 0.0,
        "fees_total": float(buys_df["fee"].sum()), "gain": final - invested,
        "total_return": final / invested - 1 if invested else float("nan"),
        "xirr": xirr(flows_all),
        "simple_annual": (final / invested) ** (1 / years) - 1 if invested and years > 0 else float("nan"),
        "worst_pl": float(pl.min()), "worst_pl_date": worst_d,
        "worst_pl_value": float(active.loc[worst_d, "value"]), "worst_pl_invested": float(active.loc[worst_d, "invested"]),
        "worst_loss_amount": float(loss_amt.min()), "worst_loss_date": worst_amt_d,
        "worst_loss_invested": float(active.loc[worst_amt_d, "invested"]),
        "max_dd": float(dd.min()), "max_dd_peak": peak_d, "max_dd_trough": dd_d,
        "max_dd_money": float(v.loc[peak_d] - v.loc[dd_d] + dep.loc[peak_d:dd_d].iloc[1:].sum()),
        "max_dd_peak_value": float(v.loc[peak_d]),
        "max_dd_recovered": rec.index.min() if len(rec) else None,
        "last_close": float(daily["close"].iloc[-1]),
    }
    return DcaResult(p, buys_df, divs_df, daily, m)


# ── 報表 ───────────────────────────────────────────────────────────────
def _n(v, nd=0):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    return f"{v:,.{nd}f}"


def _pct(v, nd=2):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    return f"{v * 100:,.{nd}f}%"


def to_markdown(code: str, coverage_line: str, with_div: DcaResult, no_div: DcaResult | None,
                today: date | None = None) -> str:
    p, m = with_div.params, with_div.metrics
    today = today or date.today()
    how = f"每月 {_n(p.amount)} 元" if p.amount is not None else f"每月 {_n(p.shares, 2)} 股"
    lines = [
        f"# 定期定額回測：{code}（{how}，每月 {p.day} 號）",
        "",
        f"> {coverage_line}",
        f"> 樣本：{m['first_buy']:%Y-%m-%d} 起 {m['n_buys']} 次扣款、{m['years']:.2f} 年、期間配息 {m['n_dividends']} 次。"
        f"**這是一條歷史路徑的描述，不是報酬率的機率分布**；起始月換一個，數字就會變。",
    ]
    if m["end"].date() < today:
        lines.append(f"> 估值日 {m['end']:%Y-%m-%d}（最後一筆收盤 {_n(m['last_close'], 2)}），不是今天。")
    lines += ["", "## 結果", "", "| | 含息（配息" + ("再投入" if p.reinvest else "留現金") + "） |"
              + (" 不含息（假裝沒配息） |" if no_div else ""), "|---|---:|" + ("---:|" if no_div else "")]
    n = no_div.metrics if no_div else None

    def row(label, key, fmt):
        return f"| {label} | {fmt(m[key])} |" + (f" {fmt(n[key])} |" if n else "")

    lines += [
        row("總投入", "invested", _n),
        row("期末市值", "final_value", _n),
        row("損益", "gain", _n),
        row("總報酬", "total_return", _pct),
        row("**資金加權年化（XIRR）**", "xirr", _pct),
        row("簡單年化（假設第一天全部投入）", "simple_annual", _pct),
        row("持有股數", "shares", lambda v: _n(v, 4 if p.fractional else 0)),
        row("期間收到配息", "dividends_total", _n),
        row("手續費合計", "fees_total", _n),
        row("帳上剩餘現金", "cash_left", _n),
        "",
        "## 中途最難受的時候",
        "",
        "| 看法 | 數字 | 什麼時候 |",
        "|---|---:|---|",
        f"| 帳戶最大回落（扣掉期間新存的錢） | **{_pct(m['max_dd'])}**，約少了 {_n(m['max_dd_money'])} 元 | "
        f"{m['max_dd_peak']:%Y-%m-%d} 高點 {_n(m['max_dd_peak_value'])} → {m['max_dd_trough']:%Y-%m-%d}；"
        + (f"{m['max_dd_recovered']:%Y-%m-%d} 回到高點" if m['max_dd_recovered'] is not None else "到估值日還沒回到高點") + " |",
        f"| 帳面虧損金額最大 | {_n(m['worst_loss_amount'])} 元 | {m['worst_loss_date']:%Y-%m-%d}，當時已投入 {_n(m['worst_loss_invested'])} |",
        f"| 帳面虧損比例最大 | {_pct(m['worst_pl'])} | {m['worst_pl_date']:%Y-%m-%d}，當時已投入 {_n(m['worst_pl_invested'])}"
        "（剛開始扣款時本金小，比例容易大、金額很小） |",
        "",
        "定期定額要撐得過最大回落那一段，後面的數字才拿得到。損益為正時「帳面虧損」欄的數字是正的，代表那段期間從沒虧過。",
        "",
        "## 口徑（改了任何一條，數字就不同）",
        "",
        f"- 買在扣款日{'收盤' if p.price_field == 'close' else '開盤'}；扣款日非交易日順延。"
        + ("可買小數股。" if p.fractional else "只買整股，零頭留到下個月。"),
        f"- 手續費 {p.fee_rate * 100:.4f}% × 折扣 {p.fee_discount:g}，最低 {_n(p.min_fee)} 元。**預設是牌告，不是你的券商，請自己填。**",
        "- 配息以除息日入帳（實際約晚 3～5 週）" + ("，併入下一次扣款再買。" if p.reinvest else "，留現金不生息。"),
        "- **期末是市值，不是賣掉拿到的錢**：賣出證交稅（ETF 0.1%）與手續費沒扣；二代健保補充保費、股利所得稅沒算。",
        "- 價格與配息皆為證交所原始數字；分割在生效日把股數乘倍數。",
        "- **簡單年化會低估定期定額**：後面才投入的錢在場時間短，卻被當成第一天就投入。比較別人的試算時先問是哪一種。",
    ]
    if n:
        lines.append(f"- 「不含息」欄＝同樣扣款、但假裝沒配息，用來看配息貢獻了多少；不是任何真實可買的商品。")
    lines += ["", "## 配息明細", "", "| 除息日 | 每股 | 當時持股 | 入帳 |", "|---|--:|--:|--:|"]
    for d, r in with_div.dividends.iterrows():
        lines.append(f"| {d:%Y-%m-%d} | {r['per_share']:.4g} | {_n(r['shares'], 4 if p.fractional else 0)} | {_n(r['cash'])} |")
    lines += ["", "回測不會告訴你未來，只會告訴你這個買法過去怎麼走過來。"]
    return "\n".join(lines) + "\n"
