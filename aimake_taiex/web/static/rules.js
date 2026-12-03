/* 積木規則頁：兩份規則單（A、B）並排回測。規則單在網址上（a／b＝範本名或 JSON），頁面不算任何數字——全部問 /api/rules。
   能用選單編的只有「一條規則＝幾個條件全部成立（且）」；用到 any／not 的規則單照樣能跑，只是要改 JSON。 */
(() => {
  const LC = window.LightweightCharts;
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const fmt = (v, nd = 0) => (v === null || v === undefined || Number.isNaN(v)) ? '—'
    : Number(v).toLocaleString('zh-TW', { minimumFractionDigits: nd, maximumFractionDigits: nd });
  const pctv = (v) => (v === null || v === undefined) ? '—' : `${Math.round(v * 100)}%`;
  const COLORS = { a: '#1f5fbf', b: '#e08214', bench: '#999' };
  const TO = [0, 0.25, 0.5, 0.75, 1];

  let presets = [], atoms = {}, chart, series = {}, timer, seq = 0;
  const sheets = { a: null, b: null };      // 規則單物件；b 可為 null（不比較）
  const ids = { a: null, b: null };         // 還沒被改過的範本名（網址就只放名字）

  // ── 網址 ⇄ 狀態 ───────────────────────────────────────────────────────
  function parseParam(v) {
    if (!v) return [null, null];
    if (v.trim().startsWith('{')) { try { return [JSON.parse(v), null]; } catch { return [null, null]; } }
    const p = presets.find((x) => x.id === v);
    return p ? [structuredClone(p.spec), v] : [null, null];
  }
  function fromUrl() {
    const q = new URLSearchParams(location.search);
    $('#tf').value = q.get('tf') === 'W' ? 'W' : 'M';
    [sheets.a, ids.a] = parseParam(q.get('a') || 'original');
    if (!sheets.a) [sheets.a, ids.a] = parseParam('original');
    [sheets.b, ids.b] = q.has('b') ? parseParam(q.get('b')) : parseParam('gap60_half');
  }
  function toQuery() {
    const q = new URLSearchParams();
    q.set('tf', $('#tf').value);
    for (const k of ['a', 'b']) {
      if (!sheets[k]) { if (k === 'b') q.set('b', ''); continue; }
      q.set(k, ids[k] || JSON.stringify(sheets[k]));
    }
    return q;
  }
  // 範本被改過：名字標「（改）」、拿掉舊說明——否則「+60%」的名字底下跑的是 +40%，會騙人
  const touched = (k) => {
    if (ids[k] && sheets[k]) {
      sheets[k].name = (sheets[k].name || '') + '（改）';
      delete sheets[k].note;
      const el = document.querySelector(`.sheet[data-k=${k}] input.name`);
      if (el) el.value = sheets[k].name;
    }
    ids[k] = null;
  };

  // ── 編輯器 ────────────────────────────────────────────────────────────
  // 一條規則的 when 能不能用選單編：單一積木，或 all 底下全是積木
  const isAtom = (c) => c && typeof c.is === 'string';
  const atomList = (w) => isAtom(w) ? [w] : (w && Array.isArray(w.all) && w.all.every(isAtom) ? w.all : null);
  const fromList = (lst) => lst.length === 1 ? lst[0] : { all: lst };

  function newAtom(name) {
    if (name === 'ma_gap') return { is: 'ma_gap', ma: 'support', op: '>=', pct: 60 };
    if (name === 'rsi_level') return { is: 'rsi_level', op: '>=', value: 80 };
    return { is: name };
  }

  function atomHtml(a, ri, ci) {
    const opt = (v, lab, cur) => `<option value="${esc(v)}"${String(v) === String(cur) ? ' selected' : ''}>${esc(lab)}</option>`;
    let h = `<select data-f="is">${Object.entries(atoms).map(([k, v]) => opt(k, v.label, a.is)).join('')}</select>`;
    if (a.is === 'ma_gap') {
      const custom = a.ma !== 'support';
      h += ` 離 <select data-f="ma_kind">${opt('support', '支撐線（5 年線）', custom ? '' : 'support')}${opt('n', '指定根數', custom ? 'n' : '')}</select>`;
      if (custom) h += `<input type="number" data-f="ma" min="2" step="1" value="${esc(a.ma)}"> 根線`;
      h += ` <select data-f="op">${opt('>=', '≥', a.op)}${opt('<=', '≤', a.op)}</select>`
        + `<input type="number" data-f="pct" step="1" value="${esc(a.pct)}">%`;
    } else if (a.is === 'rsi_level') {
      h += ` <select data-f="op">${opt('>=', '≥', a.op)}${opt('<=', '≤', a.op)}</select>`
        + `<input type="number" data-f="value" min="0" max="100" step="1" value="${esc(a.value)}">`;
    }
    const w = a.within || 1;
    h += ` <label class="inline" title="最近 N 根內成立過也算">最近 <input type="number" data-f="within" min="1" max="24" step="1" value="${w}"> 根內</label>`;
    return `<div class="cond" data-r="${ri}" data-c="${ci}">${ci ? '<span class="and">且</span>' : '<span class="and">當</span>'}${h}`
      + `<button class="x" data-act="del-cond" title="刪掉這個條件">✕</button></div>`;
  }

  function renderSheet(k) {
    const el = document.querySelector(`.sheet[data-k=${k}]`);
    const s = sheets[k];
    const pick = `<select data-act="preset"><option value="">載入範本…</option>${presets.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}`
      + (k === 'b' ? '<option value="__none">（不比較）</option>' : '') + '</select>';
    if (!s) {
      el.innerHTML = `<h3><span class="tag">${k.toUpperCase()}</span> 不比較 ${pick}</h3>`;
      return;
    }
    let h = `<h3><span class="tag">${k.toUpperCase()}</span><input class="name" data-act="name" value="${esc(s.name || '')}">${pick}</h3>`;
    s.rules.forEach((r, ri) => {
      const lst = atomList(r.when);
      h += `<div class="rule" data-r="${ri}"><div class="head"><span class="no">${ri + 1}.</span>`
        + `<select data-f="do"><option value="sell"${r.do === 'sell' ? ' selected' : ''}>賣到</option><option value="buy"${r.do === 'buy' ? ' selected' : ''}>買到</option></select>`
        + `<select data-f="to">${TO.map((t) => `<option value="${t}"${Number(r.to) === t ? ' selected' : ''}>${t * 100}% 持股</option>`).join('')}</select>`
        + (ri ? '<button class="mini" data-act="up" title="往上移（越上面越優先）">↑</button>' : '')
        + '<button class="x" data-act="del-rule" title="刪掉這條規則">✕</button></div>';
      if (lst) {
        h += lst.map((a, ci) => atomHtml(a, ri, ci)).join('');
        h += '<div class="cond"><button class="mini" data-act="add-cond">＋ 且…</button></div>';
      } else {
        h += '<div class="jsononly">這條用到「或／不是」，只能改 JSON（頁尾）。照樣會跑。</div>';
      }
      h += '</div>';
    });
    h += '<button class="mini" data-act="add-rule">＋ 新增一條規則</button>';
    h += `<div class="say" id="say-${k}"><b>系統理解的是：</b><div class="note">計算中…</div></div>`;
    el.innerHTML = h;
  }

  function onSheetEvent(k, e) {
    const t = e.target, s = sheets[k];
    const act = t.dataset.act, f = t.dataset.f;
    if (act === 'preset') {
      if (t.value === '__none') { sheets.b = null; ids.b = null; }
      else if (t.value) { const p = presets.find((x) => x.id === t.value); sheets[k] = structuredClone(p.spec); ids[k] = p.id; }
      renderSheet(k); return schedule();
    }
    if (!s) return;
    const ruleEl = t.closest('.rule'), condEl = t.closest('.cond[data-c]');
    const ri = ruleEl ? +ruleEl.dataset.r : null;
    if (act === 'name') { ids[k] = null; s.name = t.value; delete s.note; return schedule(); }
    if (act === 'add-rule') { s.rules.push({ do: 'sell', to: 0, when: newAtom('macd_fade') }); }
    else if (act === 'del-rule') { if (s.rules.length > 1) s.rules.splice(ri, 1); }
    else if (act === 'up') { const [r] = s.rules.splice(ri, 1); s.rules.splice(ri - 1, 0, r); }
    else if (act === 'add-cond') { const lst = atomList(s.rules[ri].when); lst.push(newAtom('support_touch')); s.rules[ri].when = fromList(lst); }
    else if (act === 'del-cond') {
      const lst = atomList(s.rules[ri].when); if (lst.length > 1) { lst.splice(+condEl.dataset.c, 1); s.rules[ri].when = fromList(lst); }
    } else if (f === 'do') { s.rules[ri].do = t.value; }
    else if (f === 'to') { s.rules[ri].to = Number(t.value); }
    else if (condEl && f) {
      const lst = atomList(s.rules[ri].when), ci = +condEl.dataset.c;
      let a = lst[ci];
      if (f === 'is') a = newAtom(t.value);
      else if (f === 'ma_kind') a.ma = t.value === 'support' ? 'support' : 60;
      else if (f === 'ma') a.ma = Math.max(2, parseInt(t.value || '0', 10) || 2);
      else if (f === 'op') a.op = t.value;
      else if (f === 'pct' || f === 'value') { if (t.value === '' || Number.isNaN(Number(t.value))) return; a[f] = Number(t.value); }
      else if (f === 'within') { const w = parseInt(t.value || '1', 10); if (w > 1) a.within = w; else delete a.within; }
      lst[ci] = a; s.rules[ri].when = fromList(lst);
      if (!['is', 'ma_kind'].includes(f)) { touched(k); return schedule(); }   // 數字格不重畫，免得游標跳掉
    } else return;
    touched(k); renderSheet(k); schedule();
  }

  // ── 圖 ────────────────────────────────────────────────────────────────
  function buildChart() {
    chart = LC.createChart($('#chart'), {
      autoSize: true,
      layout: { background: { color: '#fff' }, textColor: '#333', fontSize: 11, attributionLogo: false },  // 出處改在頁角一行
      grid: { vertLines: { color: '#f0f0f0' }, horzLines: { color: '#f0f0f0' } },
      rightPriceScale: { borderColor: '#ddd', mode: LC.PriceScaleMode.Logarithmic },
      timeScale: { borderColor: '#ddd', minBarSpacing: 0.02 },
      localization: { priceFormatter: (p) => fmt(p) },
    });
    series.bench = chart.addLineSeries({ color: COLORS.bench, lineWidth: 1, priceLineVisible: false, title: '買進持有' });
    series.b = chart.addLineSeries({ color: COLORS.b, lineWidth: 2, priceLineVisible: false, title: 'B' });
    series.a = chart.addLineSeries({ color: COLORS.a, lineWidth: 2, priceLineVisible: false, title: 'A' });
    $('#logscale').addEventListener('change', (e) =>
      chart.priceScale('right').applyOptions({ mode: e.target.checked ? LC.PriceScaleMode.Logarithmic : LC.PriceScaleMode.Normal }));
    new ResizeObserver(() => requestAnimationFrame(() => chart.timeScale().fitContent())).observe($('#chart'));
  }

  // ── 渲染結果 ──────────────────────────────────────────────────────────
  function render(d) {
    $('#coverage').textContent = d.coverage;
    const warns = [];
    if (!d.complete) warns.push(`最後一根（${d.last_date}）當期未收盤：那格不是訊號，所有條件都是暫值。`);
    warns.push(`成交在${d.fill === 'next_open' ? '訊號隔一根的開盤' : '訊號那根收盤'}；費用＋滑價 ${d.fee_bps} bps（0＝沒填，不是沒有）。指數本身不能買。`);
    $('#banner').innerHTML = warns.map((w) => `<div class="warn">${esc(w)}</div>`).join('');

    const pt = (arr) => d.time.map((t, i) => ({ time: t, value: arr[i] })).filter((x) => x.value !== null);
    series.bench.setData(pt(d.benchmark.equity));
    const [A, B] = d.sheets;
    series.a.setData(pt(A.equity));
    series.b.setData(B ? pt(B.equity) : []);
    chart.timeScale().fitContent();
    $('#legend').innerHTML = `<span style="color:${COLORS.a}">━ A ${esc(A.name)}</span>`
      + (B ? `　<span style="color:${COLORS.b}">━ B ${esc(B.name)}</span>` : '') + `　<span style="color:${COLORS.bench}">━ 買進持有</span>`;

    d.sheets.forEach((sh, i) => {
      const k = i === 0 ? 'a' : 'b';
      const el = $(`#say-${k}`);
      if (el) el.innerHTML = '<b>系統理解的是：</b>' + sh.lines.map((x) => `<div>${esc(x)}</div>`).join('');
    });

    const cols = [...d.sheets.map((s, i) => `<th style="color:${i ? COLORS.b : COLORS.a}">${i ? 'B' : 'A'}</th>`), '<th>買進持有</th>'];
    const row = (lab, k, f) => `<tr><td>${lab}</td>${d.sheets.map((s) => `<td>${f(s.metrics[k])}</td>`).join('')}<td>${k === 'fills' ? '—' : f(d.benchmark.metrics[k])}</td></tr>`;
    const p2 = (v) => v === null || v === undefined ? '—' : `${fmt(v, 2)}%`;
    $('#metrics').innerHTML = `<table><tr><th></th>${cols.join('')}</tr>`
      + row('年化', 'cagr_pct', p2) + row('總報酬', 'total_return_pct', p2) + row('最大回撤', 'max_drawdown_pct', p2)
      + row('平均持股', 'exposure_pct', p2) + row('成交次數', 'fills', (v) => fmt(v)) + row('期末權益（起始 100 萬）', 'final_equity', (v) => fmt(v))
      + '</table>';
    const m0 = A.metrics;
    $('#sample').innerHTML = `樣本：${m0.bars} 根 K、${m0.years} 年，可交易起點 ${esc(m0.tradable_from)}。`
      + '<b>成交次數少時，任何年化／回撤的差異都只是這幾次的描述，不是規則的統計性質。</b>'
      + '想法越多，越容易有一個剛好在過去漂亮——這張表只說「過去照這樣做會怎樣」，不是投資建議。';

    ['a', 'b'].forEach((k, i) => {
      const sh = d.sheets[i], el = $(`#fills-${k}`);
      if (!sh) { el.innerHTML = '<div class="note">（不比較）</div>'; return; }
      el.innerHTML = (sh.metrics.pending ? `<div class="warn">待成交：${esc(sh.metrics.pending)}</div>` : '')
        + (sh.fills.length ? '<table><tr><th>日期</th><th>方向</th><th>規則</th><th>價格</th><th>持股</th></tr>'
          + sh.fills.map((x) => `<tr><td>${x.date}</td><td class="${x.side === 'buy' ? 'pos' : 'neg'}">${x.side === 'buy' ? '買' : '賣'}</td>`
            + `<td>${x.rule}</td><td>${fmt(x.price)}</td><td>${pctv(x.held_before)} → ${pctv(x.held_after)}</td></tr>`).join('') + '</table>'
          : '<div class="note">（整段沒有成交）</div>');
    });

    const names = ['a', 'b'].filter((k) => sheets[k]).map((k) => ids[k] || `my_${k}`);
    $('#cli').textContent = `python -m aimake_taiex rules ${names.join(' ')} --tf ${d.tf} --config strategy.json`;
    $('#json-a').textContent = JSON.stringify(sheets.a, null, 2);
    $('#json-b').textContent = sheets.b ? JSON.stringify(sheets.b, null, 2) : '（不比較）';
  }

  async function run() {
    const q = toQuery();
    history.replaceState(null, '', '/rules?' + q.toString());
    const my = ++seq;
    $('#err').textContent = '';
    try {
      const r = await fetch('/api/rules?' + q.toString());
      const d = await r.json();
      if (my !== seq) return;
      if (!r.ok) throw new Error(d.error || r.statusText);
      render(d);
    } catch (e) {
      if (my === seq) $('#err').textContent = '算不出來：' + e.message;
    }
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(run, 350); };

  async function init() {
    buildChart();
    try {
      const r = await fetch('/api/rules/presets'); const d = await r.json();
      presets = d.presets; atoms = d.atoms;
    } catch (e) { $('#err').textContent = '讀不到範本：' + e.message; return; }
    fromUrl();
    for (const k of ['a', 'b']) {
      renderSheet(k);
      const el = document.querySelector(`.sheet[data-k=${k}]`);
      el.addEventListener('change', (e) => onSheetEvent(k, e));
      el.addEventListener('input', (e) => { if (e.target.matches('input')) onSheetEvent(k, e); });
      el.addEventListener('click', (e) => { if (e.target.matches('button')) onSheetEvent(k, e); });
    }
    $('#tf').addEventListener('change', schedule);
    run();
  }
  init();
})();
