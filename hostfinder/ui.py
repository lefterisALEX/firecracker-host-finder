"""Minimal web UI: shows the current table and lets you review a server with
the LLM on demand. Stdlib only (http.server). Runs alongside the poller.

Features: grouped/sortable table, client-side filters, auto-refresh, multi-select
batch review, per-server order links. On-demand AI scores are kept per server id
and persisted to ui.ai_file so they survive restarts and show as columns.
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import llm
from . import state as app_state


def row_to_dict(l, ai=None):
    ai = ai or {}
    return {
        "id": f"{l.source}:{l.id}",
        "raw_id": l.id,
        "source": l.source,
        "provider": l.provider,
        "is_reference": getattr(l, "is_reference", False),
        "cpu": l.cpu_name,
        "cores": l.cores,
        "threads": l.threads,
        "vs_cpu": getattr(l, "vs_cpu", None),
        "vs_ram": getattr(l, "vs_ram", None),
        "vs_stor": getattr(l, "vs_stor", None),
        "overall": getattr(l, "overall", None),
        "ram_gb": l.ram_gb,
        "disk_type": l.disk_type,
        "usable_disk_gb": l.usable_disk_gb,
        "bandwidth": l.bandwidth,
        "location": l.location,
        "price_month": l.price_month,
        "setup_fee": l.setup_fee,
        "usable_nodes": getattr(l, "usable_nodes", None),
        "price_per_node": getattr(l, "price_per_node", None),
        "zen2": l.zen2,
        "ref_cpu_match": getattr(l, "ref_cpu_match", False),
        "cpu_limited": getattr(l, "cpu_limited", False),
        "url": l.url,
        "ai_score": ai.get("score"),
        "ai_cpu": ai.get("cpu"),
        "ai_ram": ai.get("ram"),
        "ai_disk": ai.get("disk"),
        "ai_reason": ai.get("reason", ""),
        "is_new": getattr(l, "is_new", False),
        "is_fresh": getattr(l, "is_fresh", False),
        "first_seen": getattr(l, "first_seen", None),
    }


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Firecracker host finder</title>
<style>
  :root { color-scheme: dark; }
  body { font: 12px/1.3 system-ui, sans-serif; background:#0f1115; color:#e6e6e6; margin:0; padding:10px 12px; }
  h1 { font-size:15px; margin:0 0 2px; }
  .ref { color:#9ad; margin:0 0 6px; font-size:12px; }
  .controls { display:flex; gap:12px; align-items:center; margin:0 0 8px; flex-wrap:wrap; }
  label.chk { user-select:none; cursor:pointer; }
  .controls label.f { color:#8b93a1; }
  .controls input[type=number] { background:#1b1f27; color:#e6e6e6; border:1px solid #313745; border-radius:4px; padding:2px 4px; width:56px; font:inherit; }
  .controls input[type=number]::placeholder { color:#5f6b7d; }
  table { border-collapse: collapse; width:auto; }
  th, td { padding:2px 7px; border-bottom:1px solid #23262d; text-align:left; white-space:nowrap; }
  thead { position:sticky; top:0; z-index:2; }
  th { color:#8b93a1; font-weight:600; background:#0f1115; }
  th[data-sort] { cursor:pointer; user-select:none; }
  th[data-sort]:hover { color:#cdd6e6; }
  th .arrow { font-size:8px; color:#7fb3ff; }
  th.grphead { text-align:center; color:#5f6b7d; font-size:11px; text-transform:uppercase; letter-spacing:.6px; }
  th.grp, td.grp { border-left:2px solid #2b2f38; }
  tr.cand:hover { background:#171a21; }
  tr.reference { background:#131a24; }
  tr.reference td:first-child { color:#7fb3ff; font-weight:700; }
  td.num, th.num { text-align:right; }
  .z2 { color:#7CFC9A; font-weight:700; }
  .new { color:#4ea36f; font-size:9px; font-weight:800; margin-left:2px; vertical-align:super; }
  .fresh { color:#e0a458; font-size:9px; font-weight:800; margin-left:2px; vertical-align:super; }
  .order { color:#7fb3ff; font-size:11px; margin-left:6px; text-decoration:none; }
  .order:hover { text-decoration:underline; }
  .of { display:inline; margin:0; }
  .of button { background:none; border:none; color:#7fb3ff; font-size:11px; padding:0 0 0 6px; cursor:pointer; }
  .of button:hover { text-decoration:underline; }
  button { background:#2a2f3a; color:#e6e6e6; border:1px solid #3a4150; border-radius:5px; padding:3px 8px; cursor:pointer; }
  button:disabled { opacity:.5; cursor:default; }
  tr.hl { outline:2px solid #7fb3ff; }
  a { color:#7fb3ff; }
  .modal { position:fixed; inset:0; background:rgba(0,0,0,.6); display:none; align-items:center; justify-content:center; padding:20px; }
  .modal.open { display:flex; }
  .modal-box { background:#161922; border:1px solid #2b2f38; border-radius:10px; max-width:640px; width:100%; box-shadow:0 12px 40px rgba(0,0,0,.5); }
  .modal-head { display:flex; justify-content:space-between; align-items:center; padding:12px 16px; border-bottom:1px solid #23262d; font-weight:600; }
  .modal-head button { padding:2px 9px; }
  .modal-body { padding:16px; white-space:pre-wrap; line-height:1.5; }
  .score { font-size:22px; font-weight:800; color:#c9a0ff; margin-bottom:6px; }
  .sub { display:flex; gap:16px; color:#8b93a1; margin-bottom:10px; }
  .sub b { color:#c9a0ff; }
</style>
</head>
<body>
<h1>Firecracker host finder</h1>
<div class="ref" id="ref"></div>
<div class="controls">
  <label class="chk"><input type="checkbox" id="z2only"> Z2 only</label>
  <label class="chk"><input type="checkbox" id="newonly"> New only</label>
  <label class="chk"><input type="checkbox" id="auto" checked> Auto 60s</label>
  <label class="f">&#8364;/mo
    <input type="number" id="pmin" placeholder="min" min="0">
    &ndash;
    <input type="number" id="pmax" placeholder="max" min="0">
  </label>
  <label class="f">cores &ge; <input type="number" id="cmin" placeholder="any" min="0"></label>
  <label class="f">RAM &ge; <input type="number" id="rmin" placeholder="GB" min="0"></label>
  <label class="f">disk &ge; <input type="number" id="dmin" placeholder="GB" min="0"></label>
  <button id="reviewsel" onclick="reviewSelected()">Review selected</button>
  <button onclick="clearFilters()">Clear</button>
</div>
<table>
<thead>
<tr>
  <th rowspan="2"><input type="checkbox" id="selall"></th>
  <th rowspan="2" data-sort="first_seen" title="Row number; click to sort by newest">#</th>
  <th colspan="10" class="grphead" title="Server resources as advertised">resources</th>
  <th colspan="4" class="grphead grp" title="Compared to your reference host (1.00 = identical)">vs reference</th>
  <th colspan="3" class="grphead grp" title="Pricing">cost</th>
  <th colspan="4" class="grphead grp" title="AI absolute scores 0-100, produced on demand">AI scoring</th>
  <th rowspan="2"></th>
</tr>
<tr>
  <th data-sort="provider" title="Provider / source">provider</th><th data-sort="cpu" title="CPU model">cpu</th>
  <th class="num" data-sort="cores" title="Physical cores">cores</th><th class="num" data-sort="threads" title="Hardware threads">threads</th>
  <th class="num" data-sort="ram_gb" title="Memory in GB">RAM</th><th data-sort="disk_type" title="Storage type (NVMe preferred, SATA lower priority)">disk</th>
  <th class="num" data-sort="usable_disk_gb" title="Usable disk capacity">disk GB</th><th data-sort="bandwidth" title="Network bandwidth">net</th>
  <th data-sort="location" title="Datacenter location">loc</th>
  <th data-sort="zen2" title="AMD Zen2 CPU &mdash; same family as reference">z2</th>
  <th class="num grp" data-sort="vs_cpu" title="CPU performance vs reference = cores &times; per-core factor &divide; reference">CPU</th>
  <th class="num" data-sort="vs_ram" title="Memory vs reference (RAM &divide; reference RAM)">RAM</th>
  <th class="num" data-sort="vs_stor" title="Usable disk vs reference (&divide; reference disk)">DISK</th>
  <th class="num" data-sort="overall" title="Weighted mean of CPU/RAM/DISK vs reference (capacity only)">ALL</th>
  <th class="num grp" data-sort="price_month" title="Monthly price excl. VAT">&#8364;/mo</th>
  <th class="num" data-sort="usable_nodes" title="Usable microVM nodes = floor((RAM &minus; 8) &divide; 2)">nodes</th>
  <th class="num" data-sort="price_per_node" title="Price per usable node (lower is better)">&#8364;/nod</th>
  <th class="num grp" data-sort="ai_score" title="AI absolute score 0-100 for running Firecracker labs">overall</th>
  <th class="num" data-sort="ai_cpu" title="AI absolute score 0-100 for CPU">cpu</th>
  <th class="num" data-sort="ai_ram" title="AI absolute score 0-100 for memory">ram</th>
  <th class="num" data-sort="ai_disk" title="AI absolute score 0-100 for storage">disk</th>
</tr>
</thead>
<tbody id="rows"></tbody>
</table>
<p id="status" class="ref"></p>

<div class="modal" id="modal" onclick="if(event.target===this)closeModal()">
  <div class="modal-box">
    <div class="modal-head"><span id="modal-title">AI review</span><button onclick="closeModal()">&#10005;</button></div>
    <div class="modal-body" id="modal-body"></div>
  </div>
</div>

<script>
let DATA = null;
const SORT = { key: 'price_per_node', dir: 1 };
const SELECTED = new Set();
const HIGHLIGHT = new URLSearchParams(location.search).get('id');

function esc(s){ return (s==null?'':String(s)).replace(/[&<>]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
function num(v,d=2){ return (v==null||v==='')?'-':Number(v).toFixed(d); }
function xr(v){ return (v==null)?'-':'\u00d7'+Number(v).toFixed(2); }
function dgb(v){ return (v==null||v==='')?'-':(v>=1000?(v/1000).toFixed(1)+' TB':v+' GB'); }
function ai(v){ return (v==null)?'':Math.round(v); }
function numOr(id){ const n = parseFloat(document.getElementById(id).value); return Number.isFinite(n) ? n : null; }

async function load(){
  const r = await fetch('api/listings');
  DATA = await r.json();
  document.getElementById('ref').textContent = DATA.reference
    ? `Reference: ${DATA.reference.name} \u2014 ${DATA.reference.cpu}  |  updated ${DATA.updated||'-'}`
    : 'No reference configured';
  render();
}

function passFilters(x, f){
  if (f.z2only && !x.zen2) return false;
  if (f.newonly && !x.is_new) return false;
  if (f.pmin!=null && x.price_month < f.pmin) return false;
  if (f.pmax!=null && x.price_month > f.pmax) return false;
  if (f.cmin!=null && x.cores < f.cmin) return false;
  if (f.rmin!=null && x.ram_gb < f.rmin) return false;
  if (f.dmin!=null && x.usable_disk_gb < f.dmin) return false;
  return true;
}

function cmp(a,b){
  let av=a[SORT.key], bv=b[SORT.key];
  const an=(av==null), bn=(bv==null);
  if (an && bn) return 0;
  if (an) return 1;
  if (bn) return -1;
  if (typeof av==='number' && typeof bv==='number') return (av-bv)*SORT.dir;
  if (typeof av==='boolean' && typeof bv==='boolean') return ((av?1:0)-(bv?1:0))*SORT.dir;
  return String(av).localeCompare(String(bv))*SORT.dir;
}

function makeRow(x, rid, shown){
  const tr = document.createElement('tr');
  tr.className = x.is_reference ? 'reference' : 'cand';
  tr.dataset.id = x.id;
  if (HIGHLIGHT && x.id === HIGHLIGHT) tr.classList.add('hl');
  const z2 = x.zen2 ? '<span class="z2" title="AMD Zen2 CPU (same family as reference)">\u2713</span>' : '';
  const seen = esc(x.first_seen||'');
  const badge = x.is_fresh
    ? '<sup class="fresh" title="just appeared (first seen ' + seen + ')">just in</sup>'
    : (x.is_new ? '<sup class="new" title="first seen ' + seen + '">new</sup>' : '');
  let order = '';
  if (!x.is_reference) {
    order = (x.source === 'hetzner_auction')
      ? `<form class="of" method="post" action="https://robot.hetzner.com/order/marketConfirm" target="_blank" rel="noopener">`+
          `<input type="hidden" name="id" value="${esc(x.raw_id)}">`+
          `<input type="hidden" name="server_id" value="${esc(x.raw_id)}">`+
          `<input type="hidden" name="culture" value="en_GB">`+
          `<input type="hidden" name="ip[1266]" value="1">`+
          `<input type="hidden" name="currency" value="EUR">`+
          `<button type="submit" title="Order this exact server on Hetzner">order&#8599;</button></form>`
      : `<a class="order" href="${esc(x.url)}" target="_blank" rel="noopener" title="Open OVH Eco order page">order&#8599;</a>`;
  }
  const checked = SELECTED.has(x.id) ? ' checked' : '';
  tr.innerHTML =
    `<td><input type="checkbox" class="sel" data-id="${x.id}"${checked}></td>`+
    `<td>${shown}</td>`+
    `<td>${esc(x.provider)}${badge}</td>`+
    `<td>${esc(x.cpu)}</td>`+
    `<td class="num">${x.cores}</td>`+
    `<td class="num">${x.threads}</td>`+
    `<td class="num">${x.ram_gb}</td>`+
    `<td>${esc(x.disk_type)}</td>`+
    `<td class="num">${dgb(x.usable_disk_gb)}</td>`+
    `<td>${esc(x.bandwidth)}</td>`+
    `<td>${esc(x.location)}</td>`+
    `<td>${z2}</td>`+
    `<td class="num grp">${xr(x.vs_cpu)}</td>`+
    `<td class="num">${xr(x.vs_ram)}</td>`+
    `<td class="num">${xr(x.vs_stor)}</td>`+
    `<td class="num">${xr(x.overall)}</td>`+
    `<td class="num grp">${num(x.price_month)}</td>`+
    `<td class="num">${x.usable_nodes??'-'}</td>`+
    `<td class="num">${num(x.price_per_node)}</td>`+
    `<td class="num grp ai">${ai(x.ai_score)}</td>`+
    `<td class="num aicpu">${ai(x.ai_cpu)}</td>`+
    `<td class="num airam">${ai(x.ai_ram)}</td>`+
    `<td class="num aidisk">${ai(x.ai_disk)}</td>`+
    `<td><button onclick="review('${x.id}',this)">${x.ai_score!=null?'View':'Review'}</button> ${order}</td>`;
  if (!x.is_reference) {
    tr.style.cursor = 'pointer';
    tr.title = 'Open details';
    tr.addEventListener('click', e=>{
      if (e.target.closest('button, input, a, form, select')) return;
      location.href = 's/' + x.source + '/' + x.raw_id;
    });
  }
  return tr;
}

function render(){
  if (!DATA) return;
  const f = {
    z2only: document.getElementById('z2only').checked,
    newonly: document.getElementById('newonly').checked,
    pmin: numOr('pmin'), pmax: numOr('pmax'),
    cmin: numOr('cmin'), rmin: numOr('rmin'), dmin: numOr('dmin'),
  };
  const tb = document.getElementById('rows');
  tb.innerHTML = '';
  const refs = DATA.rows.filter(x=>x.is_reference);
  const total = DATA.rows.filter(x=>!x.is_reference).length;
  const cands = DATA.rows.filter(x=>!x.is_reference && passFilters(x, f));
  cands.sort(cmp);
  let rid = 0, shown = 0, nnew = 0;
  refs.forEach(x=> tb.appendChild(makeRow(x, rid++, 'REF')));
  cands.forEach(x=>{
    tb.appendChild(makeRow(x, rid++, String(++shown)));
    if (x.is_new) nnew++;
  });
  updateSortIndicators();
  document.getElementById('status').textContent =
    shown + ' shown' + (shown < total ? ' of ' + total : '') + ', ' + nnew + ' new';
}

function updateSortIndicators(){
  document.querySelectorAll('th[data-sort]').forEach(th=>{
    let mark = th.querySelector('.arrow');
    if (!mark){ mark = document.createElement('span'); mark.className = 'arrow'; th.appendChild(mark); }
    mark.textContent = (th.dataset.sort === SORT.key) ? (SORT.dir > 0 ? '\u25B2' : '\u25BC') : '';
  });
}

function sortBy(key){
  if (SORT.key === key) SORT.dir *= -1; else { SORT.key = key; SORT.dir = 1; }
  render();
}

function clearFilters(){
  ['pmin','pmax','cmin','rmin','dmin'].forEach(id=>document.getElementById(id).value='');
  document.getElementById('z2only').checked = false;
  document.getElementById('newonly').checked = false;
  render();
}

async function reviewOne(id){
  const r = await fetch('api/review', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id})});
  const j = await r.json();
  if (!j.error) {
    const x = DATA && DATA.rows.find(r=>r.id===id);
    if (x) { x.ai_score=j.score; x.ai_cpu=j.cpu; x.ai_ram=j.ram; x.ai_disk=j.disk; x.ai_reason=j.reason; }
    const tr = document.querySelector(`tr[data-id="${CSS.escape(id)}"]`);
    if (tr) {
      tr.querySelector('.ai').textContent = (j.score!=null?Math.round(j.score):'');
      if (j.cpu!=null) tr.querySelector('.aicpu').textContent = Math.round(j.cpu);
      if (j.ram!=null) tr.querySelector('.airam').textContent = Math.round(j.ram);
      if (j.disk!=null) tr.querySelector('.aidisk').textContent = Math.round(j.disk);
    }
  }
  return j;
}

function showReviewModal(x){
  const sc = (x.ai_score!=null?Math.round(x.ai_score):'?');
  const sub = [['CPU',x.ai_cpu],['RAM',x.ai_ram],['DISK',x.ai_disk]]
    .filter(p=>p[1]!=null).map(p=>`${p[0]} <b>${Math.round(p[1])}</b>`).join('  ');
  openModal('AI review', '<div class="score">'+sc+'/100 overall</div>'+
    (sub?'<div class="sub">'+sub+'</div>':'')+esc(x.ai_reason||''));
}

async function review(id, btn){
  const existing = DATA && DATA.rows.find(r=>r.id===id);
  if (existing && existing.ai_score != null){ showReviewModal(existing); return; }
  btn.disabled = true; btn.textContent='\u2026';
  openModal('AI review', '<i>reviewing\u2026</i>');
  let j;
  try { j = await reviewOne(id); } catch(e){ j = {error:String(e)}; }
  if (j.error) {
    openModal('AI review', '<span style="color:#e0a458">error: '+esc(j.error)+'</span>');
  } else {
    showReviewModal(DATA.rows.find(r=>r.id===id) || {});
    btn.textContent = 'View';
  }
  btn.disabled = false;
}

async function reviewSelected(){
  const ids = [...document.querySelectorAll('.sel:checked')].map(c=>c.dataset.id);
  if (!ids.length) return;
  const btn = document.getElementById('reviewsel');
  btn.disabled = true;
  let done = 0, fail = 0;
  for (const id of ids){
    btn.textContent = `Reviewing ${done+fail+1}/${ids.length}\u2026`;
    try { const j = await reviewOne(id); if (j.error) fail++; else done++; }
    catch(e){ fail++; }
  }
  btn.textContent = 'Review selected';
  btn.disabled = false;
  render();
  document.getElementById('status').textContent =
    `AI scored ${done} server(s)` + (fail?`, ${fail} failed`:'');
}

function openModal(title, html){
  document.getElementById('modal-title').textContent = title;
  document.getElementById('modal-body').innerHTML = html;
  document.getElementById('modal').classList.add('open');
}
function closeModal(){ document.getElementById('modal').classList.remove('open'); }

document.getElementById('z2only').addEventListener('change', render);
document.getElementById('newonly').addEventListener('change', render);
['pmin','pmax','cmin','rmin','dmin'].forEach(id=>document.getElementById(id).addEventListener('input', render));
document.getElementById('selall').addEventListener('change', e=>{
  document.querySelectorAll('.sel').forEach(c=>{
    c.checked = e.target.checked;
    if (c.checked) SELECTED.add(c.dataset.id); else SELECTED.delete(c.dataset.id);
  });
});
document.getElementById('rows').addEventListener('change', e=>{
  if (e.target.classList.contains('sel')){
    if (e.target.checked) SELECTED.add(e.target.dataset.id); else SELECTED.delete(e.target.dataset.id);
  }
});
document.querySelector('thead').addEventListener('click', e=>{
  const th = e.target.closest('th[data-sort]');
  if (th) sortBy(th.dataset.sort);
});
document.addEventListener('keydown', e=>{ if(e.key==='Escape') closeModal(); });
setInterval(()=>{ if (document.getElementById('auto').checked) load(); }, 60000);
load();
</script>
</body>
</html>"""


_DETAIL_STYLE = """
  :root { color-scheme: dark; }
  body { font: 14px/1.5 system-ui, sans-serif; background:#0f1115; color:#e6e6e6; margin:0; padding:18px 20px; max-width:720px; }
  a { color:#7fb3ff; }
  h1 { font-size:18px; margin:0 0 2px; }
  .sub { color:#8b93a1; margin:0 0 16px; font-size:12px; }
  dl { display:grid; grid-template-columns:max-content 1fr; gap:6px 18px; margin:0 0 16px; }
  dt { color:#8b93a1; }
  dd { margin:0; }
  .zen { color:#7CFC9A; font-weight:700; }
  .badge { display:inline-block; padding:1px 6px; border-radius:4px; background:#173a24; color:#4ea36f; font-size:11px; margin-left:6px; vertical-align:middle; }
  .ai { background:#161922; border:1px solid #2b2f38; border-radius:8px; padding:12px 14px; margin:0 0 16px; white-space:pre-wrap; line-height:1.5; }
  .ai .score { font-size:20px; font-weight:800; color:#c9a0ff; }
  .ai .sub2 { color:#8b93a1; margin:2px 0 8px; }
  .ai .sub2 b { color:#c9a0ff; }
  .btn { display:inline-block; background:#2a2f3a; color:#e6e6e6; border:1px solid #3a4150; border-radius:6px; padding:8px 14px; text-decoration:none; cursor:pointer; font:inherit; }
  .btn:hover { background:#333a47; }
  .of { display:inline; margin:0; }
  .ref { color:#9ad; font-size:12px; margin:0 0 16px; }
"""


def _esc(s):
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _order_html(l):
    if getattr(l, "is_reference", False):
        return ""
    if l.source == "hetzner_auction":
        rid = _esc(l.id)
        return (
            '<form class="of" method="post" '
            'action="https://robot.hetzner.com/order/marketConfirm" '
            'target="_blank" rel="noopener">'
            f'<input type="hidden" name="id" value="{rid}">'
            f'<input type="hidden" name="server_id" value="{rid}">'
            '<input type="hidden" name="culture" value="en_GB">'
            '<input type="hidden" name="ip[1266]" value="1">'
            '<input type="hidden" name="currency" value="EUR">'
            '<button type="submit" class="btn">Order on Hetzner &#8599;</button>'
            '</form>'
        )
    return (f'<a class="btn" href="{_esc(l.url)}" target="_blank" '
            'rel="noopener">Open OVH Eco &#8599;</a>')


def server_page(cfg, l):
    ai = (app_state.STATE.get("ai") or {}).get(f"{l.source}:{l.id}") or {}

    def item(k, v):
        return f"<dt>{k}</dt><dd>{v}</dd>"

    zen = ' <span class="zen">\u2713 Zen2</span>' if l.zen2 else ""
    badge = (' <span class="badge">new</span>'
             if getattr(l, "is_new", False) else "")
    items = [item("model", _esc(l.cpu_name) + zen + badge)]
    items.append(item("cores", f"{l.cores} cores / {l.threads} threads"))
    items.append(item("RAM", f"{l.ram_gb} GB" + (" ECC" if l.ecc else "")))
    disk = f"{l.usable_disk_gb} GB {_esc((l.disk_type or '').upper())}"
    if l.disks:
        disk += f" ({_esc(', '.join(l.disks))})"
    items.append(item("disk", disk))
    if l.location:
        items.append(item("location", _esc(l.location)))
    if l.bandwidth:
        items.append(item("network", _esc(l.bandwidth)))
    cost = f"\u20ac{l.price_month:.2f}/mo"
    if l.setup_fee:
        cost += f" + \u20ac{l.setup_fee:g} setup"
    items.append(item("cost", cost))
    if getattr(l, "usable_nodes", None) is not None:
        items.append(item("nodes", str(l.usable_nodes)))
    if getattr(l, "price_per_node", None) is not None:
        items.append(item("\u20ac / node", f"{l.price_per_node:.2f}"))
    vs = [f"{lbl} \u00d7{getattr(l, attr):.2f}"
          for lbl, attr in (("CPU", "vs_cpu"), ("RAM", "vs_ram"),
                            ("DISK", "vs_stor"), ("ALL", "overall"))
          if getattr(l, attr, None) is not None]
    if vs:
        items.append(item("vs ref", _esc(" \u00b7 ".join(vs))))

    ai_html = ""
    if ai.get("score") is not None:
        sub = "  ".join(f"{k} <b>{round(ai[v])}</b>"
                        for k, v in (("CPU", "cpu"), ("RAM", "ram"), ("DISK", "disk"))
                        if ai.get(v) is not None)
        ai_html = (
            '<div class="ai"><div class="score">'
            f'{round(ai["score"])}/100</div>'
            + (f'<div class="sub2">{sub}</div>' if sub else "")
            + _esc(ai.get("reason", "")) + "</div>"
        )

    ref = app_state.STATE.get("primary")
    ref_html = ""
    if ref:
        ref_html = (f'<p class="ref">Reference: {_esc(ref.get("name", "ref"))} '
                    f'\u2014 {_esc(ref.get("cpu", "?"))} '
                    f'(1.00\u00d7 = identical)</p>')

    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{_esc(l.provider)} {_esc(l.id)} \u2014 Firecracker host</title>"
        f"<style>{_DETAIL_STYLE}</style></head><body>"
        f"<h1>{_esc(l.provider)} \u2014 {_esc(l.cpu_name)}</h1>"
        f"<p class=\"sub\">{_esc(l.source)}:{_esc(l.id)}"
        + (f" \u00b7 {_esc(l.location)}" if l.location else "") + "</p>"
        + ref_html
        + f"<dl>{''.join(items)}</dl>"
        + ai_html
        + _order_html(l)
        + "<p style=\"margin-top:18px\"><a href=\"/\">\u2190 all servers</a></p>"
        "</body></html>"
    )


def _ai_path(cfg):
    return cfg.get("ui", {}).get("ai_file")


def _load_ai(path):
    if path and os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    return {}


def _save_ai(path, data):
    if not path:
        return
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj), "application/json")

    def _serve_server(self, path):
        parts = path.strip("/").split("/")
        if len(parts) != 3:
            self._send(404, "not found", "text/plain")
            return
        _, source, sid = parts
        rows = app_state.STATE.get("rows", [])
        listing = next((l for l in rows
                        if l.source == source and str(l.id) == sid), None)
        if listing is None:
            self._send(404, "not found", "text/plain")
            return
        cfg = app_state.STATE.get("cfg") or {}
        self._send(200, server_page(cfg, listing), "text/html; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif path.startswith("/s/"):
            self._serve_server(path)
        elif path == "/api/listings":
            ai = app_state.STATE.get("ai", {})
            rows = app_state.STATE.get("rows", [])
            self._json({
                "updated": app_state.STATE.get("updated"),
                "reference": app_state.STATE.get("primary"),
                "rows": [row_to_dict(l, ai.get(f"{l.source}:{l.id}")) for l in rows],
            })
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/api/review":
            self._send(404, "not found", "text/plain")
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            rid = str(body["id"])
            rows = app_state.STATE.get("rows", [])
            listing = next(l for l in rows if f"{l.source}:{l.id}" == rid)
        except (KeyError, ValueError, TypeError, StopIteration):
            self._json({"error": "unknown server id"}, 400)
            return
        cfg = app_state.STATE.get("cfg") or {}
        result = llm.review_one(listing, cfg)
        if "error" not in result:
            app_state.STATE.setdefault("ai", {})[rid] = result
            try:
                _save_ai(_ai_path(cfg), app_state.STATE["ai"])
            except OSError as exc:
                print(f"[ui] could not write AI scores ({exc})", flush=True)
        self._json(result)


def start(cfg):
    ui = cfg.get("ui", {})
    if not ui.get("enabled"):
        return None
    app_state.STATE["ai"] = _load_ai(_ai_path(cfg))
    host = ui.get("host", "0.0.0.0")
    port = int(ui.get("port", 8080))
    try:
        httpd = ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        print(f"[ui] cannot bind {host}:{port} ({exc}); UI disabled", flush=True)
        return None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
