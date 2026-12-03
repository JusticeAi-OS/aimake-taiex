/* aimake-taiex 前端：三個同步的圖（價格＋均線／MACD／RSI）、框架切換、鍵盤平移、每框架各自的設定。
   原則：頁面不算任何指標——全部問 /api/series，引擎只有一份。設定存 localStorage（每框架一份），
   「存成預設」才寫回 strategy.json（只寫均線根數那塊，其餘參數是本次查看用）。 */
(() => {
  const LC = window.LightweightCharts;
  const $ = (s) => document.querySelector(s);
  const state = { tf: 'M', defaults: null, data: null, charts: {}, series: {}, syncing: false };
  const LS = (tf) => 'aimake.params.' + tf;
  const MA_COLORS = ['#1f77b4', '#ff7f0e', '#2ca02c', '#9467bd', '#8c564b', '#e377c2'];

  // ── 圖表建立 ──────────────────────────────────────────────────────────
  const baseOpts = (extra) => Object.assign({
    layout: { background: { color: '#fff' }, textColor: '#333', fontSize: 11, attributionLogo: false },  // 出處改在頁尾一行（授權要求）
    grid: { vertLines: { color: '#f0f0f0' }, horzLines: { color: '#f0f0f0' } },
    rightPriceScale: { borderColor: '#ddd' },
    timeScale: { borderColor: '#ddd', rightOffset: 3, minBarSpacing: 2 },
    crosshair: { mode: LC.CrosshairMode.Normal },
    handleScroll: true, handleScale: true,
  }, extra || {});

  function buildCharts() {
    const price = LC.createChart($('#chart-price'), baseOpts({ rightPriceScale: { mode: LC.PriceScaleMode.Logarithmic, borderColor: '#ddd' } }));
    const macd = LC.createChart($('#chart-macd'), baseOpts({ timeScale: { visible: false } }));
    const rsi = LC.createChart($('#chart-rsi'), baseOpts({}));
    state.charts = { price, macd, rsi };
    state.series.candles = price.addCandlestickSeries({ upColor: '#d73027', downColor: '#1a9850', borderUpColor: '#d73027', borderDownColor: '#1a9850', wickUpColor: '#d73027', wickDownColor: '#1a9850' });
    state.series.ma = [];
    state.series.hist = macd.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false, base: 0 });
    state.series.dif = macd.addLineSeries({ color: '#1f77b4', lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    state.series.dea = macd.addLineSeries({ color: '#ff7f0e', lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    state.series.fade = macd.addLineSeries({ color: '#000', lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    state.series.rsi = rsi.addLineSeries({ color: '#9467bd', lineWidth: 1.2, priceLineVisible: false, lastValueVisible: true });
    state.series.lh = rsi.addLineSeries({ color: '#d73027', lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    [30, 50, 70].forEach((y) => state.series.rsi.createPriceLine({ price: y, color: '#ccc', lineWidth: 1, lineStyle: LC.LineStyle.Dotted, axisLabelVisible: false }));
    state.series.hist.createPriceLine({ price: 0, color: '#999', lineWidth: 1, axisLabelVisible: false });

    // 三圖時間軸同步
    const all = [price, macd, rsi];
    all.forEach((c) => c.timeScale().subscribeVisibleLogicalRangeChange((r) => {
      if (state.syncing || !r) return;
      state.syncing = true;
      all.forEach((o) => { if (o !== c) o.timeScale().setVisibleLogicalRange(r); });
      state.syncing = false;
    }));
    // 十字線同步 + 圖例
    all.forEach((c) => c.subscribeCrosshairMove((p) => {
      if (!p.time) { setLegend(null); all.forEach((o) => { if (o !== c) o.clearCrosshairPosition(); }); return; }
      all.forEach((o) => { if (o !== c) o.setCrosshairPosition(0, p.time, o === price ? state.series.candles : o === macd ? state.series.dif : state.series.rsi); });
      setLegend(p.time);
    }));
    new ResizeObserver(() => all.forEach((c) => c.timeScale().fitContent && c.applyOptions({}))).observe($('.charts'));
  }

  function setLegend(time) {
    const d = state.data; if (!d) return;
    const i = time ? d.time.indexOf(typeof time === 'string' ? time : `${time.year}-${String(time.month).padStart(2, '0')}-${String(time.day).padStart(2, '0')}`) : d.time.length - 1;
    if (i < 0) return;
    const b = d.bars[i];
    const f = (v, n = 0) => (v == null ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: n, minimumFractionDigits: n }));
    let s = `<b>${d.time[i]}</b> 開 ${f(b.open)} 高 ${f(b.high)} 低 ${f(b.low)} 收 <b>${f(b.close)}</b>`;
    d.params.ma.forEach((w, k) => { s += ` <span style="color:${MA_COLORS[k % MA_COLORS.length]}">${d.params.labels[String(w)] || 'ma' + w} ${f(d.ma[String(w)][i])}</span>`; });
    if (d.flags.position[i]) s += ' <span style="color:#1a9850">●持有</span>';
    $('#legend-price').innerHTML = s;
    $('#legend-macd').innerHTML = `MACD(${d.params.macd.fast},${d.params.macd.slow},${d.params.macd.signal}) DIF ${f(d.macd.dif[i], 1)} DEA ${f(d.macd.dea[i], 1)} 柱 ${f(d.macd.hist[i], 1)}${d.flags.macd_fading[i] ? ' <b>●退潮</b>' : ''}`;
    $('#legend-rsi').innerHTML = `RSI(${d.params.rsi.period}) ${f(d.rsi[i], 1)}${d.flags.rsi_lower_highs[i] ? ' <b style="color:#d73027">●一波比一波低</b>' : ''}`;
  }

  // ── 資料 → 圖 ─────────────────────────────────────────────────────────
  const lineData = (times, vals) => times.map((t, i) => (vals[i] == null ? { time: t } : { time: t, value: vals[i] }));
  function render(d) {
    state.data = d;
    const { candles, hist, dif, dea, fade, rsi, lh } = state.series;
    candles.setData(d.bars);
    candles.setMarkers(d.markers);
    state.series.ma.forEach((s) => state.charts.price.removeSeries(s));
    state.series.ma = d.params.ma.map((w, k) => {
      const s = state.charts.price.addLineSeries({ color: MA_COLORS[k % MA_COLORS.length], lineWidth: w === d.params.support ? 2 : 1.2, priceLineVisible: false, lastValueVisible: false, title: d.params.labels[String(w)] || 'ma' + w });
      s.setData(lineData(d.time, d.ma[String(w)]));
      return s;
    });
    hist.setData(d.time.map((t, i) => (d.macd.hist[i] == null ? { time: t } : { time: t, value: d.macd.hist[i], color: d.macd.hist[i] >= 0 ? 'rgba(215,48,39,.7)' : 'rgba(26,152,80,.7)' })));
    dif.setData(lineData(d.time, d.macd.dif));
    dea.setData(lineData(d.time, d.macd.dea));
    fade.setData(lineData(d.time, d.macd.hist.map((v, i) => (d.flags.macd_fading[i] ? v : null))));
    rsi.setData(lineData(d.time, d.rsi));
    lh.setData(lineData(d.time, d.rsi.map((v, i) => (d.flags.rsi_lower_highs[i] ? v : null))));
    const n = d.time.length, show = { D: 500, W: 400, M: 240 }[d.tf] || 300;
    state.charts.price.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - show), to: n + 3 });
    setLegend(null);
    renderStatus(d); renderMetrics(d); renderTrades(d);
    $('#coverage').textContent = d.coverage + `　｜　可交易起點 ${d.metrics.tradable_from || '—'}　｜　框架 ${{ D: '日', W: '週', M: '月' }[d.tf]}線`;
  }

  const yn = (b) => (b ? '<span class="yes">是</span>' : '<span class="no">否</span>');
  const f0 = (v, n = 0) => (v == null ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: n, minimumFractionDigits: n }));
  function renderStatus(d) {
    const s = d.status; let h = '';
    if (!s.complete) h += `<div class="warn">⚠ 本${{ D: '日', W: '週', M: '月' }[d.tf]}尚未收盤：以下用截至 ${s.date} 的暫收值算，收盤前會變；規則是收盤才算數。</div>`;
    h += `<div><b>${s.date}</b> 收盤 <b>${f0(s.close)}</b>　部位：<b>${s.position ? '持有' : '空手'}</b>${s.pending_order ? `（下一根開盤待成交：${s.pending_order}）` : ''}</div>`;
    h += '<table><tr><th>線</th><th>值</th><th>收盤相對</th></tr>';
    s.ma.forEach((m) => { h += `<tr><td>${m.label}</td><td>${m.value == null ? '資料不足' : f0(m.value)}</td><td>${m.rel_pct == null ? '—' : (m.rel_pct >= 0 ? '+' : '') + m.rel_pct.toFixed(1) + '%'}</td></tr>`; });
    h += '</table>';
    h += `<div>MACD 退潮 ${yn(s.macd_fading)}　<span class="note">柱 ${f0(s.macd_hist, 1)}　DIF ${f0(s.macd_dif, 1)}　DEA ${f0(s.macd_dea, 1)}</span></div>`;
    h += `<div>RSI 一波比一波低 ${yn(s.rsi_lower_highs)}　<span class="note">RSI ${f0(s.rsi, 1)}；${s.rsi_peak_prev != null ? `前峰 ${f0(s.rsi_peak_prev, 1)} → 後峰 ${f0(s.rsi_peak_last, 1)}` : '尚無兩個已確認波峰'}</span></div>`;
    h += `<div>退場條件（兩者同時）${yn(s.exit_signal)}　進場條件（回到 ${s.support_label}）${yn(s.entry_signal)}</div>`;
    $('#status').innerHTML = h;
  }
  function renderMetrics(d) {
    const m = d.metrics, b = d.benchmark;
    const rows = [['總報酬 %', 'total_return_pct', 2], ['年化 %', 'cagr_pct', 2], ['最大回撤 %', 'max_drawdown_pct', 2], ['持有時間比 %', 'exposure_pct', 1], ['完成交易數', 'trades_closed', 0], ['勝率 %', 'win_rate_pct', 1], ['平均每筆 %', 'avg_trade_ret_pct', 2]];
    let h = '<table><tr><th></th><th>策略</th><th>買進持有</th></tr>';
    rows.forEach(([lab, k, n]) => { h += `<tr><td>${lab}</td><td>${f0(m[k], n)}</td><td>${f0(b[k], n)}</td></tr>`; });
    h += `</table><div class="note">樣本 ${m.bars} 根、${m.years} 年、${m.trades_closed} 筆完成交易。筆數少時數字只是這幾筆的描述。</div>`;
    $('#metrics').innerHTML = h;
  }
  function renderTrades(d) {
    if (!d.trades.length) { $('#trades').innerHTML = '<div class="note">無交易</div>'; return; }
    let h = '<table><tr><th>進</th><th>價</th><th>出</th><th>價</th><th>%</th></tr>';
    d.trades.forEach((t) => { h += `<tr><td>${t.entry_date}</td><td>${f0(t.entry_price)}</td><td>${t.exit_date || '持有中'}</td><td>${f0(t.exit_price)}</td><td>${t.ret_pct == null ? '—' : t.ret_pct.toFixed(1)}</td></tr>`; });
    $('#trades').innerHTML = h + '</table>';
  }

  // ── 設定 ──────────────────────────────────────────────────────────────
  const form = () => $('#settings');
  function paramsFromDefaults(tf) {
    const D = state.defaults, t = D.timeframes[tf];
    return { ma: t.ma.join(','), support: String(t.support), macd_fast: D.macd.fast, macd_slow: D.macd.slow, macd_signal: D.macd.signal,
      fade_mode: D.macd_fade.mode, fade_bars: D.macd_fade.bars, fade_pos: !!D.macd_fade.require_positive_start,
      rsi: D.rsi.period, pivot_l: D.rsi_lower_highs.pivot_left, pivot_r: D.rsi_lower_highs.pivot_right, min_peak: D.rsi_lower_highs.min_peak_rsi,
      max_age: D.rsi_lower_highs.max_age_bars, price_higher: !!D.rsi_lower_highs.require_price_higher,
      within: D.exit.macd_within_bars || 1, stop: D.exit.stop_below_ma ? String(D.exit.stop_below_ma) : '',
      entry_mode: D.entry.mode, tol: D.entry.touch_tolerance_pct, fill: D.execution.fill, fee: D.execution.fee_bps || 0 };
  }
  function loadParams(tf) { try { const s = localStorage.getItem(LS(tf)); if (s) return Object.assign(paramsFromDefaults(tf), JSON.parse(s)); } catch (e) {} return paramsFromDefaults(tf); }
  function fillForm(p) {
    const f = form();
    for (const [k, v] of Object.entries(p)) { const el = f.elements[k]; if (!el) continue; if (el.type === 'checkbox') el.checked = !!v; else el.value = v; }
    syncMaSelects(p.support, p.stop);
  }
  function syncMaSelects(support, stop) {
    const f = form(), mas = f.elements.ma.value.split(',').map((x) => parseInt(x.trim(), 10)).filter((x) => x > 0);
    const opt = (sel, vals, cur, blank) => { sel.innerHTML = (blank ? `<option value="">${blank}</option>` : '') + vals.map((w) => `<option value="${w}">${w}</option>`).join(''); if ([...sel.options].some((o) => o.value === String(cur ?? ''))) sel.value = String(cur ?? ''); };
    opt(f.elements.support, mas, support ?? mas[0]);
    opt(f.elements.stop, mas, stop ?? '', '無（原始規則）');
    const bpy = { D: 245, W: 52, M: 12 }[state.tf];
    $('#ma-note').textContent = mas.map((w) => `${w} 根 ≈ ${(w / bpy).toFixed(w / bpy >= 1 ? 1 : 2)} 年`).join('　');
  }
  function readForm() {
    const f = form(), p = {};
    [...f.elements].forEach((el) => { if (!el.name) return; p[el.name] = el.type === 'checkbox' ? el.checked : el.value; });
    return p;
  }
  function query(tf, p) {
    const q = new URLSearchParams({ tf, ma: p.ma.replace(/\s+/g, ''), support: p.support, macd: `${p.macd_fast},${p.macd_slow},${p.macd_signal}`,
      rsi: p.rsi, fade_mode: p.fade_mode, fade_bars: p.fade_bars, fade_pos: p.fade_pos ? 1 : 0, pivot: `${p.pivot_l},${p.pivot_r}`,
      min_peak: p.min_peak, max_age: p.max_age, price_higher: p.price_higher ? 1 : 0, within: p.within, stop: p.stop || '',
      entry_mode: p.entry_mode, tol: p.tol, fill: p.fill, fee: p.fee });
    return '/api/series?' + q.toString();
  }

  async function load(tf, p) {
    $('#coverage').textContent = '計算中…';
    try {
      const r = await fetch(query(tf, p)); const d = await r.json();
      if (!r.ok) throw new Error(d.error || r.statusText);
      render(d);
    } catch (e) { $('#coverage').innerHTML = `<span class="err">錯誤：${e.message}</span>`; }
  }
  function setTf(tf) {
    state.tf = tf;
    document.querySelectorAll('.tfs button').forEach((b) => b.classList.toggle('on', b.dataset.tf === tf));
    const p = loadParams(tf); fillForm(p); load(tf, p);
    $('#settings-box').querySelector('summary').textContent = `設定（${{ D: '日', W: '週', M: '月' }[tf]}線）`;
  }

  // ── 事件 ──────────────────────────────────────────────────────────────
  document.querySelectorAll('.tfs button').forEach((b) => b.addEventListener('click', () => setTf(b.dataset.tf)));
  form().elements.ma.addEventListener('change', () => syncMaSelects(form().elements.support.value, form().elements.stop.value));
  $('#apply').addEventListener('click', () => { const p = readForm(); localStorage.setItem(LS(state.tf), JSON.stringify(p)); load(state.tf, p); });
  $('#reset').addEventListener('click', () => { localStorage.removeItem(LS(state.tf)); const p = paramsFromDefaults(state.tf); fillForm(p); load(state.tf, p); });
  $('#save').addEventListener('click', async () => {
    const p = readForm(); const ma = p.ma.split(',').map((x) => parseInt(x.trim(), 10)).filter((x) => x > 0);
    const r = await fetch('/api/config/timeframes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tf: state.tf, ma, support: parseInt(p.support, 10) }) });
    const d = await r.json();
    $('#save-note').textContent = r.ok ? `已寫入 ${d.path}：${state.tf} 均線 ${d.ma.join(',')}，支撐 ${d.support}。（其餘參數只存在這個瀏覽器）` : `存檔失敗：${d.error}`;
    if (r.ok) { const cfg = await (await fetch('/api/config')).json(); state.defaults = cfg; }
  });
  document.addEventListener('keydown', (e) => {
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT' || e.target.tagName === 'TEXTAREA') return;
    const ts = state.charts.price && state.charts.price.timeScale(); if (!ts) return;
    const step = e.shiftKey ? 50 : 10;
    if (e.key === 'ArrowLeft') { ts.scrollToPosition(ts.scrollPosition() - step, false); e.preventDefault(); }
    else if (e.key === 'ArrowRight') { ts.scrollToPosition(ts.scrollPosition() + step, false); e.preventDefault(); }
    else if (e.key === 'End') { ts.scrollToRealTime(); }
    else if (e.key === 'Home') { const n = state.data ? state.data.time.length : 0; ts.setVisibleLogicalRange({ from: 0, to: Math.min(n, 300) }); }
    else if (e.key === '1' || e.key === 'd' || e.key === 'D') setTf('D');
    else if (e.key === '2' || e.key === 'w' || e.key === 'W') setTf('W');
    else if (e.key === '3' || e.key === 'm' || e.key === 'M') setTf('M');
  });

  // ── 啟動 ──────────────────────────────────────────────────────────────
  (async () => {
    buildCharts();
    const r = await fetch('/api/config'); state.defaults = await r.json();
    if (!state.defaults.data_last) { $('#coverage').innerHTML = `<span class="err">${state.defaults.coverage}</span>`; }
    if (state.defaults.read_only) {
      $('#save').hidden = true;
      $('#save-note').textContent = '這個網址是唯讀版：參數可以改來試算（只存在你的瀏覽器），不能存成預設。';
    }
    setTf('M');
  })();
})();
