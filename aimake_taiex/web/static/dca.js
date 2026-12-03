/* 定期定額頁：參數全在網址上（可分享、可存書籤），頁面不算任何數字——全部問 /api/dca。
   網址參數名＝CLI 旗標（見頁尾「在命令列重現」）。 */
(() => {
  const LC = window.LightweightCharts;
  const $ = (s) => document.querySelector(s);
  const f = $('#f');
  const DEF = { code: '0050', amount: '10000', day: '6', start: '2010-01', reinvest: '1', fractional: '0',
                price: 'close', fee_rate: '0.001425', fee_discount: '1', min_fee: '1' };
  let chart, sInv, sVal, sNod, timer, seq = 0;

  const fmt = (v, nd = 0) => (v === null || v === undefined || Number.isNaN(v)) ? '—'
    : Number(v).toLocaleString('zh-TW', { minimumFractionDigits: nd, maximumFractionDigits: nd });
  const pct = (v, nd = 2) => (v === null || v === undefined) ? '—' : (v * 100).toFixed(nd) + '%';
  const sign = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : '');
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // ── 網址 ⇄ 表單 ───────────────────────────────────────────────────────
  function fromUrl() {
    const q = new URLSearchParams(location.search);
    const g = (k) => q.get(k) ?? DEF[k];
    f.code.dataset.want = g('code');
    const sharesMode = q.has('shares');
    f.mode.value = sharesMode ? 'shares' : 'amount';
    if (sharesMode) f.shares.value = q.get('shares'); else f.amount.value = g('amount');
    f.day.value = g('day'); f.start.value = g('start'); f.end.value = q.get('end') || '';
    f.reinvest.checked = g('reinvest') !== '0'; f.fractional.checked = g('fractional') === '1';
    f.price.value = g('price');
    f.fee_pct.value = +(parseFloat(g('fee_rate')) * 100).toFixed(6);
    f.fee_discount.value = g('fee_discount'); f.min_fee.value = g('min_fee');
    syncMode();
  }

  function toQuery() {
    const q = new URLSearchParams();
    q.set('code', f.code.value);
    if (f.mode.value === 'shares') q.set('shares', f.shares.value); else q.set('amount', f.amount.value);
    q.set('day', f.day.value); q.set('start', f.start.value);
    if (f.end.value) q.set('end', f.end.value);
    if (!f.reinvest.checked) q.set('reinvest', '0');
    if (f.fractional.checked) q.set('fractional', '1');
    if (f.price.value !== 'close') q.set('price', f.price.value);
    const rate = +(parseFloat(f.fee_pct.value) / 100).toFixed(8);
    if (rate !== 0.001425) q.set('fee_rate', String(rate));
    if (f.fee_discount.value !== '1') q.set('fee_discount', f.fee_discount.value);
    if (f.min_fee.value !== '1') q.set('min_fee', f.min_fee.value);
    return q;
  }

  function syncMode() {
    const sh = f.mode.value === 'shares';
    $('#amount-row').hidden = sh; $('#shares-row').hidden = !sh;
  }

  // ── 圖 ────────────────────────────────────────────────────────────────
  function buildChart() {
    chart = LC.createChart($('#chart'), {
      autoSize: true,   // 容器建立時可能還沒有寬度；交給 ResizeObserver 跟著容器走
      layout: { background: { color: '#fff' }, textColor: '#333', fontSize: 11, attributionLogo: false },  // 出處改在頁角一行
      grid: { vertLines: { color: '#f0f0f0' }, horzLines: { color: '#f0f0f0' } },
      rightPriceScale: { borderColor: '#ddd' },
      // 每日一點、十幾年四千多點：預設每點至少 0.5px，700px 寬只塞得下最後四年，所以放寬
      timeScale: { borderColor: '#ddd', minBarSpacing: 0.02 },
      localization: { priceFormatter: (p) => fmt(p) },
    });
    sInv = chart.addLineSeries({ color: '#999', lineWidth: 1, lineType: LC.LineType.WithSteps, priceLineVisible: false, title: '累計投入' });
    sNod = chart.addLineSeries({ color: '#f4a3a0', lineWidth: 1, lineStyle: LC.LineStyle.Dashed, priceLineVisible: false, title: '不含息' });
    sVal = chart.addLineSeries({ color: '#d73027', lineWidth: 2, priceLineVisible: false, title: '含息市值' });
    chart.subscribeCrosshairMove((p) => {
      if (!p || !p.time) return legendDefault();
      const g = (s) => p.seriesData.get(s)?.value;
      const t = typeof p.time === 'string' ? p.time : `${p.time.year}-${String(p.time.month).padStart(2, '0')}-${String(p.time.day).padStart(2, '0')}`;
      const inv = g(sInv), val = g(sVal);
      $('#legend').innerHTML = `${t}　投入 <b>${fmt(inv)}</b>　含息 <b>${fmt(val)}</b>　不含息 ${fmt(g(sNod))}`
        + (inv ? `　帳面 <b class="${sign(val - inv)}">${pct(val / inv - 1, 1)}</b>` : '');
    });
    $('#logscale').addEventListener('change', (e) =>
      chart.priceScale('right').applyOptions({ mode: e.target.checked ? LC.PriceScaleMode.Logarithmic : LC.PriceScaleMode.Normal }));
  }
  // 縮放到整段：autoSize 的 ResizeObserver 是非同步的，資料進來時圖可能還沒有寬度。
  // 所以每次換資料都記一筆「待縮放」，容器尺寸真的變了（或下一個畫面）再做一次。
  let needFit = false;
  function fitAll() {
    needFit = true;
    chart.timeScale().fitContent();
    requestAnimationFrame(() => { chart.timeScale().fitContent(); });
  }
  new ResizeObserver(() => { if (needFit) requestAnimationFrame(() => { chart.timeScale().fitContent(); needFit = false; }); })
    .observe(document.querySelector('#chart'));

  function legendDefault() {
    $('#legend').innerHTML = '<span style="color:#d73027">━ 含息市值</span>　<span style="color:#f4a3a0">┅ 不含息</span>　<span style="color:#999">━ 累計投入</span>';
  }

  // ── 渲染 ──────────────────────────────────────────────────────────────
  function render(d) {
    const m = d.metrics, n = d.metrics_nodiv, p = d.params, s = d.series;
    $('#coverage').textContent = d.coverage;
    const warns = [];
    if (m.end !== d.estimated_today) warns.push(`估值日 ${m.end}（最後一筆收盤 ${fmt(m.last_close, 2)}），不是今天。`);
    $('#banner').innerHTML = warns.map((w) => `<div class="warn">${esc(w)}</div>`).join('');

    const pt = (arr) => s.time.map((t, i) => ({ time: t, value: arr[i] }));
    sInv.setData(pt(s.invested)); sVal.setData(pt(s.value)); sNod.setData(pt(s.value_nodiv));
    fitAll();
    legendDefault();

    const how = p.amount !== null ? `每月 ${fmt(p.amount)} 元` : `每月 ${fmt(p.shares, 2)} 股`;
    $('#cards').innerHTML = [
      ['總投入', fmt(m.invested), `${m.n_buys} 次扣款，${m.years.toFixed(1)} 年`],
      ['期末市值（含息）', fmt(m.final_value), `損益 ${fmt(m.gain)}`],
      ['資金加權年化（XIRR）', pct(m.xirr), `不含息 ${pct(n.xirr)}`, 'main'],
      ['帳戶最大回落', pct(m.max_dd, 1), `${m.max_dd_peak} → ${m.max_dd_trough}`],
    ].map(([k, v, sub, cls]) => `<div class="card ${cls || ''}"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${esc(sub)}</div></div>`).join('');

    const rows = [
      ['總投入', 'invested', fmt], ['期末市值', 'final_value', fmt], ['損益', 'gain', fmt], ['總報酬', 'total_return', pct],
      ['<b>資金加權年化（XIRR）</b>', 'xirr', pct], ['簡單年化（假設第一天全部投入）', 'simple_annual', pct],
      ['持有股數', 'shares', (v) => fmt(v, p.fractional ? 4 : 0)], ['期間收到配息', 'dividends_total', fmt],
      ['手續費合計', 'fees_total', fmt], ['帳上剩餘現金', 'cash_left', fmt],
    ];
    $('#result').innerHTML = `<div class="note">${esc(d.code)}，${esc(how)}，每月 ${p.day} 號，${m.first_buy} 起</div>`
      + `<table><tr><th></th><th>含息（配息${p.reinvest ? '再投入' : '留現金'}）</th><th>不含息</th></tr>`
      + rows.map(([lab, k, fn]) => `<tr><td>${lab}</td><td>${fn(m[k])}</td><td>${fn(n[k])}</td></tr>`).join('') + '</table>';

    const rec = m.max_dd_recovered ? `${m.max_dd_recovered} 回到高點` : '到估值日還沒回到高點';
    $('#pain').innerHTML = '<table>'
      + `<tr><td>帳戶最大回落<br><span class="note">扣掉期間新存的錢</span></td><td><b>${pct(m.max_dd)}</b><br>約少了 ${fmt(m.max_dd_money)} 元</td>`
      + `<td>${m.max_dd_peak} 高點 ${fmt(m.max_dd_peak_value)}<br>→ ${m.max_dd_trough}；${rec}</td></tr>`
      + `<tr><td>帳面虧損金額最大</td><td class="${sign(m.worst_loss_amount)}">${fmt(m.worst_loss_amount)} 元</td><td>${m.worst_loss_date}，已投入 ${fmt(m.worst_loss_invested)}</td></tr>`
      + `<tr><td>帳面虧損比例最大</td><td class="${sign(m.worst_pl)}">${pct(m.worst_pl)}</td><td>${m.worst_pl_date}，已投入 ${fmt(m.worst_pl_invested)}</td></tr>`
      + '</table><div class="note">定期定額要撐得過最大回落那一段，後面的數字才拿得到。剛開始扣款時本金小，比例容易大、金額很小。</div>';

    $('#divs').innerHTML = d.dividends.length
      ? '<table><tr><th>除息日</th><th>每股</th><th>當時持股</th><th>入帳</th></tr>'
        + d.dividends.map((x) => `<tr><td>${x.date}</td><td>${x.per_share}</td><td>${fmt(x.shares, p.fractional ? 4 : 0)}</td><td>${fmt(x.cash)}</td></tr>`).join('') + '</table>'
      : '<div class="note">期間內沒有配息。</div>';

    const splits = d.splits.map((x) => `${x.date} 一股變 ${x.ratio} 股`).join('、');
    $('#basis').innerHTML = [
      `買在扣款日${p.price_field === 'close' ? '收盤' : '開盤'}；扣款日非交易日順延。${p.fractional ? '可買小數股。' : '只買整股，零頭留到下個月。'}`,
      `手續費 ${(p.fee_rate * 100).toFixed(4)}% × 折扣 ${p.fee_discount}，無條件捨去到元、最低 ${fmt(p.min_fee)} 元。<b>預設是牌告，不是你的券商。</b>`,
      `配息以除息日入帳（實際約晚 3～5 週）${p.reinvest ? '，併入下一次扣款再買。' : '，留現金不生息。'}`,
      '<b>期末是市值，不是賣掉拿到的錢</b>：賣出證交稅（ETF 0.1%）與手續費沒扣；二代健保補充保費、股利所得稅沒算。',
      `價格與配息都是證交所原始數字${splits ? `；分割：${splits}，在生效日把股數乘倍數` : ''}。`,
      '<b>簡單年化會低估定期定額</b>：後面才投入的錢在場時間短，卻被當成第一天就投入。比較別人的試算時先問是哪一種。',
      '「不含息」＝同樣扣款、但假裝沒配息，用來看配息貢獻多少；不是任何能買的商品。',
      `這是一條歷史路徑（${m.n_buys} 次扣款、配息 ${m.n_dividends} 次），不是報酬率的機率分布；換一個起始月，數字就會變。`,
    ].map((x) => `<li>${x}</li>`).join('');
    $('#cli').textContent = d.cli;
  }

  // ── 取資料 ────────────────────────────────────────────────────────────
  async function run() {
    const q = toQuery();
    history.replaceState(null, '', '/dca?' + q.toString());
    const my = ++seq;
    $('#err').textContent = '';
    try {
      const r = await fetch('/api/dca?' + q.toString());
      const d = await r.json();
      if (my !== seq) return;                  // 舊請求晚回來，丟掉
      if (!r.ok) throw new Error(d.error || r.statusText);
      render(d);
    } catch (e) {
      if (my === seq) $('#err').textContent = '算不出來：' + e.message;
    }
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(run, 250); };

  async function init() {
    buildChart(); legendDefault(); fromUrl();
    try {
      const r = await fetch('/api/dca/codes'); const { codes } = await r.json();
      f.code.innerHTML = codes.map((c) => `<option>${esc(c)}</option>`).join('');
      if (codes.includes(f.code.dataset.want)) f.code.value = f.code.dataset.want;
      $('#codes-note').textContent = codes.length ? `目前開放：${codes.join('、')}` : '還沒有任何代號的資料，先跑 fetch-etf。';
    } catch (e) { $('#err').textContent = '讀不到代號清單：' + e.message; }
    f.addEventListener('input', () => { syncMode(); schedule(); });
    f.addEventListener('change', () => { syncMode(); schedule(); });
    run();
  }
  init();
})();
