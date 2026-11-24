"""報表：Markdown（人讀）＋ CSV（機器讀）＋ 可選 PNG。

每份報表第一段永遠是「資料覆蓋」——沒有覆蓋聲明的回測數字不可信。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .backtest import Result


def _fmt(v, nd=0):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    if isinstance(v, float):
        return f"{v:,.{nd}f}"
    return str(v)


def bar_is_complete(last_date: pd.Timestamp, timeframe: str, today: pd.Timestamp | None = None) -> bool:
    """最後一根 K 收了沒：該期（月／週）的日曆終點已過＝收了。
    台股假日會讓「最後交易日≠月底」，所以不用「是不是月底」判，用「今天過了那個月沒有」判。"""
    today = pd.Timestamp(today or pd.Timestamp.today()).normalize()
    tf = timeframe.upper()[0]
    if tf == "M":
        period_end = (last_date + pd.offsets.MonthEnd(0)).normalize()
    elif tf == "W":
        period_end = (last_date + pd.offsets.Week(weekday=4)).normalize() if last_date.weekday() != 4 else last_date.normalize()
    else:
        return True
    return today > period_end


def status_block(frame: pd.DataFrame, cfg: dict, timeframe: str = "M") -> str:
    """最新一根 K 的狀態：三條線在哪、MACD／RSI 兩條件各自成不成立。"""
    last = frame.iloc[-1]
    d = frame.index[-1]
    sup = int(cfg["support_ma"])
    lines = [f"### 最新狀態（{d:%Y-%m-%d} 收盤 {_fmt(float(last['close']), 0)}）", ""]
    if not bar_is_complete(d, timeframe):
        unit = {"M": "月", "W": "週"}.get(timeframe.upper()[0], "期")
        lines.append(f"> ⚠ **本{unit}尚未收盤**：以下是用截至 {d:%m-%d} 的盤中／暫收值算的，{unit}底前都會變。"
                     f"規則是收盤才算數，別拿這格當訊號。")
        lines.append("")
    lines.append("| 線 | 值 | 收盤相對 |")
    lines.append("|---|---:|---|")
    for w in cfg["ma_windows"]:
        w = int(w)
        v = last.get(f"ma{w}")
        label = cfg.get("ma_labels", {}).get(str(w), f"{w}期線")
        if v is None or pd.isna(v):
            lines.append(f"| {label} | 資料不足 | — |")
        else:
            rel = (float(last["close"]) / float(v) - 1) * 100
            lines.append(f"| {label} | {_fmt(float(v), 0)} | {rel:+.1f}% |")
    lines.append("")
    pos = "持有" if int(last.get("position", 0)) == 1 else "空手"
    pend = last.get("pending_order", "")
    lines.append(f"- 部位：**{pos}**" + (f"（下一根開盤待成交：{pend}）" if pend else ""))
    lines.append(f"- MACD 退潮：**{'是' if bool(last['macd_fading']) else '否'}**"
                 f"（柱 {_fmt(float(last['macd_hist']), 1)}，DIF {_fmt(float(last['macd_dif']), 1)}，DEA {_fmt(float(last['macd_dea']), 1)}）")
    pp, pl = last.get("rsi_peak_prev"), last.get("rsi_peak_last")
    peaks = f"前波峰 {_fmt(pp, 1)} → 後波峰 {_fmt(pl, 1)}" if pd.notna(pp) and pd.notna(pl) else "尚無兩個已確認波峰"
    lines.append(f"- RSI 一波比一波低：**{'是' if bool(last['rsi_lower_highs']) else '否'}**（RSI {_fmt(float(last['rsi']), 1)}；{peaks}）")
    lines.append(f"- 退場條件（兩者同時）：**{'成立' if bool(last['exit_signal']) else '不成立'}**")
    lines.append(f"- 進場條件（回到 {cfg.get('ma_labels', {}).get(str(sup), f'ma{sup}')}）：**{'成立' if bool(last['entry_signal']) else '不成立'}**")
    return "\n".join(lines)


def to_markdown(res: Result, coverage_line: str, timeframe: str) -> str:
    cfg = res.config
    m, b = res.metrics, res.benchmark
    L = []
    L.append(f"# aimake-taiex 回測報告（{ {'M':'月線','W':'週線','D':'日線'}.get(timeframe.upper(), timeframe) }）")
    L.append("")
    L.append(f"> {coverage_line}")
    L.append(f"> 可交易起點 {m.get('tradable_from','—')}（支撐線＋MACD＋RSI 暖機完；只拿來看的長均線資料不足時為空）；指標值皆以該期收盤計算，成交於 `{cfg['execution']['fill']}`。")
    L.append("> 本報告是機器依規則計算的結果，不是投資建議；規則與參數見下表，改 strategy.json 即改規則。")
    L.append("")
    L.append("## 規則")
    L.append("")
    mf, rl, en = cfg["macd_fade"], cfg["rsi_lower_highs"], cfg["entry"]
    L.append(f"- 退場 ＝ MACD 退潮（{mf['mode']}，連 {mf.get('bars','—')} 根"
             f"{'，自正值起' if mf.get('require_positive_start') else ''}）**且** RSI 一波比一波低"
             f"（pivot {rl['pivot_left']}/{rl['pivot_right']}，前峰 ≥ {rl['min_peak_rsi']}，後峰確認 ≤ {rl['max_age_bars']} 根內"
             f"{'，且價格創高' if rl.get('require_price_higher') else ''}）")
    L.append(f"- 進場 ＝ 回到 {cfg.get('ma_labels',{}).get(str(cfg['support_ma']), 'ma'+str(cfg['support_ma']))}（{en['mode']}，容忍 {en['touch_tolerance_pct']}%，"
             f"{'用最低價' if en['use_low'] else '用收盤'}觸線）")
    xc = cfg.get("exit", {})
    w = int(xc.get("macd_within_bars", 1) or 1)
    L.append(f"- 兩條件配對：{'同一根同時成立（原始規則）' if w == 1 else f'RSI 條件成立當下、MACD 退潮在最近 {w} 根內出現過即可（放寬）'}")
    if xc.get("stop_below_ma"):
        L.append(f"- ⚠ 另開停損：收盤跌破 ma{int(xc['stop_below_ma'])} 即出場（**非原始規則**，是選用項）")
    else:
        L.append("- 無停損：進場後若沒先漲出一波（MACD 柱未回正、RSI 波峰不過 50），這套規則不會叫你走——回撤全吃。")
    L.append(f"- MACD({cfg['macd']['fast']},{cfg['macd']['slow']},{cfg['macd']['signal']})、RSI({cfg['rsi']['period']})、均線 {cfg['ma_windows']}")
    L.append("")
    L.append("## 績效")
    L.append("")
    L.append("| 指標 | 策略 | 買進持有（同區間） |")
    L.append("|---|---:|---:|")
    for k, lab in [("total_return_pct", "總報酬 %"), ("cagr_pct", "年化 %"), ("max_drawdown_pct", "最大回撤 %"),
                   ("exposure_pct", "持有時間比 %"), ("trades_closed", "完成交易數"), ("win_rate_pct", "勝率 %"),
                   ("avg_trade_ret_pct", "平均每筆 %"), ("final_equity", "期末權益")]:
        L.append(f"| {lab} | {_fmt(m.get(k), 2 if 'pct' in k else 0)} | {_fmt(b.get(k), 2 if 'pct' in k else 0)} |")
    L.append("")
    L.append(f"樣本：{m.get('bars')} 根 K、{m.get('years')} 年、{m.get('trades_closed')} 筆完成交易。"
             f"**交易筆數少時任何勝率／年化都只是這幾筆的描述，不是規則的統計性質。**")
    L.append("")
    L.append("## 交易明細")
    L.append("")
    tf = res.trades_frame()
    if tf.empty:
        L.append("（無交易）")
    else:
        L.append("| # | 進場日 | 進場價 | 出場日 | 出場價 | 持有根數 | 報酬 % | 出場理由 |")
        L.append("|--:|---|---:|---|---:|--:|---:|---|")
        for i, r in tf.iterrows():
            L.append(f"| {i+1} | {pd.Timestamp(r['entry_date']):%Y-%m-%d} | {_fmt(float(r['entry_price']),0)} | "
                     f"{pd.Timestamp(r['exit_date']):%Y-%m-%d} | {_fmt(float(r['exit_price']),0)} | {int(r['bars'])} | {_fmt(r['ret_pct'],2)} | {r['reason']} |"
                     if pd.notna(r["exit_date"]) else
                     f"| {i+1} | {pd.Timestamp(r['entry_date']):%Y-%m-%d} | {_fmt(float(r['entry_price']),0)} | （持有中） | — | — | — | {r['reason']} |")
    L.append("")
    L.append(status_block(res.frame, cfg, timeframe))
    L.append("")
    L.append("## 已知限制")
    L.append("")
    L.append(f"- RSI 波峰要等右側 {rl['pivot_right']} 根走完才確認：月線＝晚 {rl['pivot_right']} 個月知道。這是不偷看未來的代價，不是 bug。")
    L.append(f"- 均線以年設定、依時間框架換算根數（本報告 {cfg['ma_windows']} 根）；資料不夠長的線整欄為空，不補。")
    L.append("- 指數不能直接買賣；費用與滑價依你實際標的（0050／期貨）自填 `execution.fee_bps`。")
    L.append("- 只有收盤價的資料來源，「觸線」用收盤代最低價，會少抓盤中觸線。")
    return "\n".join(L)


def write_outputs(res: Result, outdir: Path, stem: str, md: str) -> dict[str, Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    paths = {}
    paths["report"] = outdir / f"{stem}.md"
    paths["report"].write_text(md, encoding="utf-8")
    paths["signals"] = outdir / f"{stem}_signals.csv"
    res.frame.to_csv(paths["signals"], index_label="date", float_format="%.4f")
    paths["trades"] = outdir / f"{stem}_trades.csv"
    res.trades_frame().to_csv(paths["trades"], index=False)
    paths["metrics"] = outdir / f"{stem}_metrics.json"
    paths["metrics"].write_text(json.dumps({"strategy": res.metrics, "buy_and_hold": res.benchmark, "config": res.config},
                                           ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return paths
