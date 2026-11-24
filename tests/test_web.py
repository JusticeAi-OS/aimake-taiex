import json
import threading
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
