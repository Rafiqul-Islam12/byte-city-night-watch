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
function showTab(name) {
  if (!$('tab-' + name)) name = 'overview';
  document.querySelectorAll('.tab-btn').forEach((x) => x.classList.toggle('active', x.dataset.tab === name));
  document.querySelectorAll('.tab').forEach((t) => t.classList.add('hidden'));
  $('tab-' + name).classList.remove('hidden');
  state.tab = name;
  refresh();
}
document.querySelectorAll('.tab-btn').forEach((b) => b.addEventListener('click', () => {
  history.replaceState(null, '', '#' + b.dataset.tab);
  showTab(b.dataset.tab);
}));
window.addEventListener('hashchange', () => showTab(location.hash.slice(1)));

// ---------------------------------------------------------------- header: /health + Dhaka clock
async function pollHealth() {
  let ok = false;
  try { const r = await fetch('/health', { cache: 'no-store' }); ok = r.ok && (await r.json()).status === 'ok'; } catch (e) { ok = false; }
  $('live-dot').classList.toggle('down', !ok);
  $('health-text').textContent = ok ? 'Grader-ready · /health OK' : '/health FAILED';
}
function tickClock() {
  $('dhaka-time').textContent = new Date().toLocaleTimeString('en-GB', { timeZone: 'Asia/Dhaka', hour12: false });
}
pollHealth(); setInterval(pollHealth, 10000);
tickClock(); setInterval(tickClock, 1000);

// ---------------------------------------------------------------- toasts for new HOLD / FREEZE declines
function toast(html, cls) {
  const el = document.createElement('div');
  el.className = 'toast ' + (cls || '');
  el.innerHTML = html;
  $('toasts').appendChild(el);
  setTimeout(() => el.remove(), 4000);
}
const seen = new Set();
let primed = false;
async function watchAlerts() {
  if (state.paused) return;
  try {
    const evs = await api('/ui-api/events?limit=30');
    const fresh = [];
    evs.forEach((e) => {
      const k = `${e.session_id}|${e.seq}|${e.t}`;
      if (seen.has(k)) return;
      seen.add(k);
      fresh.push(e);
    });
    if (primed) fresh.reverse().slice(-4).forEach((e) => {
      const b = e.body || {};
      const freeze = b.decision === 'DECLINE' && (b.actions || []).some((a) => a.type === 'FREEZE');
      if (!freeze && b.decision !== 'HOLD') return;
      const amt = typeof (e.request || {}).amount === 'number' ? ' · ৳ ' + fmt(e.request.amount) : '';
      toast(`<div class="font-semibold">${freeze ? '❄ DECLINE + FREEZE' : '⏸ HOLD'}${amt}</div>
        <div class="text-xs text-gray-600">${esc(e.session_id)} · seq ${e.seq} · ${esc((b.reason_codes || []).join(', '))}</div>`, freeze ? '' : 'hold');
    });
    primed = true;
  } catch (e) { /* dashboard only */ }
}
watchAlerts(); setInterval(watchAlerts, 2000);

// ---------------------------------------------------------------- KPI count-up
const kpiPrev = {};
function countUp(el) {
  const to = +el.dataset.to, key = el.dataset.k, pre = el.dataset.pre || '';
  const from = kpiPrev[key] ?? 0;
  kpiPrev[key] = to;
  if (from === to) { el.textContent = pre + fmt(to); return; }
  const t0 = performance.now(), dur = 700;
  const step = (now) => {
    const p = Math.min(1, (now - t0) / dur), v = from + (to - from) * (1 - Math.pow(1 - p, 3));
    el.textContent = pre + fmt(Math.round(v));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
const num = (k, v, pre = '') => (typeof v === 'number'
  ? `<span class="cnt" data-k="${k}" data-to="${v}" data-pre="${pre}">${pre}${fmt(kpiPrev[k] ?? 0)}</span>` : '—');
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
    kpi('Events', num('ev', o.events), `${fmt(o.requests)} requests (incl. duplicates)`),
    kpi('Live nights', num('ln', o.live_nights), `${fmt(o.sessions)} sessions seen`),
    kpi('APPROVE', num('ap', d.APPROVE)), kpi('HOLD', num('ho', d.HOLD)), kpi('DECLINE', num('de', d.DECLINE)), kpi('ACK', num('ak', d.ACK)),
    kpi('Taka protected', num('tk', o.taka_protected, '৳ '), 'held + declined money-out'),
    kpi('Frozen accounts', num('fr', o.frozen_accounts)), kpi('Open holds', num('oh', o.open_holds)),
    kpi('Latency p50', o.p50_ms === null ? '—' : o.p50_ms.toFixed(1) + ' ms'),
    kpi('Latency p95', o.p95_ms === null ? '—' : o.p95_ms.toFixed(1) + ' ms'),
    kpi('Compiler', `${src.parser}/${src.llm}/${src.cache}`, `parser / LLM / cache · ${src.failed} failed`),
  ].join('');
  document.querySelectorAll('#kpis .cnt').forEach(countUp);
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

// ---------------------------------------------------------------- shared: session pickers
async function fillSessions(selectIds) {
  const list = await api('/ui-api/sessions');
  selectIds.forEach(([id, allLabel]) => {
    const sel = $(id), cur = sel.value;
    const opts = (allLabel ? [`<option value="">${allLabel}</option>`] : [])
      .concat(list.slice().reverse().map((s) => `<option value="${esc(s.session_id)}">${esc(s.session_id)}${s.ended ? ' (ended)' : ''}</option>`));
    sel.innerHTML = opts.join('');
    if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
  });
  return list;
}

// ---------------------------------------------------------------- 2. Live feed + drawer
const TYPES = ['SESSION_START', 'RULES_UPDATE', 'SESSION_END', 'TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY',
  'SALARY_CREDIT', 'REMITTANCE_IN', 'LOGIN', 'DEVICE_CHANGE', 'SIM_SWAP', 'PASSWORD_RESET', 'BENEFICIARY_ADD', 'ANALYST_VERDICT'];
$('f-type').innerHTML += TYPES.map((t) => `<option>${t}</option>`).join('');
['f-session', 'f-type', 'f-decision'].forEach((id) => $(id).addEventListener('change', refresh));

RENDER.feed = async () => {
  await fillSessions([['f-session', 'All sessions']]);
  const q = new URLSearchParams({ limit: 200 });
  if ($('f-session').value) q.set('session', $('f-session').value);
  if ($('f-type').value) q.set('type', $('f-type').value);
  if ($('f-decision').value) q.set('decision', $('f-decision').value);
  const evs = await api('/ui-api/events?' + q);
  state.events = evs;
  $('feed-empty').classList.toggle('hidden', evs.length > 0);
  $('feed-count').textContent = `${evs.length} shown (newest first)`;
  $('feed-body').innerHTML = evs.map((e, i) => {
    const b = e.body || {}, r = e.request || {};
    return `<tr class="border-t hover:bg-cream cursor-pointer" data-i="${i}">
      <td class="py-1.5 pr-3 text-xs text-gray-500">${new Date(e.t * 1000).toLocaleTimeString()}</td>
      <td class="pr-3 text-xs">${esc(e.session_id || '—')}</td><td class="pr-3">${e.seq ?? '—'}${e.duplicate ? ' <span class="chip c-ACK">dup</span>' : ''}</td>
      <td class="pr-3 text-xs">${esc(e.type || '—')}</td><td class="pr-3">${decisionChip(e)}</td>
      <td class="pr-3 text-xs">${esc((b.reason_codes || []).join(', '))}</td>
      <td class="pr-3 text-right">${typeof r.amount === 'number' ? fmt(r.amount) : ''}</td>
      <td class="pr-3 text-right">${typeof b.balance_after === 'number' ? fmt(b.balance_after) : ''}</td>
      <td class="text-right text-xs">${e.latency_ms.toFixed(1)}</td></tr>`;
  }).join('');
};
$('feed-body').addEventListener('click', (ev) => {
  const tr = ev.target.closest('tr[data-i]');
  if (tr) openDrawer(state.events[+tr.dataset.i]);
});

const STEPS = ['Money in', 'Frozen', 'Funds', 'Rules', 'Hold capacity', 'Freeze', 'Apply'];
const MONEY_IN = ['SALARY_CREDIT', 'REMITTANCE_IN'], MONEY_OUT = ['TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY'];

function pipeline(e) {
  // which steps ran (on) and which step produced the answer (end)
  const b = e.body || {}, reasons = b.reason_codes || [], on = new Set(), end = new Set();
  if (e.status !== 200 || !(MONEY_IN.includes(e.type) || MONEY_OUT.includes(e.type))) return { on, end, note:
    e.status !== 200 ? `Answered before the pipeline: ${e.status} ${e.error || ''}` : 'Not a money event: ACK, no pipeline.' };
  if (MONEY_IN.includes(e.type)) { on.add(0); on.add(6); end.add(0); return { on, end, note: 'Money in: credited, no rules.' }; }
  on.add(0); on.add(1);
  if (reasons[0] === 'ACCOUNT_FROZEN') { end.add(1); return { on, end, note: 'Account frozen: declined at step 2.' }; }
  on.add(2);
  if (reasons[0] === 'INSUFFICIENT_FUNDS') { end.add(2); return { on, end, note: 'Insufficient funds: declined at step 3.' }; }
  [3, 4, 5, 6].forEach((i) => on.add(i));
  end.add(3);
  if (reasons[0] === 'HOLD_CAPACITY_EXCEEDED') end.add(4);
  if ((b.actions || []).some((a) => a.type === 'FREEZE')) end.add(5);
  return { on, end, note: `Rules decided ${b.decision}${(b.matched_rules || []).length ? ' via ' + b.matched_rules.join(', ') : ' (default)'}.` };
}

function openDrawer(e) {
  if (!e) return;
  $('dr-title').textContent = `${e.session_id || '?'} · seq ${e.seq ?? '?'} · ${e.type || 'invalid'}`;
  const p = pipeline(e);
  $('dr-pipe').innerHTML = STEPS.map((s, i) => `<span class="step ${p.end.has(i) ? 'end' : p.on.has(i) ? 'on' : ''} rounded-lg px-2 py-1 text-xs font-medium">${i + 1}. ${s}</span>`
    + (i < STEPS.length - 1 ? '<span class="text-gray-400 self-center">→</span>' : '')).join('')
    + `<div class="w-full text-xs text-gray-600 mt-2">${esc(p.note)}</div>`;
  const facts = (e.body || {}).facts || {};
  const fk = Object.keys(facts);
  $('dr-facts').innerHTML = fk.length ? `<table class="w-full text-sm">${fk.map((k) => `<tr class="border-t">
    <td class="py-1 pr-2 font-mono text-xs">${esc(k)}</td><td class="text-right font-mono text-xs">${esc(JSON.stringify(facts[k]))}</td></tr>`).join('')}</table>`
    : '<div class="text-gray-500 text-sm">No facts (event did not reach the rule engine, or no rule reads one).</div>';
  $('dr-resp').textContent = `HTTP ${e.status}\n` + JSON.stringify(e.body, null, 2);
  $('dr-req').textContent = JSON.stringify(e.request, null, 2);
  $('drawer').classList.remove('translate-x-full');
  $('drawer-bg').classList.remove('hidden');
}
function closeDrawer() { $('drawer').classList.add('translate-x-full'); $('drawer-bg').classList.add('hidden'); }
$('dr-close').addEventListener('click', closeDrawer);
$('drawer-bg').addEventListener('click', closeDrawer);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });

// ---------------------------------------------------------------- 3. Rules & Playground
function tree(c) {
  if (!c || typeof c !== 'object') return '<span class="text-gray-400">—</span>';
  for (const k of ['all', 'any']) if (Array.isArray(c[k])) {
    const kids = c[k].length ? c[k].map((x) => `<li class="mt-1">${tree(x)}</li>`).join('')
      : `<li class="mt-1 text-xs text-gray-500">(empty: ${k === 'all' ? 'always true' : 'never true'})</li>`;
    return `<span class="chip tree-${k}">${k.toUpperCase()}</span><ul class="ml-4 border-l-2 border-gray-200 pl-2">${kids}</ul>`;
  }
  if (c.not) return `<span class="chip tree-not">NOT</span><ul class="ml-4 border-l-2 border-gray-200 pl-2"><li class="mt-1">${tree(c.not)}</li></ul>`;
  const unknown = String(c.fact).startsWith('unknown.');
  return `<span class="font-mono text-xs ${unknown ? 'text-red-600' : ''}">${esc(c.fact)}</span>
    <span class="chip c-ACK">${esc(c.op)}</span>${c.op === 'is_missing' ? '' : ` <span class="font-mono text-xs">${esc(JSON.stringify(c.value))}</span>`}`;
}

function sourceBadge(src, verified) {
  const s = String(src || 'none');
  const cls = s.startsWith('parser') ? 'c-APPROVE' : s === 'cache' ? 'c-ACK' : s === 'none' ? 'c-DECLINE' : 'c-HOLD';
  return `<span class="chip ${cls}">${esc(s)}${verified === false ? ' · unverified' : ''}</span>`;
}

function outcome(t, stop) {
  if (!t) return '';
  return `<span class="chip c-${t.decision}">${t.decision}</span> <span class="text-xs">${esc(t.reason)}</span>
    ${t.freeze ? '<span class="chip c-DECLINE">freeze</span>' : ''} <span class="chip c-ACK">${stop ? 'stop' : 'continue'}</span>`;
}

RENDER.rules = async () => {
  const list = await fillSessions([['r-session', '']]);
  const sid = $('r-session').value;
  if (!sid) { $('rules-list').innerHTML = '<div class="text-gray-500 text-center py-8">No nights yet. Run the practice night →</div>'; return; }
  const r = await api('/ui-api/rules/' + encodeURIComponent(sid));
  const head = `<div class="text-xs text-gray-500">version ${esc(r.version)} · default ${outcome({ decision: r.default?.decision, reason: r.default?.reason }, false)}</div>`;
  $('rules-list').innerHTML = head + (r.rules.length ? r.rules.map((x) => `
    <div class="border rounded-xl p-3 ${x.enabled ? '' : 'opacity-50'}">
      <div class="flex flex-wrap items-center gap-2 mb-2"><span class="font-semibold">${esc(x.id)}</span>
        <span class="text-xs text-gray-500">priority ${esc(x.priority)}</span>${x.enabled ? '' : '<span class="chip c-ACK">disabled</span>'}
        <span class="ml-auto">${x.enabled ? sourceBadge(x.source, x.verified) : ''}</span></div>
      <div class="grid md:grid-cols-2 gap-3">
        <p class="text-sm bg-cream rounded-lg p-2">${esc(x.text)}</p>
        <div class="text-sm">${x.compiled ? tree(x.compiled.when) + '<div class="mt-2">' + outcome(x.compiled.then, x.compiled.stop) + '</div>'
          : '<span class="text-gray-500 text-xs">not compiled</span>'}</div>
      </div></div>`).join('') : '<div class="text-gray-500 py-6 text-center">This ruleset has no rules (default only).</div>');
  void list;
};
$('r-session').addEventListener('change', refresh);

$('pg-go').addEventListener('click', async () => {
  const text = $('pg-text').value.trim() || $('pg-text').placeholder;
  $('pg-out').innerHTML = '<span class="text-gray-500">compiling…</span>';
  try {
    const r = await api('/ui-api/compile', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ text }) });
    const rec = r.record || {};
    $('pg-out').innerHTML = r.compiled
      ? `<div class="mb-2">${sourceBadge(rec.source, rec.verified)} <span class="text-xs text-gray-500">${rec.latency_ms} ms</span></div>
         ${tree(r.compiled.when)}<div class="mt-2">${outcome(r.compiled.then, r.compiled.stop)}</div>
         ${(rec.warnings || []).length ? `<div class="text-xs text-gray-500 mt-2">${esc(rec.warnings.join('; '))}</div>` : ''}`
      : `<div class="text-red-600">Could not compile (would be 422): ${esc((rec.errors || []).join('; '))}</div>`;
  } catch (e) {
    $('pg-out').innerHTML = `<div class="text-red-600">${e.status === 429 ? `Rate limit: try again in ${e.body.retry_after_s} s` : esc(e.message)}</div>`;
  }
});

$('pr-go').addEventListener('click', async () => {
  $('pr-go').disabled = true;
  $('pr-out').innerHTML = '<span class="text-gray-500">replaying Night 0…</span>';
  try {
    const r = await api('/ui-api/practice', { method: 'POST' });
    $('pr-out').innerHTML = `<div class="font-semibold mb-2" style="color:${r.passed === r.total ? C.green : C.red}">${r.passed}/${r.total} match · ${esc(r.session_id)}</div>
      <table class="w-full text-xs">${r.rows.map((x) => `<tr class="border-t align-top">
        <td class="py-1 pr-1">${x.ok ? '<span style="color:#138A3F">✔</span>' : '<span class="text-red-600">✘</span>'}</td>
        <td class="pr-1">${x.seq}</td><td class="pr-1">${esc(x.type)}</td>
        <td class="pr-1">exp ${esc(x.expected.body?.decision || x.expected.status)}</td>
        <td>got ${esc(x.actual.body?.decision || x.actual.body?.error || x.actual.status)}${x.ok ? '' : `<div class="text-red-600">${esc(x.diff.join('; '))}</div>`}</td></tr>`).join('')}</table>`;
    $('r-session').value = r.session_id;
  } catch (e) {
    $('pr-out').innerHTML = `<div class="text-red-600">${esc(e.message)}</div>`;
  } finally { $('pr-go').disabled = false; }
});

// ---------------------------------------------------------------- 4. Night explorer
const KINDS = { processed: ['#DCF5E3', '#0E6B30'], waited: ['#FFF1C2', '#8A6A00'], given_up: ['#FDE0DC', '#A3261A'],
  duplicate: ['#E8ECEA', '#44524A'], invalid: ['#F3E1F5', '#7A2A86'], rejected: ['#F3E1F5', '#7A2A86'] };
$('x-legend').innerHTML = Object.entries(KINDS).map(([k, [bg, fg]]) =>
  `<span class="chip" style="background:${bg};color:${fg}">${k.replace('_', ' ')}</span>`).join('');
$('x-session').addEventListener('change', refresh);
const PALETTE = [C.green, C.gold, C.red, C.purple, '#2F7FC1', '#E07B39', C.deep, '#6B8E23'];

RENDER.explorer = async () => {
  const list = await fillSessions([['x-session', '']]);
  const sid = $('x-session').value;
  $('x-empty').classList.toggle('hidden', !!sid);
  $('x-body').classList.toggle('hidden', !sid);
  if (!sid) return;
  const d = await api('/ui-api/session/' + encodeURIComponent(sid));
  $('x-timeline').innerHTML = d.timeline.length ? d.timeline.map((t) => {
    const [bg, fg] = KINDS[t.kind] || KINDS.processed;
    const tip = `${t.type || ''} ${t.decision || t.error || ''} ${t.latency_ms !== null ? t.latency_ms + ' ms' : ''}`.trim();
    return `<span title="${esc(tip)}" class="chip" style="background:${bg};color:${fg}">#${t.seq ?? '?'} ${esc(t.kind === 'processed' ? (t.decision || '') : t.kind.replace('_', ' '))}</span>`;
  }).join('') : '<span class="text-gray-500 text-sm">No requests recorded for this session (older than the 2000-event buffer).</span>';
  const accts = Object.keys(d.balances);
  const seqs = [...new Set(accts.flatMap((a) => d.balances[a].map((p) => p.seq)))].sort((a, b) => a - b);
  chart('ch-balance', 'line', { labels: seqs.map((s) => '#' + s), datasets: accts.map((a, i) => {
    const m = new Map(d.balances[a].map((p) => [p.seq, p.balance]));
    let last = null;
    return { label: `${a} (now ${fmt(d.available[a])})`, data: seqs.map((s) => (m.has(s) ? (last = m.get(s)) : last)),
      borderColor: PALETTE[i % PALETTE.length], backgroundColor: PALETTE[i % PALETTE.length], stepped: true, pointRadius: 2 };
  }) }, { scales: { y: { ticks: { callback: (v) => '৳' + Number(v).toLocaleString('en-US') } } } });
  $('x-frozen').innerHTML = d.frozen.length ? d.frozen.map((a) => `<span class="chip c-DECLINE mr-1">❄ ${esc(a)}</span>`).join('')
    : '<span class="text-gray-500 text-sm">None</span>';
  $('x-fraud').innerHTML = d.confirmed_fraud.length ? d.confirmed_fraud.map((a) => `<span class="chip c-ERR mr-1">${esc(a)}</span>`).join('')
    : '<span class="text-gray-500 text-sm">None</span>';
  $('x-holds').innerHTML = d.holds.length ? `<table class="w-full text-sm"><thead class="text-xs text-gray-500 text-left">
    <tr><th class="py-1">Seq</th><th>Account</th><th class="text-right">Amount</th><th>INTERNAL payee</th><th>Status</th></tr></thead>
    ${d.holds.map((h) => `<tr class="border-t"><td class="py-1">${h.seq}</td><td>${esc(h.account_id)}</td>
      <td class="text-right">${fmt(h.amount)}</td><td>${esc(h.receiver || '—')}</td>
      <td>${h.open ? '<span class="chip c-HOLD">open</span>' : '<span class="chip c-ACK">resolved</span>'}</td></tr>`).join('')}</table>`
    : '<span class="text-gray-500 text-sm">No holds in this night.</span>';
  void list;
};

showTab(location.hash.slice(1) || 'overview');
