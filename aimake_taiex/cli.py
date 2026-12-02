"""CLI 入口。

  aimake-taiex fetch   [--source twse|stooq|yahoo|csv] [--csv 檔] [--since YYYY-MM-DD] [--pause 秒]
  aimake-taiex status  [--tf M|W] [--config strategy.json]       # 最新一根的狀態（不回測）
  aimake-taiex backtest [--tf M|W] [--config strategy.json] [--png] [--outdir output]
  aimake-taiex demo    [--tf M|W] [--png]                         # 合成資料跑完整管線
  aimake-taiex risk    [--tf M] [--support 60] [--horizons 12,36,60] [--tol 0]   # 買在支撐線以下之後會怎樣
  aimake-taiex fetch-etf --code 0050 [--via urllib|curl]          # 證交所個股日資料＋配息（原始價、2010 起）
  aimake-taiex dca     --code 0050 [--amount 10000 | --shares 10] [--day 6] [--start 2010-01] [--end YYYY-MM-DD]
                       [--no-reinvest] [--fractional] [--fee-rate 0.001425] [--fee-discount 1] [--min-fee 1]
  aimake-taiex rules   original gap60_half [--tf M]               # 積木規則單並排回測（rules/*.json）
  aimake-taiex web     [--host 127.0.0.1] [--port 8014] [--config strategy.json] [--cache data/taiex_daily.csv] [--read-only]
  aimake-taiex selftest                                           # 等同 pytest -q tests/

python -m aimake_taiex ... 亦可。
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

from . import __version__, backtest, data, report, signals
from .indicators import resample_ohlc

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _load_daily(args) -> pd.DataFrame:
    if getattr(args, "csv", None) and getattr(args, "source", None) in (None, "csv"):
        return data.import_csv(args.csv)
    df = data.load_cache(Path(args.cache))
    if df is None or df.empty:
        raise SystemExit(f"沒有快取 {args.cache}。先跑：aimake-taiex fetch --source twse（或 stooq／yahoo／csv）")
    return df


def _pipeline(daily: pd.DataFrame, tf: str, cfg: dict):
    signals.resolve_windows(cfg, tf)
    bars = resample_ohlc(daily, tf)
    sig = signals.compute(bars, cfg)
    res = backtest.run(sig, cfg)
    return bars, sig, res


def cmd_fetch(args) -> int:
    data.fetch(args.source, csv_path=args.csv, since=args.since, pause=args.pause, cache=Path(args.cache))
    return 0


def cmd_status(args) -> int:
    cfg = signals.load_config(args.config)
    daily = _load_daily(args)
    bars, sig, res = _pipeline(daily, args.tf, cfg)
    print(data.coverage(daily))
    print(report.status_block(res.frame, cfg, args.tf))
    return 0


def _run_and_write(daily: pd.DataFrame, args, cfg: dict, stem_prefix: str) -> int:
    bars, sig, res = _pipeline(daily, args.tf, cfg)
    cov = data.coverage(daily)
    md = report.to_markdown(res, cov, args.tf)
    stem = f"{datetime.now():%Y%m%d}_{stem_prefix}_{args.tf.upper()}"
    paths = report.write_outputs(res, Path(args.outdir), stem, md)
    if args.png:
        from .plot import plot
        paths["png"] = plot(res.frame, cfg, Path(args.outdir) / f"{stem}.png",
                            title=f"{stem_prefix} {args.tf.upper()} - SMA / MACD / RSI")
    print(cov)
    print(md.split("## 規則")[0].strip())
    m, b = res.metrics, res.benchmark
    print(f"\n策略  總報酬 {m.get('total_return_pct')}%  年化 {m.get('cagr_pct')}%  MDD {m.get('max_drawdown_pct')}%  "
          f"持有比 {m.get('exposure_pct')}%  交易 {m.get('trades_closed')} 筆")
    print(f"買持  總報酬 {b.get('total_return_pct')}%  年化 {b.get('cagr_pct')}%  MDD {b.get('max_drawdown_pct')}%")
    print("\n" + report.status_block(res.frame, cfg, args.tf))
    print("\n輸出：")
    for k, p in paths.items():
        print(f"  {k:8s} {p}")
    return 0


def cmd_backtest(args) -> int:
    cfg = signals.load_config(args.config)
    daily = _load_daily(args)
    return _run_and_write(daily, args, cfg, "TAIEX")


def cmd_demo(args) -> int:
    from .synth import synthetic_daily
    cfg = signals.load_config(args.config)
    daily = synthetic_daily(seed=args.seed)
    print("⚠ 合成資料 demo：數字沒有任何現實意義，只證明管線會跑。")
    return _run_and_write(daily, args, cfg, "SYNTH")


def cmd_risk(args) -> int:
    from . import risk
    cfg = signals.load_config(args.config)
    signals.resolve_windows(cfg, args.tf)
    daily = _load_daily(args)
    bars = resample_ohlc(daily, args.tf)
    support = int(args.support) if args.support else int(cfg["support_ma"])
    hs = tuple(int(x) for x in args.horizons.split(","))
    res = risk.study(bars, support, hs, tol_pct=float(args.tol))
    unit = {"M": "月", "W": "週", "D": "日"}[args.tf.upper()[0]]
    label = cfg["ma_labels"].get(str(support), f"{support}{unit}線")
    md = risk.to_markdown(res, unit, data.coverage(daily), label)
    stem = f"{datetime.now():%Y%m%d}_{args.label}_risk_{args.tf.upper()}_ma{support}"
    out = Path(args.outdir); out.mkdir(parents=True, exist_ok=True)
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    res["rows"].to_csv(out / f"{stem}.csv", index=False, float_format="%.2f")
    print(md)
    print(f"\n輸出：{out / (stem + '.md')}、{out / (stem + '.csv')}")
    return 0


def cmd_fetch_etf(args) -> int:
    from . import etf_data
    etf_data.fetch(args.code, via=args.via, pause=args.pause)
    return 0


def cmd_dca(args) -> int:
    from . import dca, etf_data
    daily, div = etf_data.load(args.code)
    if daily is None or daily.empty:
        raise SystemExit(f"沒有 {args.code} 的資料。先跑：aimake-taiex fetch-etf --code {args.code}")
    p = dca.DcaParams(amount=None if args.shares else args.amount, shares=args.shares, day=args.day,
                      start=args.start, end=args.end, reinvest=not args.no_reinvest, fractional=args.fractional,
                      price_field=args.price, fee_rate=args.fee_rate, fee_discount=args.fee_discount, min_fee=args.min_fee)
    splits = etf_data.splits_for(args.code)
    with_div = dca.run(daily, div, splits, p)
    no_div = dca.run(daily, None, splits, p)
    md = dca.to_markdown(args.code, etf_data.coverage(args.code, daily, div), with_div, no_div)
    out = Path(args.outdir); out.mkdir(parents=True, exist_ok=True)
    how = f"{int(p.amount)}" if p.amount is not None else f"{p.shares:g}sh"
    stem = f"{datetime.now():%Y%m%d}_{args.code}_dca_{how}_d{p.day}_{p.start}"
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    with_div.buys.to_csv(out / f"{stem}_buys.csv", float_format="%.4f")
    with_div.daily.to_csv(out / f"{stem}_daily.csv", float_format="%.4f")
    print(md)
    print(f"輸出：{out / (stem + '.md')}、_buys.csv、_daily.csv")
    return 0


def cmd_rules(args) -> int:
    from . import blocks
    if not args.specs:
        print("rules/ 底下的規則單：" + ("、".join(blocks.list_specs()) or "（無）"))
        return 0
    cfg = signals.load_config(args.config)
    signals.resolve_windows(cfg, args.tf)
    daily = _load_daily(args)
    sig = signals.compute(resample_ohlc(daily, args.tf), cfg)
    try:
        results = [blocks.run(sig, cfg, blocks.load_spec(s)) for s in args.specs]
    except blocks.RuleError as e:
        raise SystemExit(f"規則單有錯：{e}")
    md = blocks.compare_markdown(results, data.coverage(daily), args.tf.upper(), cfg)
    out = Path(args.outdir); out.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d}_TAIEX_rules_{args.tf.upper()}_" + "_vs_".join(Path(s).stem for s in args.specs)
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"\n輸出：{out / (stem + '.md')}")
    return 0


def cmd_web(args) -> int:
    from .web.server import serve
    serve(args.host, args.port, Path(args.cache), Path(args.config) if args.config else None,
          read_only=args.read_only)
    return 0


def cmd_selftest(args) -> int:
    import subprocess
    tests = Path(__file__).resolve().parent.parent / "tests"
    return subprocess.call([sys.executable, "-m", "pytest", "-q", str(tests)])


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aimake-taiex", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, with_source=False):
        sp.add_argument("--tf", default="M", choices=["M", "W", "D", "m", "w", "d"], help="時間框架：M 月（預設）／W 週／D 日")
        sp.add_argument("--config", default=None, help="strategy.json（缺＝內建預設）")
        sp.add_argument("--cache", default=str(data.CACHE), help="日資料快取 CSV")
        sp.add_argument("--csv", default=None, help="直接用這個 CSV 當日資料（不讀快取）")
        sp.add_argument("--outdir", default="output")
        sp.add_argument("--png", action="store_true", help="另存圖（需 matplotlib）")

    f = sub.add_parser("fetch", help="抓日資料進快取")
    f.add_argument("--source", default="twse", choices=["twse", "stooq", "yahoo", "csv"])
    f.add_argument("--csv", default=None)
    f.add_argument("--since", default=None, help="twse 起抓年月日（預設：有快取就增量、沒有就 1999-01-01）")
    f.add_argument("--pause", type=float, default=3.0, help="twse 每請求間隔秒")
    f.add_argument("--cache", default=str(data.CACHE))
    f.set_defaults(func=cmd_fetch)

    s = sub.add_parser("status", help="最新狀態")
    common(s)
    s.set_defaults(func=cmd_status)

    b = sub.add_parser("backtest", help="回測並出報表")
    common(b)
    b.set_defaults(func=cmd_backtest)

    d = sub.add_parser("demo", help="合成資料跑一遍")
    common(d)
    d.add_argument("--seed", type=int, default=7)
    d.set_defaults(func=cmd_demo)

    r = sub.add_parser("risk", help="買在支撐線以下之後會怎樣（條件式前瞻報酬／回撤／回本）")
    common(r)
    r.add_argument("--support", default=None, help="支撐線根數（預設＝strategy.json 該框架的 support）")
    r.add_argument("--horizons", default="12,36,60", help="前瞻根數，逗號分隔")
    r.add_argument("--tol", default="0", help="容忍 %%：收盤 ≤ 線×(1+tol%%) 也算在線下")
    r.add_argument("--label", default="TAIEX", help="輸出檔名用的標的名")
    r.set_defaults(func=cmd_risk)

    fe = sub.add_parser("fetch-etf", help="證交所個股日資料＋現金配息（原始價格；2010 起）")
    fe.add_argument("--code", required=True, help="證券代號，例如 0050、006208")
    fe.add_argument("--via", default="urllib", choices=["urllib", "curl"],
                    help="傳輸：Python ≥3.13 遇到證交所憑證被拒時用 curl（憑證照驗）")
    fe.add_argument("--pause", type=float, default=3.0, help="每請求間隔秒")
    fe.set_defaults(func=cmd_fetch_etf)

    dc = sub.add_parser("dca", help="定期定額回測（含息、含分割、XIRR）")
    dc.add_argument("--code", required=True)
    g = dc.add_mutually_exclusive_group()
    g.add_argument("--amount", type=float, default=10000.0, help="每月扣款金額（元），預設 10000")
    g.add_argument("--shares", type=float, default=None, help="改成每月固定股數（定期定股）")
    dc.add_argument("--day", type=int, default=6, help="每月幾號扣款（1–28），非交易日順延")
    dc.add_argument("--start", default="2010-01", help="第一次扣款的年月 YYYY-MM")
    dc.add_argument("--end", default=None, help="估值日 YYYY-MM-DD（預設＝資料最後一天）")
    dc.add_argument("--no-reinvest", action="store_true", help="配息留現金，不再投入")
    dc.add_argument("--fractional", action="store_true", help="可買小數股（預設只買整股）")
    dc.add_argument("--price", default="close", choices=["close", "open"], help="成交價用收盤或開盤")
    dc.add_argument("--fee-rate", type=float, default=0.001425, help="手續費率（預設牌告 0.1425%%）")
    dc.add_argument("--fee-discount", type=float, default=1.0, help="手續費折扣，例如 0.28")
    dc.add_argument("--min-fee", type=float, default=1.0, help="最低手續費（元）")
    dc.add_argument("--outdir", default="output")
    dc.set_defaults(func=cmd_dca)

    ru = sub.add_parser("rules", help="積木規則單並排回測（rules/*.json；不給名字＝列出有哪些）")
    common(ru)
    ru.add_argument("specs", nargs="*", help="規則單：rules/ 底下的檔名（不含 .json）或檔案路徑")
    ru.set_defaults(func=cmd_rules)

    w = sub.add_parser("web", help="瀏覽器介面（日／週／月切換、均線可調）")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8014)
    w.add_argument("--config", default="strategy.json")
    w.add_argument("--cache", default=str(data.CACHE))
    w.add_argument("--read-only", action="store_true",
                   help="不准從頁面寫回 strategy.json（給別人看的對外版用）；參數仍可在頁面上試算")
    w.set_defaults(func=cmd_web)

    t = sub.add_parser("selftest", help="跑 tests/")
    t.set_defaults(func=cmd_selftest)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
