'use strict';
const $ = id => document.getElementById(id);
const el = (name, cls, text) => {
  const node = document.createElement(name);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
};
const show = (id, text) => { $(id).textContent = text ?? '—'; };
const select = $('run-select'), days = $('day-select'), eventsNode = $('events');
const follow = $('follow'), search = $('search'), inspect = $('inspect');
const srcName = {runner:'水商执行器', bridge:'原版桥接', mcp:'MCP 只读规划'};
const label = {verified:'已核实', warning:'待复核', unverified:'未见成功后态', pending:'未见后态', info:'参考记录'};
const timeFormat = new Intl.DateTimeFormat('zh-CN', {hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
const fullTime = new Intl.DateTimeFormat('zh-CN', {month:'short',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
const when = (s, dt = timeFormat) => s ? dt.format(new Date(s)) : '—';
const effects = new Set(['action','receipt','effect']);
const minVersion = new Map();
let run = '', model = null, mode = 'key', focused = null, detailVersion = 0, generation = 0;
let catalogETag = null, catalogAt = 0;

async function api(path, etag = null) {
  const req = await fetch(path, {cache:'no-store', headers:etag ? {'If-None-Match':etag} : {}});
  if (req.status === 304) return null;
  if (!req.ok) throw new Error(String(req.status));
  return {value:await req.json(), etag:req.headers.get('ETag')};
}
function setConnection(text, ok) {
  const e = $('connection');
  e.classList.toggle('error', !ok);
  e.replaceChildren(el('i'), document.createTextNode(text));
}
function fillCatalog(data) {
  const items = [el('option', '', data.length ? '请选择运行记录' : '暂无运行记录')];
  items[0].value = '';
  items[0].disabled = data.length > 0;
  for (const r of data) {
    const entry = el('option', '', r.kind === 'water' ? `槽 ${r.slot ?? '?'} · ${r.name}` : `MCP 只读规划 · ${when(r.time, fullTime)}`);
    entry.value = r.id;
    items.push(entry);
  }
  select.replaceChildren(...items);
  if (!data.some(r => r.id === run)) setRun(data[0]?.id ?? '');
  select.value = run;
}
function setRun(id) {
  if (run === id) return;
  run = id;
  generation++;
  model = null;
  focused = null;
  follow.checked = true;
  days.value = '';
  search.value = '';
  minVersion.delete(id);
  render();
}
function currentEvents() {
  const q = search.value.toLowerCase().trim();
  if (!model) return [];
  return model.events.filter(e => {
    const reason = e.outcome || e.status;
    const warns = ['warning','unverified'].includes(reason);
    if (days.value && String(e.day ?? '') !== days.value) return false;
    if (mode === 'key' && ((e.kind === 'observation' && e.name !== 'water-morning-inventory') || (effects.has(e.kind) && !warns))) return false;
    if (mode === 'action' && !effects.has(e.kind)) return false;
    if (mode === 'warn' && !warns) return false;
    const text = [e.title,e.detail,e.name,e.source,srcName[e.source],e.request_id,e.decision_id,e.customer_id,e.customer_name].join(' ').toLowerCase();
    return !q || text.includes(q);
  }).reverse();
}
function syncDates() {
  const old = days.value;
  const values = [...new Set((model?.events ?? []).map(e => e.day).filter(Boolean))].sort((a,b) => a-b);
  if (Array.from(days.options).slice(1).map(o => o.value).join(',') === values.join(',')) return;
  days.replaceChildren(el('option','','全部日期'), ...values.map(d => {
    const o = el('option','',`第 ${d} 天`); o.value = d; return o;
  }));
  days.options[0].value = '';
  days.value = values.some(d => String(d) === old) ? old : '';
}
function render() {
  const s = model?.stats;
  const r = model?.run;
  show('run-label', r ? (r.kind === 'water' ? `槽位 ${r.slot ?? '?'} · ${r.name}` : `MCP 只读规划 · ${when(r.time, fullTime)}`) : '等待审计记录');
  show('run-status', s ? ({review:'待复核',verified:'验收已结束',open:'观察记录 · 未见完成标记'})[s.status] : '—');
  $('run-status').className = 'run-status ' + (s?.status === 'verified' ? 'verified' : s?.status === 'review' ? 'warning' : '');
  show('update', s?.last_at ? `最近事件 ${when(s.last_at, fullTime)}` : '—');
  show('stat-day', s?.day);
  show('stat-cash', s?.cash);
  show('stat-sales', r?.kind === 'water' ? s.sales : null);
  show('stat-cleanups', r?.kind === 'water' ? s.cleanups : null);
  syncDates();
  renderList();
}
function getFocus() {return model?.events.find(e => e.id === focused);}
function renderList() {
  const top = eventsNode.scrollTop;
  const list = currentEvents();
  show('list-count', model ? `${list.length} / ${model.events.length} 条 · 新到旧` : '—');
  if (follow.checked && list[0] && list[0].id !== focused) choose(list[0].id, false);
  if (!follow.checked && focused && !getFocus()) choose(null, false);
  if (!list.length) {
    eventsNode.replaceChildren(el('p','empty',model ? '没有符合当前筛选的事件。' : '没有可显示的记录。'));
  } else {
    const fragment = document.createDocumentFragment();
    for (const e of list) {
      const row = el('button', 'event');
      row.type = 'button';
      row.dataset.id = e.id;
      row.setAttribute('aria-current', String(e.id === focused));
      const detail = el('span');
      detail.append(el('span','event-title',e.title), el('span','event-detail',e.detail));
      const t = el('span','event-time',when(e.at));
      t.append(el('small','',e.day ? `第 ${e.day} 天` : (srcName[e.source] ?? '审计')));
      row.append(el('span',`dot ${e.outcome || e.status}`), detail, t);
      fragment.append(row);
    }
    eventsNode.replaceChildren(fragment);
  }
  eventsNode.scrollTop = follow.checked && focused === list[0]?.id ? 0 : top;
  const e = getFocus();
  if (e) {
    // Do not rebuild an open inspector on each poll. Update only changing states.
    for (const pill of inspect.querySelectorAll('[data-outcome]')) updateBadge(pill,e);
    const related = inspect.querySelector('.related');
    if (related) updateRelated(related,e);
  } else if (!model || !list.length) {
    inspect.replaceChildren(el('p','empty','选择一条事件查看证据。'));
  }
}
function updateRelated(box,e) {
  const related = model?.events.filter(other => other.id !== e.id && ((e.request_id && e.day === other.day && e.request_id === other.request_id && effects.has(e.kind) && effects.has(other.kind)) ||
    (e.decision_id && e.decision_id === other.decision_id))) ?? [];
  const signature = related.map(r => r.id).join(',');
  if (box.dataset.signature === signature) return;
  box.dataset.signature = signature;
  box.replaceChildren();
  if (!related.length) return;
  box.append(el('h4','','同一请求 / 决策'));
  for (const r of related) {
    const b = el('button','',`${when(r.at)} · ${r.title}`); b.type = 'button';
    b.addEventListener('click',() => choose(r.id)); box.append(b);
  }
}
function updateBadge(badge,e) {
  const result = e.outcome || e.status;
  badge.className = `pill ${result}`;
  badge.textContent = e.outcome === 'verified' && e.kind !== 'effect' ? '同一请求 · 已核实后态' : (label[result] ?? '参考记录');
}
function field(d, key, value) {
  if (value !== null && value !== undefined && value !== '') d.append(el('dt','',key),el('dd','',value));
}
function disclosures(title, child) {
  const section = el('details');
  section.append(el('summary', '', title), child);
  return section;
}
function safeURL(raw) {
  try { const u = new URL(raw); return ['https:', 'http:'].includes(u.protocol) ? u.href : null; }
  catch {return null;}
}
function renderInspector(e, data = null, err = null) {
  if (!e) {
    inspect.replaceChildren(el('p','empty','选择一条事件查看证据。'));
    return;
  }
  const f = document.createDocumentFragment();
  const badge = el('span'); badge.dataset.outcome = 'true'; updateBadge(badge,e);
  f.append(badge,el('span','pill',srcName[e.source]),el('h3','',e.title),el('p','',e.detail));
  const facts = el('dl','facts');
  field(facts,'记录时间',when(e.at,fullTime)); field(facts,'游戏日',e.day); field(facts,'事件名',e.name);
  field(facts,'请求 ID',e.request_id); field(facts,'决策 ID',e.decision_id); field(facts,'证据文件',e.evidence);
  if (data && e.name === 'mcp-plan') {
    field(facts,'现场现金',data.cash); field(facts,'SQLite 状态',data.knowledge_status);
    field(facts,'建议采用',data.suggestions?.join(' · ')); field(facts,'引用规则',data.reference_cards?.join(' · '));
    field(facts,'现场一致性',data.consistency);
  }
  f.append(facts);
  if (data?.sources?.length && e.name === 'mcp-plan') {
    f.append(el('h4','','Wiki 证据'));
    for (const row of data.sources) {
      const article = el('div');
      article.append(el('p','source-excerpt', (row.excerpt || '') + (row.excerpt_truncated ? '…' : '')),
        el('span','source-id',row.id));
      const href = safeURL(row.source);
      if (href) {const a = el('a','','查看来源页面');a.href=href;a.target='_blank';a.rel='noreferrer noopener';article.append(a);}
      f.append(disclosures(`${row.card_id} · ${row.title ?? row.id} · ${row.line_start}–${row.line_end} 行`,article));
    }
  }
  if (e.request_id || e.decision_id) {
    const related = el('div','related');
    f.append(related);
    updateRelated(related,e);
  }
  if (data) f.append(disclosures('原始 JSON',el('pre','',JSON.stringify(data,null,2))));
  else f.append(el('p','empty',err ?? '正在读取原始证据…'));
  inspect.replaceChildren(f);
}
async function choose(id, manual = true) {
  if (manual) follow.checked = false;
  focused = id;
  const version = ++detailVersion;
  const e = getFocus();
  for (const row of eventsNode.querySelectorAll('.event')) row.setAttribute('aria-current',String(row.dataset.id === id));
  renderInspector(e);
  if (!e) return;
  try {
    const detail = await api(`/api/event?run=${run}&id=${e.id}`);
    if (version === detailVersion && getFocus()?.id === id) {
      renderInspector(getFocus(),detail.value.data);
    }
  } catch {
    if (version === detailVersion && getFocus()?.id === id) renderInspector(getFocus(),null,'原始证据暂时不可读；不会尝试重发动作。');
  }
}
async function refresh() {
  if (performance.now() - catalogAt > 3500 || !run) {
    const d = await api('/api/runs',catalogETag);
    if (d) {catalogETag=d.etag; fillCatalog(d.value.runs);}
    catalogAt = performance.now();
  }
  const selected = run, g = generation;
  if (!selected) return;
  const t = await api(`/api/timeline?run=${selected}`,minVersion.get(selected));
  if (t && g === generation) {
    minVersion.set(selected,t.etag);
    model=t.value;
    render();
  }
}
let busy = false;
async function tick() {
  if (busy) return;
  busy=true;
  try {await refresh();setConnection('观察已连接',true);}
  catch {setConnection('连接中断，正在重试',false);catalogAt=0;}
  finally {busy=false;}
}
select.addEventListener('change', () => {setRun(select.value);tick();});
for (const button of document.querySelectorAll('[data-mode]')) {
  button.addEventListener('click',() => {
    mode=button.dataset.mode;
    for (const b of document.querySelectorAll('[data-mode]')) b.setAttribute('aria-pressed',String(b===button));
    renderList();
  });
}
follow.addEventListener('change',renderList);
days.addEventListener('change',renderList);
search.addEventListener('input',renderList);
eventsNode.addEventListener('click', e => {const row=e.target.closest('.event');if(row) choose(row.dataset.id);});
tick();
setInterval(tick,1200);
