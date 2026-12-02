"""積木規則：把「一個想法」寫成一份規則單（JSON），用同一套指標跑回測。

為什麼有這支（2026-12-02）：國睿要讓「心裡的想法」都能被系統驗證——將來可能由自然語言翻成規則單，
但**翻譯是另一件事**，這支只管：規則單 → 確定性的部位 → 權益曲線。同一份規則單永遠同一個結果。

規則單長這樣：

    {"name": "原規則",
     "rules": [
       {"do": "sell", "to": 0,   "when": {"all": [{"is": "macd_fade"}, {"is": "rsi_lower_highs"}]}},
       {"do": "buy",  "to": 1,   "when": {"is": "support_touch"}}
     ]}

- 部位是「持股比例」0～1（不是全有全無）。`sell to 0.5`＝持股高於五成才賣到五成；`buy to 1`＝低於滿倉才買到滿倉。
  所以條件連續成立好幾根不會重複動作。
- 每根收盤由上往下看，**第一條「條件成立且會改變部位」的規則**生效；成交同 backtest（預設下一根開盤）。
- 條件積木（`is`）：見 ATOMS。組合：`all`／`any`／`not`。任何積木可加 `within: N`＝最近 N 根內成立過。
- 指標參數（MACD、RSI 波峰、退潮口徑、支撐線、進場口徑）仍走 strategy.json；規則單只決定「怎麼組合」。

**原規則以積木寫出來，必須和 backtest.run 逐根同一條權益曲線**——有測試守（tests/test_blocks.py）。
刻意不做：不判斷想法好不好、不搜尋最佳參數（那是 curve fitting 的機器）、不用 LLM。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import indicators as ind
from .backtest import _cost, _metrics

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"

# 積木：名字 → (白話, 參數規格)。參數規格：名字 → (型別, 必填, 說明)
ATOMS: dict[str, dict[str, Any]] = {
    "macd_fade": {"label": "MACD 退潮", "params": {}},
    "rsi_lower_highs": {"label": "RSI 一波比一波低", "params": {}},
    "support_touch": {"label": "回到支撐線（5 年線）", "params": {}},
    "ma_gap": {"label": "收盤離均線", "params": {
        "ma": ("ma", True, "均線根數，或 \"support\"＝支撐線"),
        "op": ("op", True, ">= 或 <="),
        "pct": ("num", True, "百分比，例如 60 代表 +60%；-20 代表低於均線 20%"),
    }},
    "rsi_level": {"label": "RSI 數值", "params": {
        "op": ("op", True, ">= 或 <="),
        "value": ("num", True, "RSI 值 0～100"),
    }},
}
OPS = (">=", "<=")


class RuleError(ValueError):
    """規則單寫錯：訊息要讓人（或將來翻譯的機器）看得懂哪裡錯。"""


# ── 驗證 ─────────────────────────────────────────────────────────────
def validate(spec: Any) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise RuleError("規則單要是一個物件 {name, rules}")
    extra = set(spec) - {"name", "note", "rules"}
    if extra:
        raise RuleError(f"規則單有不認得的欄位：{sorted(extra)}")
    rules = spec.get("rules")
    if not isinstance(rules, list) or not rules:
        raise RuleError("rules 要是至少一條規則的清單")
    if len(rules) > 20:
        raise RuleError("一份規則單最多 20 條")
    for i, r in enumerate(rules, 1):
        where = f"第 {i} 條規則"
        if not isinstance(r, dict):
            raise RuleError(f"{where} 要是物件 {{do, to, when}}")
        extra = set(r) - {"do", "to", "when", "note"}
        if extra:
            raise RuleError(f"{where} 有不認得的欄位：{sorted(extra)}")
        if r.get("do") not in ("buy", "sell"):
            raise RuleError(f"{where} 的 do 要是 buy 或 sell，收到 {r.get('do')!r}")
        to = r.get("to")
        if isinstance(to, bool) or not isinstance(to, (int, float)) or not 0 <= float(to) <= 1:
            raise RuleError(f"{where} 的 to 要是 0～1 的持股比例，收到 {to!r}")
        if "when" not in r:
            raise RuleError(f"{where} 缺 when（條件）")
        _validate_cond(r["when"], where)
    return spec


def _validate_cond(c: Any, where: str, depth: int = 0) -> None:
    if depth > 6:
        raise RuleError(f"{where} 的條件巢狀太深（最多 6 層）")
    if not isinstance(c, dict):
        raise RuleError(f"{where} 的條件要是物件")
    keys = set(c) - {"within"}
    if "within" in c:
        w = c["within"]
        if isinstance(w, bool) or not isinstance(w, int) or w < 1:
            raise RuleError(f"{where} 的 within 要是 ≥1 的整數，收到 {w!r}")
    if keys in ({"all"}, {"any"}):
        k = keys.pop()
        if not isinstance(c[k], list) or not c[k]:
            raise RuleError(f"{where} 的 {k} 要是至少一個條件的清單")
        for sub in c[k]:
            _validate_cond(sub, where, depth + 1)
        return
    if keys == {"not"}:
        _validate_cond(c["not"], where, depth + 1)
        return
    name = c.get("is")
    if name not in ATOMS:
        raise RuleError(f"{where} 有不認得的積木 {name!r}；可用：{sorted(ATOMS)}")
    spec = ATOMS[name]["params"]
    extra = keys - {"is"} - set(spec)
    if extra:
        raise RuleError(f"{where} 的積木 {name} 有不認得的參數：{sorted(extra)}")
    for p, (kind, required, _) in spec.items():
        if p not in c:
            if required:
                raise RuleError(f"{where} 的積木 {name} 缺參數 {p}")
            continue
        v = c[p]
        if kind == "op" and v not in OPS:
            raise RuleError(f"{where} 的 {name}.{p} 要是 >= 或 <=，收到 {v!r}")
        if kind == "num" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise RuleError(f"{where} 的 {name}.{p} 要是數字，收到 {v!r}")
        if kind == "ma" and not (v == "support" or (isinstance(v, int) and not isinstance(v, bool) and v >= 2)):
            raise RuleError(f"{where} 的 {name}.{p} 要是 ≥2 的整數根數或 \"support\"，收到 {v!r}")


# ── 白話（念回給人確認用） ─────────────────────────────────────────────
def describe(spec: dict[str, Any], cfg: dict[str, Any] | None = None) -> list[str]:
    validate(spec)
    lines = []
    for i, r in enumerate(spec["rules"], 1):
        to = float(r["to"])
        act = (f"買進到 {to:.0%} 持股" if r["do"] == "buy" else
               ("全部賣出" if to == 0 else f"賣到剩 {to:.0%} 持股"))
        lines.append(f"{i}. 當 {_say(r['when'], cfg)}，{act}")
    return lines


def _ma_name(ma: Any, cfg: dict[str, Any] | None) -> str:
    if cfg is None:
        return "支撐線" if ma == "support" else f"{ma} 根均線"
    w = int(cfg["support_ma"]) if ma == "support" else int(ma)
    return (cfg.get("ma_labels") or {}).get(str(w), f"{w} 根均線")


def _say(c: dict[str, Any], cfg: dict[str, Any] | None) -> str:
    if "all" in c:
        s = "，且".join(_say(x, cfg) for x in c["all"])
    elif "any" in c:
        s = "，或".join(_say(x, cfg) for x in c["any"])
    elif "not" in c:
        s = f"不是（{_say(c['not'], cfg)}）"
    else:
        n = c["is"]
        if n == "ma_gap":
            word = "以上" if c["op"] == ">=" else "以下"
            s = f"收盤離{_ma_name(c['ma'], cfg)} {c['pct']:+g}% {word}"
        elif n == "rsi_level":
            s = f"RSI {c['op']} {c['value']:g}"
        elif n == "support_touch" and cfg is not None:
            s = f"回到{_ma_name('support', cfg)}"
        else:
            s = ATOMS[n]["label"]
    w = int(c.get("within", 1))
    return f"{s}（最近 {w} 根內成立過）" if w > 1 else s


# ── 求值 ─────────────────────────────────────────────────────────────
def _ma_window(ma: Any, cfg: dict[str, Any]) -> int:
    return int(cfg["support_ma"]) if ma == "support" else int(ma)


def referenced_mas(spec: dict[str, Any], cfg: dict[str, Any]) -> set[int]:
    out: set[int] = set()

    def walk(c):
        for k in ("all", "any"):
            if k in c:
                for x in c[k]:
                    walk(x)
                return
        if "not" in c:
            walk(c["not"])
            return
        if c["is"] == "ma_gap":
            out.add(_ma_window(c["ma"], cfg))
    for r in spec["rules"]:
        walk(r["when"])
    return out


def evaluate(c: dict[str, Any], sig: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    """條件 → 每根一個布林。暖機期（指標 NaN）一律 False。只用該根收盤前已知的欄位。"""
    if "all" in c:
        s = pd.Series(True, index=sig.index)
        for x in c["all"]:
            s &= evaluate(x, sig, cfg)
    elif "any" in c:
        s = pd.Series(False, index=sig.index)
        for x in c["any"]:
            s |= evaluate(x, sig, cfg)
    elif "not" in c:
        s = ~evaluate(c["not"], sig, cfg)
    else:
        n = c["is"]
        if n == "macd_fade":
            s = sig["macd_fading"].astype(bool)
        elif n == "rsi_lower_highs":
            s = sig["rsi_lower_highs"].astype(bool)
        elif n == "support_touch":
            s = sig["entry_signal"].astype(bool)
        elif n == "ma_gap":
            w = _ma_window(c["ma"], cfg)
            ma = sig[f"ma{w}"] if f"ma{w}" in sig else ind.sma(sig["close"], w)
            gap = (sig["close"] / ma - 1.0) * 100.0
            s = (gap >= c["pct"]) if c["op"] == ">=" else (gap <= c["pct"])
            s = s & ma.notna()
        elif n == "rsi_level":
            r = sig["rsi"]
            s = ((r >= c["value"]) if c["op"] == ">=" else (r <= c["value"])) & r.notna()
        else:  # validate 已擋，留著防呆
            raise RuleError(f"不認得的積木 {n!r}")
    s = s.fillna(False).astype(bool)
    w = int(c.get("within", 1))
    if w > 1:
        s = s.astype(int).rolling(w, min_periods=1).max().astype(bool)
    return s


# ── 回測 ─────────────────────────────────────────────────────────────
@dataclass
class BlockResult:
    frame: pd.DataFrame         # 每根：目標持股、實際持股、權益、基準
    fills: pd.DataFrame         # 每次成交：日期、方向、前後持股、價格、第幾條規則
    metrics: dict[str, Any]
    benchmark: dict[str, Any]
    spec: dict[str, Any] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)


def run(sig: pd.DataFrame, cfg: dict[str, Any], spec: dict[str, Any]) -> BlockResult:
    """sig＝signals.compute 的輸出（指標與原始訊號欄位都在）。成交口徑同 backtest.run。"""
    validate(spec)
    ex = cfg["execution"]
    fill = ex.get("fill", "next_open")
    bps = float(ex.get("fee_bps", 0.0)) + float(ex.get("slippage_bps", 0.0))
    cash0 = float(cfg.get("start_cash", 1_000_000.0))

    df = sig.copy()
    for w in referenced_mas(spec, cfg):
        if f"ma{w}" not in df:
            df[f"ma{w}"] = ind.sma(df["close"], w)
    n = len(df)
    # 可交易起點：和 backtest 同一口徑（支撐線、MACD、RSI 都暖機完），再加上規則用到的均線。
    warm = [f"ma{int(cfg['support_ma'])}", "macd_hist", "rsi"] + [f"ma{w}" for w in sorted(referenced_mas(spec, cfg))]
    valid = df[warm].notna().all(axis=1)
    if not valid.any():
        raise ValueError(f"資料不足：{warm} 都還沒暖機完，沒有任何可交易的 K 棒")
    start_i = int(np.argmax(valid.to_numpy()))

    conds = [evaluate(r["when"], df, cfg).to_numpy() for r in spec["rules"]]
    rules = [(r["do"], float(r["to"])) for r in spec["rules"]]
    opens = df["open"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    dates = df.index

    cash, units = cash0, 0.0
    held = np.zeros(n)                  # 收盤時的實際持股比例
    target = np.full(n, np.nan)
    equity = np.full(n, np.nan)
    fills: list[dict[str, Any]] = []
    pending: tuple[float, int] | None = None   # (目標比例, 規則編號) 待下一根開盤成交

    def trade_to(frac: float, px_raw: float, i: int, rule_no: int) -> None:
        nonlocal cash, units
        eq = cash + units * px_raw
        before = (units * px_raw / eq) if eq > 0 else 0.0
        want_units = frac * eq / px_raw
        if want_units > units:      # 買：價格往上吃
            px = _cost(px_raw, bps, +1)
            buy = min(cash / px, (frac * eq - units * px_raw) / px) if frac < 1 else cash / px
            units += buy
            cash -= buy * px
            side = "buy"
        elif want_units < units:    # 賣：價格往下吃
            px = _cost(px_raw, bps, -1)
            sell = units - want_units
            units -= sell
            cash += sell * px
            side = "sell"
        else:
            return
        eq2 = cash + units * px_raw
        fills.append({"date": dates[i], "side": side, "rule": rule_no, "price": round(px, 4),
                      "held_before": round(before, 4), "held_after": round(units * px_raw / eq2 if eq2 > 0 else 0.0, 4)})

    cur = 0.0  # 目前目標持股（決策用；成交後與實際持股一致，差在費用）
    for i in range(start_i, n):
        if pending is not None:
            trade_to(pending[0], opens[i], i, pending[1])
            cur = pending[0]
            pending = None
        decided = None
        for k, ((do, to), c) in enumerate(zip(rules, conds), 1):
            if not c[i]:
                continue
            if (do == "sell" and cur > to + 1e-12) or (do == "buy" and cur < to - 1e-12):
                decided = (to, k)
                break
        if decided is not None:
            if fill == "close":
                trade_to(decided[0], closes[i], i, decided[1])
                cur = decided[0]
            else:
                pending = decided
        target[i] = cur if pending is None else pending[0]
        eq = cash + units * closes[i]
        equity[i] = eq
        held[i] = units * closes[i] / eq if eq > 0 else 0.0

    df["target_held"] = target
    df["held"] = held
    df["equity"] = equity
    df["benchmark_equity"] = np.nan
    df.iloc[start_i:, df.columns.get_loc("benchmark_equity")] = cash0 * closes[start_i:] / closes[start_i]

    eq_s = df["equity"].iloc[start_i:]
    m = _metrics(eq_s, dates[start_i], dates[-1], [], held[start_i:])
    for k in ("trades_closed", "trades_open", "win_rate_pct", "avg_trade_ret_pct"):
        m.pop(k, None)
    m["exposure_pct"] = round(float(np.mean(held[start_i:])) * 100, 1)   # 平均持股比例
    m["fills"] = len(fills)
    m["tradable_from"] = str(dates[start_i].date())
    m["pending"] = "" if pending is None else f"下一根開盤調到 {pending[0]:.0%}（第 {pending[1]} 條）"
    bench = _metrics(df["benchmark_equity"].iloc[start_i:], dates[start_i], dates[-1], [], np.ones(n - start_i))
    for k in ("trades_closed", "trades_open", "win_rate_pct", "avg_trade_ret_pct"):
        bench.pop(k, None)
    fills_df = pd.DataFrame(fills, columns=["date", "side", "rule", "price", "held_before", "held_after"])
    return BlockResult(frame=df, fills=fills_df, metrics=m, benchmark=bench, spec=spec,
                       lines=describe(spec, cfg))


# ── 規則單檔案 ─────────────────────────────────────────────────────────
def load_spec(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists() and (RULES_DIR / f"{path}.json").exists():
        p = RULES_DIR / f"{path}.json"   # 也接受 rules/ 底下的檔名（不含 .json）
    try:
        spec = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RuleError(f"找不到規則單 {path}（rules/ 底下有：{', '.join(list_specs()) or '無'}）")
    spec.setdefault("name", p.stem)
    return validate(spec)


_NAME_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")


def load_named(name: str) -> dict[str, Any]:
    """只從 rules/ 底下載入（網頁用：不接受路徑，免得讀到別的檔）。"""
    if not _NAME_RE.fullmatch(name or ""):
        raise RuleError(f"規則單名稱只能是英數、底線、連字號：{name!r}")
    p = RULES_DIR / f"{name}.json"
    if not p.exists():
        raise RuleError(f"沒有規則單 {name}；可用：{', '.join(list_specs()) or '無'}")
    spec = json.loads(p.read_text(encoding="utf-8"))
    spec.setdefault("name", name)
    return validate(spec)


def list_specs() -> list[str]:
    return sorted(p.stem for p in RULES_DIR.glob("*.json")) if RULES_DIR.exists() else []


# ── 並排報表（三閘照走） ───────────────────────────────────────────────
def compare_markdown(results: list[BlockResult], coverage_line: str, timeframe: str,
                     cfg: dict[str, Any]) -> str:
    from .report import bar_is_complete
    tfname = {"M": "月線", "W": "週線", "D": "日線"}.get(timeframe.upper(), timeframe)
    L = [f"# 積木規則並排（{tfname}）", "", f"> {coverage_line}"]
    starts = sorted({r.metrics["tradable_from"] for r in results})
    if len(starts) > 1:
        L.append(f"> ⚠ 各規則可交易起點不同（{'、'.join(starts)}）：區間不同，數字不能直接比。")
    else:
        L.append(f"> 可交易起點 {starts[0]}；成交於 `{cfg['execution']['fill']}`；"
                 f"費用＋滑價 {float(cfg['execution'].get('fee_bps', 0)) + float(cfg['execution'].get('slippage_bps', 0)):g} bps（0＝沒填，不是沒有）。")
    last = results[0].frame.index[-1]
    if not bar_is_complete(last, timeframe):
        L.append(f"> ⚠ 最後一根（{last:%Y-%m-%d}）當期未收盤：那格不是訊號，所有條件都是暫值。")
    L.append("> 本報告是機器依規則單計算的結果，不是投資建議。")
    L += ["", "## 規則單", ""]
    for r in results:
        L.append(f"**{r.spec.get('name', '')}**")
        L += list(r.lines)
        L.append("")
    L += ["## 績效", "", "| 指標 | " + " | ".join(r.spec.get("name", "") for r in results) + " | 買進持有 |",
          "|---|" + "---:|" * (len(results) + 1)]
    b = results[0].benchmark
    for k, lab in [("total_return_pct", "總報酬 %"), ("cagr_pct", "年化 %"), ("max_drawdown_pct", "最大回撤 %"),
                   ("exposure_pct", "平均持股 %"), ("fills", "成交次數"), ("final_equity", "期末權益")]:
        def f(v):
            return "—" if v is None else (f"{v:,.2f}" if "pct" in k else f"{v:,.0f}")
        L.append(f"| {lab} | " + " | ".join(f(r.metrics.get(k)) for r in results) + f" | {f(b.get(k))} |")
    m0 = results[0].metrics
    L += ["", f"樣本：{m0.get('bars')} 根 K、{m0.get('years')} 年。成交次數見上表；"
              "**次數少時任何年化／回撤差異都只是這幾次的描述，不是規則的統計性質。**",
          "想法越多，越容易有一個剛好在過去漂亮——這張表只說「過去照這樣做會怎樣」。", ""]
    for r in results:
        L += [f"## 成交明細：{r.spec.get('name', '')}", ""]
        if r.fills.empty:
            L += ["（無成交）", ""]
            continue
        L += ["| 日期 | 方向 | 規則 | 價格 | 持股前 | 持股後 |", "|---|---|--:|---:|---:|---:|"]
        for _, x in r.fills.iterrows():
            L.append(f"| {pd.Timestamp(x['date']):%Y-%m-%d} | {'買' if x['side'] == 'buy' else '賣'} | {int(x['rule'])} | "
                     f"{x['price']:,.0f} | {x['held_before']:.0%} | {x['held_after']:.0%} |")
        if r.metrics.get("pending"):
            L.append(f"\n待成交：{r.metrics['pending']}")
        L.append("")
    return "\n".join(L)
