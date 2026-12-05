/* Data Lab: upload + explore CSV/TSV/TXT/XLSX. All heavy work (sort, filter, resample) happens on the server. */
(function () {
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const J = (u, b, m) => fetch(u, {method: m || (b ? 'POST' : 'GET'), headers: b ? {'Content-Type': 'application/json'} : {}, body: b ? JSON.stringify(b) : undefined})
    .then(async r => { const d = await r.json().catch(() => ({error: 'Server error'})); if (!r.ok) throw new Error(d.error || 'Request failed'); return d; });
  const S = {id: null, info: null, sort: [], filters: [], page: 1, pages: 1, hidden: new Set(), chart: null, pchart: null};
  const OPS = {
    number: [['eq', '='], ['ne', '≠'], ['gt', '>'], ['ge', '≥'], ['lt', '<'], ['le', '≤'], ['isnull', 'is empty'], ['notnull', 'is not empty']],
    datetime: [['ge', 'on/after'], ['le', 'on/before'], ['gt', 'after'], ['lt', 'before'], ['eq', '='], ['isnull', 'is empty'], ['notnull', 'is not empty']],
    text: [['contains', 'contains'], ['eq', '='], ['ne', '≠'], ['isnull', 'is empty'], ['notnull', 'is not empty']]};
  const COLORS = ['#16a34a', '#3b82f6', '#f59e0b', '#ef4444', '#8b5cf6', '#0891b2', '#64748b'];
  const kindOf = n => (S.info.columns.find(c => c.name === n) || {}).kind;
  const fmtNum = v => v == null ? '–' : (Math.abs(v) >= 1e6 || (Math.abs(v) < 1e-3 && v !== 0) ? v.toExponential(3) : (Math.round(v * 1e4) / 1e4).toLocaleString());
  const opts = (arr, sel) => arr.map(a => `<option value="${esc(a)}" ${a === sel ? 'selected' : ''}>${esc(a)}</option>`).join('');

  // ---------------------------------------------------------------- upload
  function upload(file) {
    $('#lab-err').textContent = ''; $('#lab-status').textContent = `Uploading ${file.name} (${(file.size / 1e6).toFixed(1)} MB)…`;
    const fd = new FormData(); fd.append('file', file);
    const x = new XMLHttpRequest(); x.open('POST', '/api/lab/upload');
    $('#lab-prog').style.display = ''; const bar = $('#lab-prog .progress-bar');
    x.upload.onprogress = e => { if (e.lengthComputable) bar.style.width = (e.loaded / e.total * 100) + '%'; };
    x.upload.onload = () => { $('#lab-status').textContent = 'Reading and analysing the file…'; bar.style.width = '100%'; };
    x.onload = () => {
      $('#lab-prog').style.display = 'none'; bar.style.width = '0%';
      let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { d = {error: x.status === 413 ? 'File is larger than 300 MB.' : 'Server error'}; }
      if (x.status !== 200) { $('#lab-err').textContent = d.error || 'Upload failed'; $('#lab-status').textContent = ''; return; }
      $('#lab-status').textContent = ''; openInfo(d);
    };
    x.onerror = () => { $('#lab-prog').style.display = 'none'; $('#lab-err').textContent = 'Network error'; };
    x.send(fd);
  }
  const dz = $('#dz');
  ['dragenter', 'dragover'].forEach(e => dz.addEventListener(e, ev => { ev.preventDefault(); dz.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(e => dz.addEventListener(e, ev => { ev.preventDefault(); dz.classList.remove('over'); }));
  dz.addEventListener('drop', ev => { if (ev.dataTransfer.files[0]) upload(ev.dataTransfer.files[0]); });
  $('#lab-file').onchange = e => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ''; };

  async function recent() {
    try {
      const r = await J('/api/lab/datasets');
      $('#lab-recent').innerHTML = r.length ? 'Recent files: ' + r.map(x => `<a href="#" data-id="${x.id}">${esc(x.name)}</a>`).join(' · ') : '';
      $$('#lab-recent a').forEach(a => a.onclick = async e => { e.preventDefault(); try { openInfo(await J('/api/lab/info/' + a.dataset.id)); } catch (er) { $('#lab-err').textContent = er.message; } });
    } catch (e) { /* ignore */ }
  }

  // ---------------------------------------------------------------- open a dataset
  function openInfo(info) {
    const same = S.id === info.id;
    S.id = info.id; S.info = info; if (!same) { S.sort = []; S.filters = []; S.page = 1; S.hidden = new Set(); }
    try { localStorage.setItem('lab_last', info.id); } catch (e) { /* ignore */ }
    $('#lab-main').style.display = '';
    $('#lab-name').textContent = info.name;
    $('#lab-meta').textContent = `${info.rows.toLocaleString()} rows × ${info.columns.length} columns · ${info.memory_mb} MB in memory · loaded in ${info.load_seconds}s`;
    const sh = $('#lab-sheet'); sh.style.display = info.sheets && info.sheets.length > 1 ? '' : 'none'; sh.innerHTML = opts(info.sheets || [], info.sheet);
    const t = info.time;
    $('#lab-time').innerHTML = t ? `<b>${esc(t.column)}</b>: ${esc(t.start)} → ${esc(t.end)} · step ${esc(t.step.replace('0 days ', ''))} · ` +
      `${t.sorted ? '<span class="good">sorted</span>' : '<span class="bad">not sorted</span>'} · ${t.duplicates} duplicate timestamps · ${t.gaps} gaps` : '';
    const amb = $('#lab-amb');
    if (info.ambiguous_dates.length) {
      amb.style.display = '';
      amb.innerHTML = `Dates in <b>${info.ambiguous_dates.map(esc).join(', ')}</b> could be day/month or month/day (every day number is 12 or less). Read as <b>${info.month_first ? 'month/day' : 'day/month'}</b>. ` +
        `<a href="#" id="lab-flip">Read as ${info.month_first ? 'day/month' : 'month/day'} instead</a>`;
      $('#lab-flip').onclick = async e => { e.preventDefault(); openInfo(await J('/api/lab/dateorder', {id: S.id, month_first: !info.month_first})); };
    } else amb.style.display = 'none';

    const cols = info.columns, dates = info.date_columns, nums = cols.filter(c => c.kind === 'number').map(c => c.name);
    $('#lab-dwrap').style.display = $('#lab-fwrap').style.display = $('#lab-twrap').style.display = dates.length ? '' : 'none';
    $('#lab-dcol').innerHTML = opts(dates); $('#lab-from').value = $('#lab-to').value = ''; $('#lab-search').value = '';
    $('#f-col').innerHTML = opts(cols.map(c => c.name)); setOps();
    $('#lab-cols').innerHTML = cols.map(c => `<label><input type="checkbox" data-c="${esc(c.name)}" ${S.hidden.has(c.name) ? '' : 'checked'}> ${esc(c.name)}</label>`).join('');
    $$('#lab-cols input').forEach(i => i.onchange = () => { i.checked ? S.hidden.delete(i.dataset.c) : S.hidden.add(i.dataset.c); fetchPage(); });
    // chart + task selectors
    $('#c-x').innerHTML = opts([...dates, ...cols.map(c => c.name).filter(n => !dates.includes(n))]);
    $('#c-y').innerHTML = nums.map((n, i) => `<label><input type="checkbox" value="${esc(n)}" ${i < 2 ? 'checked' : ''}> ${esc(n)}</label>`).join('');
    $('#t-dp-col').innerHTML = opts(dates);
    const guess = re => nums.find(n => re.test(n)) || nums[0];
    $('#t-cp-d').innerHTML = opts(dates); $('#t-cp-w').innerHTML = opts(nums, guess(/wind/i)); $('#t-cp-s').innerHTML = opts(nums, guess(/solar/i));
    $('#t-cp-t').innerHTML = opts(nums, guess(/total.*gen|generation/i));
    renderStats(); renderChips(); fetchPage(); profileStatus();
  }

  // ---------------------------------------------------------------- table
  const qbody = () => ({
    id: S.id, sort: S.sort, filters: S.filters, search: $('#lab-search').value, date_col: $('#lab-dcol').value || null,
    date_from: $('#lab-from').value || null, date_to: $('#lab-to').value || null, page: S.page, page_size: +$('#lab-size').value,
    columns: S.info.columns.map(c => c.name).filter(n => !S.hidden.has(n))});
  let ft = null; const later = () => { clearTimeout(ft); ft = setTimeout(() => { S.page = 1; fetchPage(); }, 300); };

  async function fetchPage() {
    try {
      const d = await J('/api/lab/query', qbody()); S.page = d.page; S.pages = d.pages;
      const size = +$('#lab-size').value, a = d.total ? (d.page - 1) * size + 1 : 0, b = Math.min(d.page * size, d.total);
      $('#lab-count').textContent = `Showing ${a.toLocaleString()}–${b.toLocaleString()} of ${d.total.toLocaleString()} rows` + (d.total !== S.info.rows ? ` (filtered from ${S.info.rows.toLocaleString()})` : '');
      $('#lab-th').innerHTML = '<tr>' + d.columns.map(c => {
        const i = S.sort.findIndex(s => s.col === c), arrow = i < 0 ? '' : (S.sort[i].asc ? ' ▲' : ' ▼') + (S.sort.length > 1 ? `<sup>${i + 1}</sup>` : '');
        return `<th data-c="${esc(c)}">${esc(c)}${arrow}</th>`; }).join('') + '</tr>';
      $$('#lab-th th').forEach(th => th.onclick = ev => sortBy(th.dataset.c, ev.shiftKey));
      $('#lab-tb').innerHTML = d.rows.map(r => '<tr>' + r.map((v, i) => v == null ? '<td class="nul">–</td>' :
        d.kinds[i] === 'number' ? `<td class="num">${esc(typeof v === 'number' && !Number.isInteger(v) ? Math.round(v * 1e6) / 1e6 : v)}</td>` : `<td>${esc(v)}</td>`).join('') + '</tr>').join('');
      $('#pg-num').value = d.page; $('#pg-n').textContent = d.pages.toLocaleString();
      $('#lab-err').textContent = '';
    } catch (e) { $('#lab-err').textContent = e.message; }
  }
  function sortBy(c, multi) {
    const i = S.sort.findIndex(s => s.col === c);
    if (i < 0) S.sort = multi ? [...S.sort, {col: c, asc: true}] : [{col: c, asc: true}];
    else if (S.sort[i].asc) S.sort[i].asc = false;
    else S.sort.splice(i, 1);
    S.page = 1; fetchPage();
  }
  function setOps() { const k = kindOf($('#f-col').value) || 'text'; $('#f-op').innerHTML = OPS[k].map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
    $('#f-val').type = k === 'datetime' ? 'datetime-local' : (k === 'number' ? 'number' : 'text'); $('#f-val').step = 'any'; $('#f-val').value = ''; opChange(); }
  function opChange() { const op = $('#f-op').value; $('#f-val').style.display = (op === 'isnull' || op === 'notnull') ? 'none' : ''; }
  function renderChips() {
    const lbl = f => `${f.col} ${(OPS[kindOf(f.col) || 'text'].find(o => o[0] === f.op) || [0, f.op])[1]} ${f.value ?? ''}`;
    $('#lab-chips').innerHTML = S.filters.map((f, i) => `<span class="chipf" data-i="${i}" title="Click to remove">${esc(lbl(f))} ✕</span>`).join('');
    $$('#lab-chips .chipf').forEach(c => c.onclick = () => { S.filters.splice(+c.dataset.i, 1); renderChips(); S.page = 1; fetchPage(); });
  }
  $('#f-col').onchange = setOps; $('#f-op').onchange = opChange;
  $('#f-add').onclick = () => {
    const f = {col: $('#f-col').value, op: $('#f-op').value, value: $('#f-val').value};
    if (!['isnull', 'notnull'].includes(f.op) && f.value === '') return;
    S.filters.push(f); renderChips(); S.page = 1; fetchPage();
  };
  $('#lab-reset').onclick = () => { S.sort = []; S.filters = []; $('#lab-search').value = $('#lab-from').value = $('#lab-to').value = ''; renderChips(); S.page = 1; fetchPage(); };
  ['#lab-search', '#lab-from', '#lab-to', '#lab-dcol'].forEach(s => { $(s).oninput = later; $(s).onchange = later; });
  $('#lab-size').onchange = () => { S.page = 1; fetchPage(); };
  $('#pg-first').onclick = () => { S.page = 1; fetchPage(); };
  $('#pg-prev').onclick = () => { S.page = Math.max(1, S.page - 1); fetchPage(); };
  $('#pg-next').onclick = () => { S.page = Math.min(S.pages, S.page + 1); fetchPage(); };
  $('#pg-last').onclick = () => { S.page = S.pages; fetchPage(); };
  $('#pg-num').onchange = e => { S.page = Math.max(1, +e.target.value || 1); fetchPage(); };

  async function download(body) {
    try {
      const r = await fetch('/api/lab/export', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      if (!r.ok) throw new Error((await r.json()).error || 'Export failed');
      const name = (/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '') || [])[1] || 'export';
      const url = URL.createObjectURL(await r.blob()), a = document.createElement('a'); a.href = url; a.download = name; a.click(); URL.revokeObjectURL(url);
    } catch (e) { $('#lab-err').textContent = e.message; }
  }
  $('#lab-xcsv').onclick = () => download({...qbody(), format: 'csv'});
  $('#lab-xxlsx').onclick = () => download({...qbody(), format: 'xlsx'});

  // ---------------------------------------------------------------- stats
  function renderStats() {
    $('#lab-stats').innerHTML = '<thead><tr><th>Column</th><th>Type</th><th>Empty</th><th>Min</th><th>Max</th><th>Mean</th><th>Median</th><th>Std dev</th><th>Distinct</th></tr></thead><tbody>' +
      S.info.columns.map(c => `<tr><td>${esc(c.name)}</td><td>${c.kind}</td><td>${c.nulls.toLocaleString()}</td>` +
        (c.kind === 'number' ? `<td>${fmtNum(c.min)}</td><td>${fmtNum(c.max)}</td><td>${fmtNum(c.mean)}</td><td>${fmtNum(c.median)}</td><td>${fmtNum(c.std)}</td><td>–</td>` :
         c.kind === 'datetime' ? `<td>${esc(c.min)}</td><td>${esc(c.max)}</td><td>–</td><td>–</td><td>–</td><td>–</td>` :
         `<td>–</td><td>–</td><td>–</td><td>–</td><td>–</td><td>${(c.unique ?? 0).toLocaleString()}</td>`) + '</tr>').join('') + '</tbody>';
  }

  // ---------------------------------------------------------------- chart
  const cbody = () => ({...qbody(), x: $('#c-x').value, y: $$('#c-y input:checked').map(i => i.value), resample: $('#c-res').value, agg: $('#c-agg').value});
  $('#c-plot').onclick = async () => {
    try {
      const d = await J('/api/lab/series', cbody()); $('#lab-err').textContent = '';
      $('#c-note').textContent = `${d.n_points.toLocaleString()} points from ${d.n_source.toLocaleString()} rows (${d.method}).`;
      const norm = $('#c-norm').checked;
      const ds = Object.keys(d.series).map((k, i) => { let v = d.series[k];
        if (norm) { const f = v.filter(x => x != null), lo = Math.min(...f), hi = Math.max(...f); v = v.map(x => x == null ? null : hi === lo ? 50 : (x - lo) / (hi - lo) * 100); }
        return {label: k, data: v, borderColor: COLORS[i % COLORS.length], borderWidth: 1.6, pointRadius: d.n_points < 120 ? 2.5 : 0, tension: 0, spanGaps: true}; });
      S.chart && S.chart.destroy();
      S.chart = new Chart($('#lab-chart'), {type: 'line', data: {labels: d.labels, datasets: ds},
        options: {animation: false, interaction: {mode: 'index', intersect: false}, scales: {x: {ticks: {maxTicksLimit: 10, autoSkip: true}}, y: {title: {display: norm, text: '% of series range'}}}}});
    } catch (e) { $('#lab-err').textContent = e.message; }
  };
  $('#c-export').onclick = () => download({...cbody(), mode: 'series', format: 'csv'});

  // ---------------------------------------------------------------- tasks
  $('#t-dp').onclick = async () => {
    try { const d = await J('/api/lab/dateparts', {id: S.id, col: $('#t-dp-col').value}); $('#t-dp-msg').innerHTML = '<span class="good">Added. See the new columns in the Table tab.</span>'; openInfo(d); }
    catch (e) { $('#t-dp-msg').innerHTML = `<span class="text-danger">${esc(e.message)}</span>`; }
  };
  async function profileStatus() {
    try {
      const r = await J('/api/lab/profiles'); $('#t-cp-r').innerHTML = r.regions.map(x => `<option ${x === r.home ? 'selected' : ''}>${esc(x)}</option>`).join('');
      const keys = Object.keys(r.profiles);
      $('#t-cp-active').innerHTML = keys.length ? 'Active in the scheduler: ' + keys.map(k => `<b>${esc(k)}</b> from ${esc(r.profiles[k].source)} (${r.profiles[k].rows.toLocaleString()} hourly rows) <a href="#" data-r="${esc(k)}" class="rs">reset to assumed curve</a>`).join('; ') +
        '<div class="text-muted">The Dashboard uses it now. Run <code>python experiments.py</code> to refresh the Experiments tab.</div>' : 'No uploaded profile is active: the scheduler uses the assumed daily curve.';
      $$('#t-cp-active .rs').forEach(a => a.onclick = async e => { e.preventDefault(); await J('/api/lab/profiles/reset', {region: a.dataset.r}); profileStatus(); });
    } catch (e) { /* ignore */ }
  }
  async function cp(apply) {
    const msg = $('#t-cp-msg');
    try {
      const region = $('#t-cp-r').value;
      const [d, g] = await Promise.all([J('/api/lab/carbon_profile', {id: S.id, date_col: $('#t-cp-d').value, wind: $('#t-cp-w').value, solar: $('#t-cp-s').value,
        total: $('#t-cp-t').value, region, apply}), J('/api/grid')]);
      const mean = g.regions[region].annual_gco2, hours = [...Array(24).keys()];
      msg.innerHTML = `<span class="good">${apply ? 'Applied.' : 'Preview.'}</span> ${d.rows_used.toLocaleString()} hourly rows (${esc(d.from_)} → ${esc(d.to)}); average wind+solar share ${d.mean_renewable_share_pct}%; ` +
        `the daily swing is ${d.swing_pct}% of the average (the assumed curve is 40%). Region annual mean ${mean} gCO₂/kWh (${g.regions[region].year}, Ember).`;
      const cosine = hours.map(h => mean * (1 + 0.2 * Math.cos(2 * Math.PI * (h - 20) / 24)));
      $('#t-cp-chart').style.display = ''; S.pchart && S.pchart.destroy();
      S.pchart = new Chart($('#t-cp-chart'), {type: 'line', data: {labels: hours.map(h => h + ':00'), datasets: [
        {label: 'From your data (gCO₂/kWh)', data: d.factors.map(f => Math.round(f * mean * 10) / 10), borderColor: '#16a34a', tension: .3},
        {label: 'Assumed curve', data: cosine.map(v => Math.round(v * 10) / 10), borderColor: '#94a3b8', borderDash: [5, 4], tension: .3, pointRadius: 0}]},
        options: {animation: false, scales: {x: {title: {display: true, text: 'local hour of day'}}}}});
      if (apply) profileStatus();
    } catch (e) { msg.innerHTML = `<span class="text-danger">${esc(e.message)}</span>`; }
  }
  $('#t-cp-prev').onclick = () => cp(false); $('#t-cp-apply').onclick = () => cp(true);

  // ---------------------------------------------------------------- misc wiring
  $$('#lab-tabs a').forEach(a => a.onclick = e => { e.preventDefault(); $$('#lab-tabs a').forEach(x => x.classList.remove('active')); a.classList.add('active');
    ['table', 'stats', 'chart', 'tasks'].forEach(p => $('#lab-p-' + p).style.display = p === a.dataset.p ? '' : 'none'); });
  $('#lab-sheet').onchange = async e => { try { openInfo(await J('/api/lab/sheet', {id: S.id, sheet: e.target.value})); } catch (er) { $('#lab-err').textContent = er.message; } };
  $('#lab-del').onclick = async () => { if (!confirm('Remove this file from the server?')) return; await J('/api/lab/' + S.id, null, 'DELETE'); S.id = null; $('#lab-main').style.display = 'none'; recent(); };
  window.labInit = async () => {   // called when the tab opens
    recent(); profileStatus();
    if (!S.id) { try { const id = localStorage.getItem('lab_last'); if (id) openInfo(await J('/api/lab/info/' + id)); } catch (e) { /* file gone */ } }
  };
})();
