// ═══════════════════════════════════════════════════════════════════════════════
// REPORTS: the table and chart of a custom report (backend card_reports.compute), drawn the same
// way under an Assistant answer and in Cards → Insights → Your reports. Every number comes from
// Flow; text is set with textContent, never innerHTML. Loaded after index.html's inline script
// (fmt, fmtFull, GRID, TICK) and before cards.js / ask.js.
// ═══════════════════════════════════════════════════════════════════════════════

const RP_COLORS = ['#378ADD', '#D85A30', '#5DCAA5', '#7F77DD', '#BA7517', '#D4537E', '#63A02A', '#0EA5E9',
  '#4338CA', '#A16207', '#0D9488', '#C2410C', '#9333EA', '#16A34A', '#64748B'];
const RP_GROUP_WORDS = {none: '', category: 'Category', subcategory: 'Subcategory', detail: 'Detail',
  merchant: 'Merchant', card: 'Card'};

function rpEl(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined && text !== null) el.textContent = text;
  return el;
}

// Charts whose canvas has left the page (a re-rendered chat log, a closed tab) are destroyed.
function rpSweep() {
  if (typeof Chart === 'undefined') return;
  Object.values(Chart.instances || {}).forEach(c => { if (c.canvas && !c.canvas.isConnected) c.destroy(); });
}

function rpColor(result, label, i) {
  const l1 = typeof CD_L1_COLORS !== 'undefined' && result.group_by === 'category' ? CD_L1_COLORS[label] : null;
  if (label.startsWith('Everything else')) return '#9CA3AF';
  return l1 || RP_COLORS[i % RP_COLORS.length];
}

// Axis labels: like fmt, but $1.5K rather than a second "$1K".
function rpTick(v) {
  const a = Math.abs(v), sign = v < 0 ? '-' : '';
  if (a >= 1e6) return sign + '$' + +(a / 1e6).toFixed(2) + 'M';
  if (a >= 1e3) return sign + '$' + +(a / 1e3).toFixed(a >= 1e4 ? 0 : 1) + 'K';
  return sign + '$' + Math.round(a);
}

function rpChartConfig(result) {
  const rows = result.rows;
  const money = {callbacks: {label: ctx => ' ' + (ctx.dataset.label ? ctx.dataset.label + ': ' : '') +
    fmtFull(ctx.parsed[ctx.chart.options.indexAxis === 'y' ? 'x' : 'y'])}};
  const base = {responsive: true, maintainAspectRatio: false, animation: false,
    plugins: {legend: {display: true, position: 'bottom', labels: {color: TICK, boxWidth: 10, font: {size: 11}}}, tooltip: money},
    scales: {x: {grid: {display: false}, ticks: {color: TICK, maxRotation: 0, autoSkip: true}},
             y: {grid: {color: GRID}, ticks: {color: TICK, callback: rpTick}}}};
  if (result.columns_kind === 'months') {
    const labels = result.columns.map(c => c.label);
    const line = result.chart === 'line';
    const datasets = rows.map((r, i) => {
      const c = rpColor(result, r.label, i);
      return {label: r.label, data: r.values, backgroundColor: c, borderColor: c, borderRadius: line ? 0 : 3,
              tension: 0, pointRadius: 2, fill: false};
    });
    if (result.chart === 'stacked') { base.scales.x.stacked = true; base.scales.y.stacked = true; }
    if (rows.length <= 1) base.plugins.legend.display = false;
    return {type: line ? 'line' : 'bar', data: {labels, datasets}, options: base};
  }
  const labels = rows.map(r => r.label);
  if (result.columns_kind === 'periods') {
    const datasets = result.columns.map((c, i) => ({label: c.label, data: rows.map(r => r.values[i]),
      backgroundColor: i ? '#378ADD' : 'rgba(136,136,136,0.45)', borderRadius: 3}));
    return {type: 'bar', data: {labels, datasets}, options: base};
  }
  base.plugins.legend.display = false;
  base.indexAxis = 'y';
  base.scales = {x: {grid: {color: GRID}, ticks: {color: TICK, callback: rpTick}},
                 y: {grid: {display: false}, ticks: {color: TICK, autoSkip: false}}};
  return {type: 'bar', data: {labels, datasets: [{label: result.columns[0].label, data: rows.map(r => r.values[0]),
    backgroundColor: rows.map((r, i) => rpColor(result, r.label, i)), borderRadius: 3}]}, options: base};
}

function rpChangeCell(row) {
  const td = rpEl('td', 'num');
  if (row.change === undefined) return td;
  td.textContent = (row.change > 0 ? '+' : '') + fmtFull(row.change) +
    (row.change_pct !== null && row.change_pct !== undefined ? ` (${row.change_pct > 0 ? '+' : ''}${row.change_pct}%)` : '');
  if (row.change) td.classList.add(row.change > 0 ? 'rp-up' : 'rp-down');
  return td;
}

function rpTable(result) {
  const periods = result.columns_kind === 'periods';
  const many = result.columns_kind === 'months' && result.columns.length > 1;
  const table = rpEl('table', 'cd-table rp-table');
  const head = rpEl('tr');
  head.append(rpEl('th', '', RP_GROUP_WORDS[result.group_by] || ''));
  result.columns.forEach(c => head.append(rpEl('th', 'num', c.label)));
  if (many) head.append(rpEl('th', 'num', 'Total'));
  if (periods) head.append(rpEl('th', 'num', 'Change'));
  table.appendChild(rpEl('thead')).append(head);
  const body = table.appendChild(rpEl('tbody'));
  const line = (r, cls) => {
    const tr = rpEl('tr', cls);
    tr.append(rpEl('td', '', r.label));
    r.values.forEach(v => tr.append(rpEl('td', 'num', fmtFull(v))));
    if (many) tr.append(rpEl('td', 'num', fmtFull(r.total)));
    if (periods) tr.append(rpChangeCell(r));
    return tr;
  };
  result.rows.forEach(r => body.append(line(r)));
  if (!result.rows.length) {
    const tr = rpEl('tr'), td = rpEl('td', 'cd-muted', 'No matching card spending in this period.');
    td.colSpan = result.columns.length + 2;
    tr.append(td); body.append(tr);
  } else if (result.group_by !== 'none' && result.rows.length > 1) {
    table.appendChild(rpEl('tfoot')).append(line(result.totals, 'rp-total'));
  }
  return table;
}

// The report as a DOM element. opts.height: the chart's height in pixels.
function rpView(result, opts = {}) {
  const box = rpEl('div', 'rp-view');
  const meta = [result.period, ...(result.filters || [])];
  meta.push(`${result.count} charge${result.count === 1 ? '' : 's'}; card spending, refunds netted`);
  box.append(rpEl('div', 'rp-meta', meta.join(' · ')));
  (result.notes || []).forEach(n => box.append(rpEl('div', 'rp-note', '⚠ ' + n)));
  if (result.chart !== 'none' && result.rows.length && typeof Chart !== 'undefined') {
    const wrap = rpEl('div', 'chart-wrap rp-chart');
    const rows = result.columns_kind === 'total' ? result.rows.length : 0;
    wrap.style.height = (opts.height || Math.max(200, Math.min(420, 60 + rows * 26))) + 'px';
    const canvas = wrap.appendChild(rpEl('canvas'));
    box.append(wrap);
    // Chart.js sizes itself from the container, so draw once the element is on the page.
    requestAnimationFrame(() => {
      rpSweep();
      if (canvas.isConnected) new Chart(canvas, rpChartConfig(result));
    });
  }
  const scroll = rpEl('div', 'cd-scroll rp-scroll');
  scroll.append(rpTable(result));
  box.append(scroll);
  return box;
}
