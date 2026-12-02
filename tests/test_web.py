import json
import threading
import urllib.error
import urllib.request

import pandas as pd
import pytest

from aimake_taiex import data, signals
from aimake_taiex.synth import synthetic_daily
from aimake_taiex.web import server as web


@pytest.fixture(scope="module")
def cache(tmp_path_factory):
    d = tmp_path_factory.mktemp("c")
    daily = synthetic_daily(start="2000-01-03", end="2026-11-21", seed=5)
    p = data.save_cache(daily, d / "taiex_daily.csv")
    cfg = d / "strategy.json"
    cfg.write_text(json.dumps({"timeframes": {"D": {"ma": [20, 60], "support": 60}}}), encoding="utf-8")
    return p, cfg


def test_parse_params_overrides_only_given_keys():
    cfg = signals.load_config(None)
    out, tf = web._parse_params({"tf": ["w"], "ma": ["52,260"], "support": ["260"], "macd": ["8,21,5"], "within": ["3"], "stop": [""]}, cfg)
    assert tf == "W" and out["ma_windows"] == [52, 260] and out["support_ma"] == 260
    assert out["macd"] == {"fast": 8, "slow": 21, "signal": 5}
    assert out["exit"]["macd_within_bars"] == 3 and out["exit"]["stop_below_ma"] is None
    assert out["rsi"]["period"] == 14  # 沒給就維持預設
    with pytest.raises(ValueError):
        web._parse_params({"tf": ["X"]}, signals.load_config(None))


def test_compute_series_shape_and_markers(cache):
    p, _ = cache
    daily = data.load_cache(p)
    cfg, tf = web._parse_params({"tf": ["M"]}, signals.load_config(None))
    out = web.compute_series(daily, cfg, tf)
    n = len(out["time"])
    assert n == len(out["bars"]) == len(out["rsi"]) == len(out["macd"]["hist"]) == len(out["flags"]["position"])
    assert set(out["ma"]) == {"60", "120", "240"}
    # NaN 必須變 None（JSON 才合法）
    json.dumps(out)
    assert out["ma"]["240"][0] is None
    # 進出場箭頭數 ＝ 部位變化次數
    pos = pd.Series(out["flags"]["position"]).fillna(0)
    assert len(out["markers"]) == int((pos.diff().fillna(pos.iloc[0]) != 0).sum())
    assert out["status"]["date"] == out["time"][-1]
    assert "coverage" in out and "synthetic" in out["coverage"]


def test_save_timeframe_validates_and_writes(cache, tmp_path):
    p, cfg = cache
    st = web.State(p, cfg)
    r = web.save_timeframe(st, "m", [120, 60], 60)
    assert r["ma"] == [60, 120] and json.loads(cfg.read_text())["timeframes"]["M"] == {"ma": [60, 120], "support": 60}
    assert json.loads(cfg.read_text())["timeframes"]["D"]["ma"] == [20, 60]  # 別的框架不動
    with pytest.raises(ValueError):
        web.save_timeframe(st, "M", [60, 120], 240)  # support 不在 ma 裡
    with pytest.raises(PermissionError):
        web.save_timeframe(web.State(p, None), "M", [60], 60)


def test_http_roundtrip(cache, tmp_path):
    p, _ = cache
    cfg = tmp_path / "s.json"   # 自己的設定檔，不吃上一個測試寫過的
    cfg.write_text(json.dumps({"timeframes": {"D": {"ma": [20, 60], "support": 60}}}), encoding="utf-8")
    srv = web.make_server("127.0.0.1", 0, p, cfg)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
    try:
        def get(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8")) if r.headers.get_content_type() == "application/json" else r.read()
        s, c = get("/api/config")
        assert s == 200 and c["timeframes"]["D"]["support"] == 60 and c["timeframes"]["M"]["ma"] == [60, 120, 240]
        s, d = get("/api/series?tf=D&ma=20,60&support=60")
        assert s == 200 and d["params"]["ma"] == [20, 60]
        s, html = get("/")
        assert s == 200 and b"lightweight-charts" in html
        s, js = get("/static/app.js")
        assert s == 200 and b"/api/series" in js
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/series?tf=Q", timeout=10)
            assert False, "should 400"
        except urllib.error.HTTPError as e:
            assert e.code == 400 and "tf" in json.loads(e.read())["error"]
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/static/../strategy.json", timeout=10)
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        srv.shutdown(); srv.server_close()


# ── 定期定額頁 ─────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def etf_server(tmp_path_factory):
    import numpy as np
    from aimake_taiex import etf_data
    d = tmp_path_factory.mktemp("w")
    daily = synthetic_daily(start="2010-01-04", end="2026-11-21", seed=9)
    p = data.save_cache(daily, d / "taiex_daily.csv")
    root = d / "etf"; root.mkdir()
    px = daily[["open", "high", "low", "close"]].copy() / 100
    px["volume"] = 1000
    px.to_csv(root / "9999_daily.csv", index_label="date")
    div = pd.DataFrame({"cash": [1.0, 1.5]}, index=pd.to_datetime(["2015-07-20", "2020-07-20"]))
    div = div[div.index.isin(px.index)] if div.index.isin(px.index).all() else div
    div.to_csv(root / "9999_div.csv", index_label="date")
    srv = web.make_server("127.0.0.1", 0, p, None)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield srv, root
    srv.shutdown()


def _get_json(srv, path):
    url = f"http://127.0.0.1:{srv.server_address[1]}{path}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_dca_api_equals_engine(etf_server):
    """網頁數字＝命令列數字：同一組參數直接跑 dca.run，指標逐項相同。"""
    from aimake_taiex import dca, etf_data
    srv, root = etf_server
    code, st = _get_json(srv, "/api/dca?code=9999&amount=5000&day=10&start=2012-03&fee_discount=0.5&reinvest=0")
    assert code == 200
    daily, div = etf_data.load("9999", root)
    p = dca.DcaParams(amount=5000, day=10, start="2012-03", fee_discount=0.5, reinvest=False)
    m = dca.run(daily, div, [], p).metrics
    for k in ("invested", "final_value", "shares", "xirr", "simple_annual", "max_dd", "dividends_total"):
        assert st["metrics"][k] == pytest.approx(m[k]), k
    assert st["cli"] == "python -m aimake_taiex dca --code 9999 --amount 5000 --day 10 --start 2012-03 --no-reinvest --fee-discount 0.5"
    assert len(st["series"]["time"]) == len(st["series"]["value"]) == len(st["series"]["value_nodiv"])


def test_dca_api_codes_and_rejections(etf_server):
    srv, _ = etf_server
    assert _get_json(srv, "/api/dca/codes") == (200, {"codes": ["9999"]})
    for bad in ("/api/dca?code=0050", "/api/dca?code=../x", "/api/dca?code=9999&day=31",
                "/api/dca?code=9999&amount=abc", "/api/dca?code=9999&start=2012", "/api/dca?code=9999&fee_rate=0.5",
                "/api/dca?code=9999&reinvest=maybe", "/api/dca?code=9999&start=2001-01"):
        code, body = _get_json(srv, bad)
        assert code == 400 and body["error"], bad


def test_dca_page_served(etf_server):
    srv, _ = etf_server
    with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/dca", timeout=10) as r:
        html = r.read().decode("utf-8")
    assert "定期定額" in html and "/static/dca.js" in html


def test_read_only_refuses_save_with_403_and_leaves_config(cache):
    p, cfg = cache
    before = cfg.read_text()
    st = web.State(p, cfg, read_only=True)
    with pytest.raises(PermissionError):
        web.save_timeframe(st, "M", [60, 120], 60)
    assert cfg.read_text() == before
    assert web.config_payload(st)["read_only"] is True
    srv = web.make_server("127.0.0.1", 0, p, cfg, read_only=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    try:
        port = srv.server_address[1]
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/config/timeframes", method="POST",
                                     data=json.dumps({"tf": "M", "ma": [60, 120], "support": 60}).encode(),
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(req, timeout=5)
        assert ei.value.code == 403
        assert cfg.read_text() == before
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=5) as r:
            assert json.loads(r.read())["read_only"] is True
    finally:
        srv.shutdown(); srv.server_close()


def test_default_server_is_not_read_only(cache):
    p, cfg = cache
    assert web.config_payload(web.State(p, cfg))["read_only"] is False


# ── 積木規則頁 ────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def rules_server(cache):
    p, cfg = cache
    srv = web.make_server("127.0.0.1", 0, p, cfg, read_only=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield srv
    srv.shutdown()


def test_rules_api_original_equals_series_engine(rules_server):
    """網頁的積木原規則＝指數規則頁（backtest）同一條權益曲線。"""
    code, r = _get_json(rules_server, "/api/rules?tf=M&a=original&b=")
    assert code == 200 and len(r["sheets"]) == 1
    code, s = _get_json(rules_server, "/api/series?tf=M")
    assert code == 200
    assert r["time"] == s["time"]
    assert r["sheets"][0]["equity"] == pytest.approx(s["equity"]["strategy"], nan_ok=True)
    assert r["benchmark"]["equity"] == pytest.approx(s["equity"]["benchmark"], nan_ok=True)
    assert "全部賣出" in r["sheets"][0]["lines"][0]


def test_rules_api_accepts_json_spec_and_defaults_b(rules_server):
    import urllib.parse
    spec = {"name": "RSI 試試", "rules": [{"do": "sell", "to": 0.5, "when": {"is": "rsi_level", "op": ">=", "value": 75}},
                                         {"do": "buy", "to": 1, "when": {"is": "rsi_level", "op": "<=", "value": 40}}]}
    code, r = _get_json(rules_server, "/api/rules?tf=W&a=" + urllib.parse.quote(json.dumps(spec)))
    assert code == 200 and r["tf"] == "W"
    assert [x["name"] for x in r["sheets"]] == ["RSI 試試"]
    assert r["sheets"][0]["lines"][0].startswith("1. 當 RSI >= 75")
    code, r = _get_json(rules_server, "/api/rules/presets")
    assert code == 200 and {"original", "gap60_half"} <= {p["id"] for p in r["presets"]} and "ma_gap" in r["atoms"]


def test_rules_api_rejects_bad_input(rules_server):
    import urllib.parse
    for bad in ("/api/rules?a=../strategy", "/api/rules?a=nope", "/api/rules?a=%7Bbroken",
                "/api/rules?tf=D", "/api/rules?a=" + urllib.parse.quote('{"rules":[{"do":"buy","to":2,"when":{"is":"macd_fade"}}]}'),
                "/api/rules?a=" + urllib.parse.quote('{"rules":[]}' + " " * 9000)):
        code, body = _get_json(rules_server, bad)
        assert code == 400 and body["error"], bad


def test_rules_page_served_and_linked(rules_server):
    base = f"http://127.0.0.1:{rules_server.server_address[1]}"
    with urllib.request.urlopen(base + "/rules", timeout=10) as r:
        html = r.read().decode("utf-8")
    assert "積木規則" in html and "/static/rules.js" in html
    for page in ("/", "/dca"):
        with urllib.request.urlopen(base + page, timeout=10) as r:
            assert 'href="/rules"' in r.read().decode("utf-8")
