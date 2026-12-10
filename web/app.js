// Night Watch dashboard: vanilla JS, polls /ui-api/* every 2 s (pause toggle).
const C = { deep: '#0E6B30', green: '#138A3F', light: '#1FA34A', gold: '#F2C511', ink: '#1E2A22',
            red: '#D9553F', grey: '#9AA79F', purple: '#8E4AA0' };
const DEC_COLORS = { APPROVE: C.light, HOLD: C.gold, DECLINE: C.red, ACK: C.grey };
const state = { tab: 'overview', paused: false, charts: {}, events: [] };
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (n) => (n === null || n === undefined) ? '—' : Number(n).toLocaleString('en-US');

async function api(path, opts) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(body.error || r.status), { status: r.status, body });
  return body;
}

function setStatus(ok, text) {
  $('status-dot').style.background = ok ? C.gold : C.red;
  $('status-text').textContent = text;
}

function chart(id, type, data, options = {}) {
  const old = state.charts[id];
  if (old && old.config.type === type) {
    old.data.labels = data.labels;
    old.data.datasets.forEach((ds, i) => { if (data.datasets[i]) Object.assign(ds, data.datasets[i]); });
    if (data.datasets.length !== old.data.datasets.length) old.data.datasets = data.datasets;
    old.update('none');
    return old;
  }
  if (old) old.destroy();
  state.charts[id] = new Chart($(id), { type, data, options: Object.assign({
    responsive: true, maintainAspectRatio: false, animation: false,
    plugins: { legend: { labels: { font: { family: 'Poppins' } } } } }, options) });
  return state.charts[id];
}

function decisionChip(e) {
  if (e.decision) return `<span class="chip c-${e.decision}">${e.decision}</span>`;
  return `<span class="chip c-ERR">${e.status} ${esc(e.error || '')}</span>`;
}

// ---------------------------------------------------------------- tabs / refresh loop
document.querySelectorAll('.tab-btn').forEach((b) => b.addEventListener('click', () => {
  document.querySelectorAll('.tab-btn').forEach((x) => x.classList.toggle('active', x === b));
  document.querySelectorAll('.tab').forEach((t) => t.classList.add('hidden'));
  $('tab-' + b.dataset.tab).classList.remove('hidden');
  state.tab = b.dataset.tab;
  refresh();
}));
$('pause').addEventListener('click', () => {
  state.paused = !state.paused;
  $('pause').textContent = state.paused ? 'Resume' : 'Pause';
  setStatus(!state.paused, state.paused ? 'paused' : 'live');
});

const RENDER = {};
async function refresh() {
  try {
    if (RENDER[state.tab]) await RENDER[state.tab]();
    if (!state.paused) setStatus(true, 'live · ' + new Date().toLocaleTimeString());
  } catch (e) {
    setStatus(false, 'offline: ' + e.message);
  }
}
setInterval(() => { if (!state.paused) refresh(); }, 2000);

// ---------------------------------------------------------------- 1. Overview
function kpi(label, value, sub = '') {
  return `<div class="card p-3"><div class="text-xs text-gray-500">${label}</div>
    <div class="text-2xl font-bold" style="color:${C.gold};text-shadow:0 1px 0 rgba(0,0,0,.08)">${value}</div>
    <div class="text-[11px] text-gray-500">${sub}</div></div>`;
}

RENDER.overview = async () => {
  const o = await api('/ui-api/overview');
  const d = o.decisions, src = o.compiler_sources;
  $('kpis').innerHTML = [
    kpi('Events', fmt(o.events), `${fmt(o.requests)} requests (incl. duplicates)`),
    kpi('Live nights', fmt(o.live_nights), `${fmt(o.sessions)} sessions seen`),
    kpi('APPROVE', fmt(d.APPROVE)), kpi('HOLD', fmt(d.HOLD)), kpi('DECLINE', fmt(d.DECLINE)), kpi('ACK', fmt(d.ACK)),
    kpi('Taka protected', '৳ ' + fmt(o.taka_protected), 'held + declined money-out'),
    kpi('Frozen accounts', fmt(o.frozen_accounts)), kpi('Open holds', fmt(o.open_holds)),
    kpi('Latency p50', o.p50_ms === null ? '—' : o.p50_ms.toFixed(1) + ' ms'),
    kpi('Latency p95', o.p95_ms === null ? '—' : o.p95_ms.toFixed(1) + ' ms'),
    kpi('Compiler', `${src.parser}/${src.llm}/${src.cache}`, `parser / LLM / cache · ${src.failed} failed`),
  ].join('');
  const dl = Object.keys(d);
  chart('ch-decisions', 'doughnut', { labels: dl, datasets: [{ data: dl.map((k) => d[k]),
    backgroundColor: dl.map((k) => DEC_COLORS[k]) }] }, { cutout: '62%' });
  chart('ch-rate', 'line', { labels: o.events_per_min.map((x) => x.min_ago === 0 ? 'now' : `-${x.min_ago}m`),
    datasets: [{ label: 'requests', data: o.events_per_min.map((x) => x.count), borderColor: C.green,
      backgroundColor: 'rgba(31,163,74,.15)', fill: true, tension: .3, pointRadius: 0 }] },
    { plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { precision: 0 } } } });
  const rk = Object.keys(o.reason_codes);
  chart('ch-reasons', 'bar', { labels: rk.length ? rk : ['(none yet)'], datasets: [{ data: rk.map((k) => o.reason_codes[k]),
    backgroundColor: C.green, borderRadius: 6 }] },
    { indexAxis: 'y', plugins: { legend: { display: false } }, scales: { x: { beginAtZero: true, ticks: { precision: 0 } } } });
  const ek = Object.keys(o.error_codes);
  chart('ch-errors', 'bar', { labels: ek.length ? ek : ['(none yet)'], datasets: [{ data: ek.map((k) => o.error_codes[k]),
    backgroundColor: ek.map((k) => k.startsWith('400') ? C.gold : k.startsWith('409') ? C.purple : C.red), borderRadius: 6 }] },
    { plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { precision: 0 } } } });
};

refresh();
