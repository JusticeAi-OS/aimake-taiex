"""瀏覽器介面的後端：純標準庫 http.server，零框架依賴。

路由：
  GET  /                      頁面
  GET  /static/<f>            內嵌資產（lightweight-charts、app.js、css）
  GET  /api/config            預設參數（各框架解析後的均線根數＋指標參數）＋資料覆蓋率
  GET  /api/series?tf=M&...   用查詢參數跑同一套引擎（signals→backtest），回 K 棒／指標／訊號／績效
  POST /api/config/timeframes 把某框架的均線根數寫回 strategy.json 的 timeframes 區（只寫範圍，不寫定義）

介面原則（抄自鬼屋憲法，這裡同樣適用）：介面只改「範圍」參數，不得產生只有介面知道的狀態；
每個參數都能在 CLI 用 strategy.json 重現。引擎只有一份——頁面上看到的數字和 `backtest` 出的報表同源。
預設只綁 127.0.0.1；要對外（你的 VPS）用 --host 0.0.0.0 並自己擋在反向代理／隧道後面，本服務沒有登入。
"""
from __future__ import annotations

import json
import math
import mimetypes
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pandas as pd

from .. import backtest, data, signals
from ..indicators import resample_ohlc
from ..report import bar_is_complete

STATIC = Path(__file__).parent / "static"


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(v, (pd.Timestamp,)):
        return v.strftime("%Y-%m-%d")
    if hasattr(v, "item"):
        try:
            return _clean(v.item())
        except Exception:
            return str(v)
    return v


class State:
    """資料與設定的擁有者：daily 快取（mtime 變了就重讀）＋ strategy.json 路徑。"""

    def __init__(self, cache: Path, config: Path | None):
        self.cache = Path(cache)
        self.config = Path(config) if config else None
        self._daily: pd.DataFrame | None = None
        self._mtime: float | None = None
        self.lock = threading.Lock()

    def daily(self) -> pd.DataFrame:
        with self.lock:
            mt = self.cache.stat().st_mtime if self.cache.exists() else None
            if mt is None:
                raise FileNotFoundError(f"沒有資料快取 {self.cache}；先跑 aimake-taiex fetch")
            if self._daily is None or mt != self._mtime:
                self._daily = data.load_cache(self.cache)
                self._mtime = mt
            return self._daily

    def base_config(self) -> dict[str, Any]:
        return signals.load_config(self.config)


def _parse_params(q: dict[str, list[str]], cfg: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """查詢參數 → cfg（就地覆寫）。沒給的參數維持 strategy.json／預設。"""
    g = lambda k, d=None: (q.get(k) or [d])[0]
    tf = (g("tf", cfg.get("timeframe", "M")) or "M").upper()[0]
    if tf not in ("D", "W", "M"):
        raise ValueError(f"tf 必須是 D/W/M，收到 {tf!r}")
    ma = g("ma")
    sup = g("support")
    if ma:
        cfg["ma_windows"] = [int(x) for x in ma.split(",") if x.strip()]
        cfg["support_ma"] = int(sup) if sup else cfg["ma_windows"][0]
        cfg["ma_labels"] = {}
    elif sup:
        signals.resolve_windows(cfg, tf)
        cfg["support_ma"] = int(sup)
    if g("macd"):
        f, s_, sg_ = [int(x) for x in g("macd").split(",")]
        cfg["macd"] = {"fast": f, "slow": s_, "signal": sg_}
    if g("rsi"):
        cfg["rsi"] = {"period": int(g("rsi"))}
    if g("fade_mode"):
        cfg["macd_fade"]["mode"] = g("fade_mode")
    if g("fade_bars"):
        cfg["macd_fade"]["bars"] = int(g("fade_bars"))
    if g("fade_pos") is not None and g("fade_pos") != "":
        cfg["macd_fade"]["require_positive_start"] = g("fade_pos") in ("1", "true", "on")
    if g("pivot"):
        l, r = [int(x) for x in g("pivot").split(",")]
        cfg["rsi_lower_highs"].update({"pivot_left": l, "pivot_right": r})
    if g("min_peak"):
        cfg["rsi_lower_highs"]["min_peak_rsi"] = float(g("min_peak"))
    if g("max_age"):
        cfg["rsi_lower_highs"]["max_age_bars"] = int(g("max_age"))
    if g("price_higher") not in (None, ""):
        cfg["rsi_lower_highs"]["require_price_higher"] = g("price_higher") in ("1", "true", "on")
    if g("within"):
        cfg["exit"]["macd_within_bars"] = int(g("within"))
    if g("stop") not in (None,):
        cfg["exit"]["stop_below_ma"] = int(g("stop")) if g("stop") else None
    if g("entry_mode"):
        cfg["entry"]["mode"] = g("entry_mode")
    if g("tol"):
        cfg["entry"]["touch_tolerance_pct"] = float(g("tol"))
    if g("fill"):
        cfg["execution"]["fill"] = g("fill")
    if g("fee"):
        cfg["execution"]["fee_bps"] = float(g("fee"))
    return cfg, tf


def compute_series(daily: pd.DataFrame, cfg: dict[str, Any], tf: str) -> dict[str, Any]:
    signals.resolve_windows(cfg, tf)
    bars = resample_ohlc(daily, tf)
    sig = signals.compute(bars, cfg)
    res = backtest.run(sig, cfg)
    f = res.frame
    t = [d.strftime("%Y-%m-%d") for d in f.index]

    def col(name):
        return [_clean(x) for x in f[name].tolist()] if name in f else None

    markers = []
    pos = f["position"].fillna(0).astype(int)
    for d, delta in pos.diff().fillna(pos.iloc[0] if len(pos) else 0).items():
        if delta == 1:
            markers.append({"time": d.strftime("%Y-%m-%d"), "position": "belowBar", "color": "#1a9850", "shape": "arrowUp", "text": "進"})
        elif delta == -1:
            markers.append({"time": d.strftime("%Y-%m-%d"), "position": "aboveBar", "color": "#d73027", "shape": "arrowDown", "text": "出"})
    last = f.iloc[-1]
    sup = int(cfg["support_ma"])
    status = {
        "date": t[-1],
        "close": _clean(last["close"]),
        "complete": bar_is_complete(f.index[-1], tf),
        "position": int(last.get("position", 0)),
        "pending_order": str(last.get("pending_order", "") or ""),
        "ma": [{"window": int(w), "label": cfg["ma_labels"].get(str(int(w)), f"ma{int(w)}"), "value": _clean(last.get(f"ma{int(w)}")),
                "rel_pct": _clean((float(last["close"]) / float(last[f"ma{int(w)}"]) - 1) * 100) if pd.notna(last.get(f"ma{int(w)}")) else None}
               for w in cfg["ma_windows"]],
        "macd_fading": bool(last["macd_fading"]), "macd_hist": _clean(last["macd_hist"]),
        "macd_dif": _clean(last["macd_dif"]), "macd_dea": _clean(last["macd_dea"]),
        "rsi": _clean(last["rsi"]), "rsi_lower_highs": bool(last["rsi_lower_highs"]),
        "rsi_peak_prev": _clean(last.get("rsi_peak_prev")), "rsi_peak_last": _clean(last.get("rsi_peak_last")),
        "exit_signal": bool(last["exit_signal"]), "entry_signal": bool(last["entry_signal"]),
        "support_label": cfg["ma_labels"].get(str(sup), f"ma{sup}"),
    }
    trades = []
    for tr in res.trades:
        trades.append({"entry_date": _clean(tr.entry_date), "entry_price": _clean(tr.entry_price),
                       "exit_date": _clean(tr.exit_date), "exit_price": _clean(tr.exit_price),
                       "bars": tr.bars, "reason": tr.reason, "ret_pct": None if tr.ret is None else round(tr.ret * 100, 2)})
    return {
        "tf": tf,
        "coverage": data.coverage(daily),
        "params": {"ma": cfg["ma_windows"], "support": sup, "labels": cfg["ma_labels"], "macd": cfg["macd"], "rsi": cfg["rsi"],
                   "macd_fade": cfg["macd_fade"], "rsi_lower_highs": cfg["rsi_lower_highs"], "exit": cfg["exit"],
                   "entry": cfg["entry"], "execution": cfg["execution"]},
        "time": t,
        "bars": [{"time": ti, "open": _clean(o), "high": _clean(h), "low": _clean(l), "close": _clean(c)}
                 for ti, o, h, l, c in zip(t, f["open"], f["high"], f["low"], f["close"])],
        "ma": {str(int(w)): col(f"ma{int(w)}") for w in cfg["ma_windows"]},
        "macd": {"dif": col("macd_dif"), "dea": col("macd_dea"), "hist": col("macd_hist")},
        "rsi": col("rsi"),
        "flags": {"macd_fading": col("macd_fading"), "rsi_lower_highs": col("rsi_lower_highs"),
                  "exit_signal": col("exit_signal"), "entry_signal": col("entry_signal"), "position": col("position")},
        "equity": {"strategy": col("equity"), "benchmark": col("benchmark_equity")},
        "markers": markers,
        "metrics": {k: _clean(v) for k, v in res.metrics.items()},
        "benchmark": {k: _clean(v) for k, v in res.benchmark.items()},
        "trades": trades,
        "status": status,
    }


def config_payload(state: State) -> dict[str, Any]:
    base = state.base_config()
    out = {"timeframes": {}, "macd": base["macd"], "rsi": base["rsi"], "macd_fade": base["macd_fade"],
           "rsi_lower_highs": base["rsi_lower_highs"], "exit": base["exit"], "entry": base["entry"],
           "execution": base["execution"], "config_path": str(state.config) if state.config else None}
    for tf in ("D", "W", "M"):
        c = signals.resolve_windows(json.loads(json.dumps(base)), tf)
        out["timeframes"][tf] = {"ma": c["ma_windows"], "support": c["support_ma"], "labels": c["ma_labels"]}
    try:
        d = state.daily()
        out["coverage"] = data.coverage(d)
        out["data_last"] = d.index.max().strftime("%Y-%m-%d")
    except FileNotFoundError as e:
        out["coverage"] = str(e)
        out["data_last"] = None
    return out


def save_timeframe(state: State, tf: str, ma: list[int], support: int) -> dict[str, Any]:
    if state.config is None:
        raise PermissionError("伺服器沒有帶 --config，無處可存；用 --config strategy.json 啟動")
    tf = tf.upper()[0]
    if tf not in ("D", "W", "M"):
        raise ValueError("tf 必須是 D/W/M")
    ma = sorted({int(x) for x in ma})
    if not ma or int(support) not in ma:
        raise ValueError("support 必須是 ma 裡的其中一個")
    raw = json.loads(state.config.read_text(encoding="utf-8")) if state.config.exists() else {}
    raw.setdefault("timeframes", {})[tf] = {"ma": ma, "support": int(support)}
    state.config.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"saved": True, "tf": tf, "ma": ma, "support": int(support), "path": str(state.config)}


class Handler(BaseHTTPRequestHandler):
    state: State  # 由 make_server 注入

    def log_message(self, fmt, *args):  # 安靜一點；錯誤仍會走 stderr
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Any):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif u.path.startswith("/static/"):
                name = Path(u.path[len("/static/"):]).name  # 只取檔名，不讓 .. 出門
                p = STATIC / name
                if not p.exists():
                    return self._json(404, {"error": "not found"})
                ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith("javascript"):
                    ctype += "; charset=utf-8"
                self._send(200, p.read_bytes(), ctype)
            elif u.path == "/api/config":
                self._json(200, config_payload(self.state))
            elif u.path == "/api/series":
                cfg, tf = _parse_params(q, self.state.base_config())
                self._json(200, compute_series(self.state.daily(), cfg, tf))
            else:
                self._json(404, {"error": "not found"})
        except (ValueError, KeyError) as e:
            self._json(400, {"error": str(e)})
        except FileNotFoundError as e:
            self._json(503, {"error": str(e)})
        except Exception as e:  # 最外層：回 500 帶訊息，不讓一條壞請求殺掉伺服器
            self._json(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        try:
            if u.path == "/api/config/timeframes":
                self._json(200, save_timeframe(self.state, body["tf"], body["ma"], body["support"]))
            else:
                self._json(404, {"error": "not found"})
        except (ValueError, KeyError, PermissionError) as e:
            self._json(400, {"error": str(e)})


def make_server(host: str, port: int, cache: Path, config: Path | None) -> ThreadingHTTPServer:
    st = State(cache, config)
    H = type("BoundHandler", (Handler,), {"state": st})
    return ThreadingHTTPServer((host, port), H)


def serve(host: str, port: int, cache: Path, config: Path | None) -> None:
    srv = make_server(host, port, cache, config)
    print(f"aimake-taiex web → http://{host}:{port}/   （Ctrl+C 停）")
    print(f"  資料 {cache}；設定 {config or '（內建預設，無法存檔）'}")
    if host not in ("127.0.0.1", "localhost"):
        print("  ⚠ 綁在非本機介面：本服務沒有登入，請放在反向代理／隧道後面")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
