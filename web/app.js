/* JobFinder 前端（无框架、无外部依赖）。所有抓取来的文字都经过 esc() 转义。 */
'use strict';
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const safeUrl = (u) => (/^https?:\/\//i.test(u || '') ? u : '#');
const fmtDate = (ts) => (ts ? new Date(ts * 1000).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
const term = (t) => String(t || '').replace(/^CS:/, '').replace(/\*$/, '…');
const fmtDay = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString('zh-CN') : '');

async function api(path, opts = {}) {
  const o = { ...opts, headers: { ...(opts.headers || {}) } };
  if (o.body !== undefined && typeof o.body !== 'string') {
    o.body = JSON.stringify(o.body);
    o.headers['Content-Type'] = 'application/json';
  }
  if ((o.method || 'GET') !== 'GET') o.headers['X-PF'] = '1';
  const r = await fetch(path, o);
  if (!r.ok) {
    let msg = 'HTTP ' + r.status;
    try { const j = await r.json(); msg = j.detail || msg; } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  return r.json();
}
const post = (p, b) => api(p, { method: 'POST', body: b || {} });
const del = (p) => api(p, { method: 'DELETE' });

let toastTimer;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('on'), 2600);
}
async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; } catch (e) { toast('出错了：' + e.message); return null; }
}

const L = {
  rel: { core: '核心', related: '相关', edge: '边缘', excluded: '已排除' },
  pos: { postdoc: '博后', researcher: '研究员', unknown: '未知类型', phd: '博士生', faculty: '教职', staff: '工程/行政' },
  status: { new: '未处理', interested: '感兴趣', applying: '准备申请', applied: '已申请', interview: '面试中', offer: '拿到 offer', rejected: '未通过', ignored: '不考虑' },
  region: { europe: '欧洲', north_america: '北美', oceania: '大洋洲', asia: '亚洲', middle_east: '中东', unknown: '未知' },
  tier: { qs50: 'QS前50', qs100: 'QS 51-100', qs200: 'QS 101-200', discipline: '学科强校', institute: '研究所', other: 'QS200外', unknown: '未匹配' },
  purpose: { work_serp: '其他工作搜索', serp: '搜索结果', listing: '列表页', detail: '岗位页', rss: 'RSS', watch_serp: '关注检查', pi_home: '找主页', pi_page: '主页', lab_page: '课题组页', probe: '测试', api: '接口' },
  state: { pending: '排队', running: '进行中', waiting_user: '等你验证', done: '完成', failed: '失败', skipped: '跳过', cancelled: '取消' },
  role: { pi: 'PI', co_pi: '合作 PI', contact: '科研联系人', mentioned: '文中提及', hr: 'HR' },
  camp: { work: '其他工作', full: '全量采集', boards: '招聘网站', linkedin: '领英', institutions: '院校官网扫描', ats: '招聘系统扫描', watchlist: '关注 PI 检查', search: '自定义搜索', refresh: '刷新岗位' },
};

function daysHtml(d, kind) {
  if (d === null || d === undefined) return kind === 'rolling' ? '<span class="days">招满为止</span>' : '<span class="days muted">未注明</span>';
  if (d < 0) return `<span class="days gone">已截止</span>`;
  return `<span class="days ${d <= 14 ? 'soon' : ''}">${d} 天</span>`;
}
function gauge(score, rel) {
  const s = Math.max(0, Math.min(100, Number(score) || 0));
  return `<div class="gauge ${esc(rel)}" title="推荐分 ${s}"><div class="staff"><div class="water" style="height:${s}%"></div></div><div class="val">${Math.round(s)}</div></div>`;
}

// ================================================================ 全局状态与轮询
const S = { ov: null, page: '', param: '', jf: null, jobs: [], jobsTotal: 0, jobsPage: 1, sel: null, piSel: null, pis: [], cfg: null, timers: [] };

function loadFilters() {
  const def = { q: '', relevance: ['core', 'related', 'edge'], ptypes: ['postdoc', 'researcher', 'unknown'], regions: [], tiers: [],
    status: '', starred: false, has_pi: false, show_expired: false, days: 0, sort: 'score' };
  try { return { ...def, ...(JSON.parse(localStorage.getItem('pf_jf') || '{}')) }; } catch (e) { return def; }
}
function saveFilters() { try { localStorage.setItem('pf_jf', JSON.stringify(S.jf)); } catch (e) { /* ignore */ } }

async function poll() {
  try {
    S.ov = await api('/api/overview');
    paintChrome();
    if (S.page === 'overview') paintOverview();
  } catch (e) {
    $('#connText').textContent = '本机服务未响应';
    $('.led').className = 'led';
  }
}

function paintChrome() {
  const ov = S.ov;
  const b = ov.bridge;
  const led = $('.led');
  led.className = 'led ' + (b.alerts.length ? 'wait' : b.connected ? 'ok' : '');
  $('#connText').textContent = b.connected ? (b.paused ? 'Chrome 已连接（已暂停）' : 'Chrome 已连接') : 'Chrome 扩展未连接';
  const p = b.by_state.pending || 0, r = (b.by_state.running || 0) + (b.by_state.waiting_user || 0);
  $('#queueText').textContent = p || r ? `队列：${r} 进行中，${p} 排队` : '队列空闲';
  const pip = $('#watchPip');
  pip.hidden = !ov.watch_unseen;
  pip.textContent = ov.watch_unseen;
  // 验证码提醒
  const box = $('#alerts');
  box.innerHTML = b.alerts.map((a) => `
    <div class="alert urgent" role="alert">
      <div class="grow"><b>${a.kind === 'login' ? '需要登录' : '需要人机验证'}：</b>${esc(a.detail || '')}，请到 Chrome 的“工作窗口”里完成，完成后会自动继续。
        <div class="url">${esc(a.url)}</div></div>
      <button class="btn" data-skip="${a.task_id}">跳过这一页</button>
    </div>`).join('');
  $$('[data-skip]', box).forEach((bt) => bt.onclick = () => act(() => post(`/api/tasks/${bt.dataset.skip}/skip`), '已跳过'));
}

// ================================================================ 路由
function route() {
  const h = location.hash.replace(/^#\/?/, '') || 'overview';
  const [page, param] = h.split('/');
  if (['work','jobs','overview','pis','watch','sources'].includes(page)) {
    const mode=page==='work'?'other':'postdoc';
    if (mode!==finder.mode) {
      finder.mode=mode;
      act(()=>post('/api/mode/'+mode));
    }
  }
  paintMode(page);
  // 同一页面内切换详情：只刷新右侧，不重绘列表（保留滚动位置）
  if (page === S.page && param && page === 'jobs' && $('#jsplit')) { S.param = param; openJob(+param); return; }
  if (page === S.page && param && page === 'pis' && $('#psplit')) { S.param = param; openPi(+param); return; }
  S.timers.forEach(clearInterval);
  S.timers = [];
  S.page = page;
  S.param = param || '';
  $$('.rail a').forEach((a) => a.classList.toggle('on', a.dataset.page === page));
  const v = $('#view');
  ({ work: viewWork, hub: viewHub, overview: viewOverview, jobs: viewJobs, pis: viewPis, watch: viewWatch, sources: viewSources, tasks: viewTasks, settings: viewSettings }[page] || viewOverview)(v);
}
window.addEventListener('hashchange', route);

// ================================================================ 总览
function viewOverview(v) {
  v.innerHTML = `<div class="page-head"><div><h1>总览</h1><p>岗位从招聘网站、领英、院校官网和你关注的 PI 汇集到这里；需要浏览器的页面交给你的 Chrome 打开。</p></div></div><div id="ov"></div>`;
  if (S.ov) paintOverview(); else poll();
}

function hydrograph(flow) {
  const W = 640, H = 150, P = 6;
  const vals = flow.map((f) => f.relevant);
  const alls = flow.map((f) => f.all);
  const max = Math.max(4, ...alls);
  const x = (i) => P + (i * (W - 2 * P)) / (flow.length - 1);
  const y = (v) => H - 18 - (v / max) * (H - 34);
  const line = (arr) => arr.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
  const area = (arr) => `${line(arr)} L${x(arr.length - 1)},${H - 18} L${x(0)},${H - 18} Z`;
  const ticks = [0, 7, 14, 20].map((i) => `<text x="${x(i)}" y="${H - 3}" font-size="11" fill="#7b8885" text-anchor="${i === 0 ? 'start' : i === 20 ? 'end' : 'middle'}">${flow[i].date.slice(5)}</text>`).join('');
  const grid = [0.5, 1].map((f) => `<line x1="${P}" x2="${W - P}" y1="${y(max * f)}" y2="${y(max * f)}" stroke="#e4eae6"/><text x="${W - P}" y="${y(max * f) - 3}" font-size="10" fill="#9aa5a1" text-anchor="end">${Math.round(max * f)}</text>`).join('');
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="近 21 天新增岗位">
    ${grid}
    <path d="${area(alls)}" fill="#e3ebe7"/>
    <path d="${area(vals)}" fill="#cfe7ea"/>
    <path d="${line(vals)}" fill="none" stroke="#1d4e89" stroke-width="2" vector-effect="non-scaling-stroke"/>
    <line x1="${P}" x2="${W - P}" y1="${H - 18}" y2="${H - 18}" stroke="#b9c6c1"/>
    ${ticks}</svg>`;
}

function paintOverview() {
  const el = $('#ov');
  if (!el || !S.ov) return;
  const ov = S.ov, b = ov.bridge;
  const rel = ov.jobs_by_relevance || {};
  const week = ov.flow.slice(-7).reduce((s, f) => s + f.relevant, 0);
  const setup = !b.connected ? `
    <div class="panel pad setup" style="margin-bottom:18px">
      <h2>${ov.ever_connected ? 'Chrome 扩展当前没有连接' : '第一次使用：把扩展装进你的 Chrome'}</h2>
      ${ov.ever_connected ? '<p class="muted">打开 Chrome 即可自动重连。招聘网站中能直连的部分照常运行；领英、谷歌搜索、带验证的网站会排队等待。</p>' : `
      <ol>
        <li>在 Chrome 地址栏打开 <code>chrome://extensions</code>，打开右上角“开发者模式”。</li>
        <li>点“加载已解压的扩展程序”，选择软件目录里的 <code>chrome_extension</code> 文件夹。</li>
        <li>扩展会自动连接本机服务。之后 Chrome 会多出一个“工作窗口”专门打开招聘页；遇到验证码时窗口会弹到前台，你完成验证后自动继续。</li>
        <li>建议先在这个 Chrome 里登录领英；谷歌被要求验证时手动通过一次即可。</li>
      </ol>`}
    </div>` : '';
  el.innerHTML = `${setup}
  <div class="ov-top">
    <div class="panel hydro">
      <div class="hydro-head"><span class="big">${week}</span><span>近 7 天新增的核心/相关博后岗位<br><span class="muted small">深蓝为相关岗位，浅色为全部新增；横轴为最近 21 天</span></span></div>
      ${hydrograph(ov.flow)}
      <div class="stats">
        <div><b>${rel.core || 0}</b><span>核心岗位</span></div>
        <div><b>${rel.related || 0}</b><span>相关岗位</span></div>
        <div><b>${ov.pis_enriched}/${ov.pis_total}</b><span>已画像 PI</span></div>
        <div><b>${ov.upcoming.length}</b><span>21 天内截止</span></div>
      </div>
    </div>
    <div class="panel runbox">
      <h3>开始采集</h3>
      <button class="btn primary" data-run="full"><span>全量采集</span><small>以下全部</small></button>
      <button class="btn" data-run="boards"><span>招聘网站</span><small>Nature、AGU、EGU、jobs.ac.uk 等</small></button>
      <button class="btn" data-run="linkedin"><span>领英</span><small>用你的登录态</small></button>
      <button class="btn" data-run="institutions"><span>院校官网扫描</span><small>QS 前 200 + 研究所，轮转</small></button>
      <button class="btn" data-run="ats"><span>招聘系统扫描</span><small>Interfolio、Varbi、Workday…</small></button>
      <button class="btn" data-run="watchlist"><span>检查关注的 PI</span><small>${ov.watch_unseen ? ov.watch_unseen + ' 条新线索' : '有无新招聘'}</small></button>
      <div class="btn-row" style="margin-top:4px">
        <input type="search" id="customQ" placeholder="自定义搜索，如 permafrost postdoc Norway" style="flex:1">
        <button class="btn" id="customGo">搜索</button>
      </div>
      <p class="muted small" style="margin:2px 0 0">定时：${ov.schedule.enabled ? '每天 ' + esc(ov.schedule.time) : '未开启'}${ov.schedule.last ? '，上次 ' + esc(ov.schedule.last) : ''}</p>
    </div>
  </div>
  <div class="ov-grid">
    <div class="panel pad"><h3>推荐岗位</h3><div class="list-rows">${ov.top.map((j) => `
      <div><span class="num rel ${esc(j.relevance)}">${Math.round(j.score)}</span><a class="t" href="#/jobs/${j.id}">${esc(j.title)}</a><span class="muted small">${esc((j.org_name || '').slice(0, 26))}</span></div>`).join('') || '<div class="muted">还没有岗位，点右上方“开始采集”。</div>'}</div></div>
    <div class="panel pad"><h3>即将截止</h3><div class="list-rows">${ov.upcoming.map((j) => {
      const d = Math.round((new Date(j.deadline) - new Date(new Date().toDateString())) / 864e5);
      return `<div>${daysHtml(d)}<a class="t" href="#/jobs/${j.id}">${esc(j.title)}</a></div>`;
    }).join('') || '<div class="muted">21 天内没有截止的相关岗位。</div>'}</div></div>
    <div class="panel pad"><h3>采集计划</h3>${ov.campaigns.map((c) => {
      const tot = c.left + c.done;
      const pct = tot ? Math.round((c.done / tot) * 100) : 100;
      return `<div class="camp"><div class="btn-row" style="justify-content:space-between"><span>${esc(L.camp[c.kind] || c.kind)} <span class="muted small">#${c.id} ${fmtDate(c.created_at)}</span></span><span class="num small">${c.state === 'done' ? '完成' : `${c.done}/${tot}`}</span></div><div class="bar"><i style="width:${pct}%"></i></div></div>`;
    }).join('') || '<div class="muted">暂无。</div>'}</div>
    <div class="panel pad"><h3>动态</h3><div class="log">${ov.logs.map((l) => `<div class="lv-${esc(l.level)}"><span class="muted num">${fmtDate(l.ts)}</span><span>${esc(l.message)}</span></div>`).join('')}</div></div>
  </div>`;
  $$('[data-run]', el).forEach((bt) => bt.onclick = async () => {
    const r = await act(() => post('/api/campaign', { kind: bt.dataset.run }));
    if (r) { toast(`已开始「${L.camp[bt.dataset.run]}」，生成 ${Object.values(r.seeded).reduce((a, b) => a + b, 0)} 个起始任务`); poll(); }
  });
  const go = async () => {
    const q = $('#customQ').value.trim();
    if (!q) return;
    await act(() => post('/api/campaign', { kind: 'search', params: { query: q } }), '已加入搜索队列（需要 Chrome 扩展）');
  };
  $('#customGo').onclick = go;
  $('#customQ').onkeydown = (e) => { if (e.key === 'Enter') go(); };
}

// ================================================================ 岗位
function chipGroup(label, key, options) {
  const cur = S.jf[key];
  return `<div class="chips"><span class="lbl">${label}</span>${Object.entries(options).map(([k, v]) =>
    `<button class="chip" data-k="${key}" data-v="${k}" aria-pressed="${cur.includes(k)}">${v}</button>`).join('')}</div>`;
}

function viewJobs(v) {
  S.jf = S.jf || loadFilters();
  v.innerHTML = `
  <div class="page-head"><div><h1>岗位</h1><p id="jobsCount" class="muted"></p></div>
    <div class="btn-row"><input type="url" id="addUrl" placeholder="粘贴招聘页或列表页网址" style="width:300px">
      <select id="addKind"><option value="detail">单个岗位</option><option value="listing">列表页</option></select>
      <button class="btn" id="addGo">添加</button>
      <a class="btn" href="/api/export/jobs.csv" download>导出表格</a></div></div>
  <div class="filters">
    <div class="line"><input type="search" id="fq" placeholder="搜标题、单位、正文、PI 姓名" value="${esc(S.jf.q)}">
      <select id="fsort"><option value="score">按推荐分</option><option value="deadline">按截止日期</option><option value="new">按发现时间</option></select>
      <select id="fstatus"><option value="">全部状态</option>${Object.entries(L.status).map(([k, x]) => `<option value="${k}">${x}</option>`).join('')}</select>
      <select id="fdays"><option value="0">不限发现时间</option><option value="3">近 3 天新增</option><option value="7">近 7 天新增</option><option value="30">近 30 天新增</option></select>
      <label class="check"><input type="checkbox" id="fstar"> 只看星标</label>
      <label class="check"><input type="checkbox" id="fpi"> 只看识别出 PI 的</label>
      <label class="check"><input type="checkbox" id="fexp"> 包含已截止</label></div>
    <div class="line">${chipGroup('相关性', 'relevance', L.rel)}${chipGroup('职位', 'ptypes', L.pos)}</div>
    <div class="line">${chipGroup('地区', 'regions', L.region)}${chipGroup('单位档位', 'tiers', L.tier)}</div>
  </div>
  <div class="split" id="jsplit"><div><div class="list-box" id="jlist"></div><div class="more" id="jmore"></div></div><div class="detail panel" id="jdetail"></div></div>`;
  $('#fsort').value = S.jf.sort;
  $('#fstatus').value = S.jf.status;
  $('#fdays').value = String(S.jf.days);
  $('#fstar').checked = S.jf.starred;
  $('#fpi').checked = S.jf.has_pi;
  $('#fexp').checked = S.jf.show_expired;
  let deb;
  $('#fq').oninput = (e) => { clearTimeout(deb); deb = setTimeout(() => { S.jf.q = e.target.value.trim(); reloadJobs(); }, 300); };
  $('#fsort').onchange = (e) => { S.jf.sort = e.target.value; reloadJobs(); };
  $('#fstatus').onchange = (e) => { S.jf.status = e.target.value; reloadJobs(); };
  $('#fdays').onchange = (e) => { S.jf.days = +e.target.value; reloadJobs(); };
  $('#fstar').onchange = (e) => { S.jf.starred = e.target.checked; reloadJobs(); };
  $('#fpi').onchange = (e) => { S.jf.has_pi = e.target.checked; reloadJobs(); };
  $('#fexp').onchange = (e) => { S.jf.show_expired = e.target.checked; reloadJobs(); };
  $$('.chip', v).forEach((c) => c.onclick = () => {
    const arr = S.jf[c.dataset.k];
    const i = arr.indexOf(c.dataset.v);
    if (i >= 0) arr.splice(i, 1); else arr.push(c.dataset.v);
    c.setAttribute('aria-pressed', i < 0);
    reloadJobs();
  });
  $('#addGo').onclick = async () => {
    const url = $('#addUrl').value.trim();
    if (!/^https?:\/\//.test(url)) { toast('请输入以 http 开头的网址'); return; }
    const r = await act(() => post('/api/fetch_url', { url, purpose: $('#addKind').value }));
    if (r) { toast(r.task_id ? '已加入队列，抓完会出现在列表里' : '这个网址已经在队列里'); $('#addUrl').value = ''; }
  };
  reloadJobs();
  if (S.param) openJob(+S.param);
  else $('#jsplit').classList.add('solo');
}

function jobQuery(page) {
  const f = S.jf;
  const p = new URLSearchParams({ q: f.q, relevance: f.relevance.join(','), ptypes: f.ptypes.join(','), regions: f.regions.join(','),
    tiers: f.tiers.join(','), status: f.status, starred: f.starred ? 1 : 0, has_pi: f.has_pi ? 1 : 0, hide_expired: f.show_expired ? 0 : 1,
    days: f.days, sort: f.sort, page, page_size: 40 });
  if (!f.ptypes.length) p.set('ptypes', 'postdoc,researcher,unknown,phd,faculty,staff');
  return '/api/jobs?' + p.toString();
}

async function reloadJobs(append = false) {
  saveFilters();
  S.jobsPage = append ? S.jobsPage + 1 : 1;
  const d = await act(() => api(jobQuery(S.jobsPage)));
  if (!d) return;
  S.jobs = append ? S.jobs.concat(d.items) : d.items;
  S.jobsTotal = d.total;
  paintJobList();
}

function jobRow(j) {
  const pis = j.pis.map((p) => `${esc(p.name)}${p.fit_score != null ? `<span class="muted">（${Math.round(p.fit_score)}）</span>` : ''}`).join('，');
  const where = [j.inst_name || j.org_name, j.tier_label !== '未匹配' ? j.tier_label : '', j.country].filter(Boolean).map(esc).join(' / ');
  return `<div class="jobrow ${S.sel === j.id ? 'on' : ''}" data-id="${j.id}" tabindex="0">
    ${gauge(j.score, j.relevance)}
    <div class="body">
      <div class="ttl ${j.is_stub ? 'stub' : ''}">${esc(j.title)}</div>
      <div class="meta"><span>${where || '单位未识别'}</span><span class="rel ${esc(j.relevance)}">${L.rel[j.relevance] || ''}</span><span>${L.pos[j.position_type] || ''}</span>${j.is_stub ? '<span class="tag warn">仅标题，待抓详情</span>' : ''}</div>
      <div class="meta">${j.tags.map((t) => `<span class="tag">${esc(term(t))}</span>`).join('')}${j.neg_tags.map((t) => `<span class="tag neg">${esc(term(t))}</span>`).join('')}${pis ? `<span>PI：${pis}</span>` : ''}</div>
    </div>
    <div class="side">${daysHtml(j.days_left, j.deadline_kind)}<span class="small muted">${L.status[j.status] || ''}</span>
      <button class="star ${j.starred ? 'on' : ''}" data-star="${j.id}" aria-label="星标" title="星标">★</button></div>
  </div>`;
}

function paintJobList() {
  $('#jobsCount').textContent = `符合条件 ${S.jobsTotal} 个`;
  const box = $('#jlist');
  box.innerHTML = S.jobs.length ? S.jobs.map(jobRow).join('') : `<div class="empty"><b>没有符合条件的岗位</b>放宽上方的筛选条件，或到“总览”开始一次采集。</div>`;
  $('#jmore').innerHTML = S.jobs.length < S.jobsTotal ? '<button class="btn" id="moreBtn">再加载 40 条</button>' : '';
  if ($('#moreBtn')) $('#moreBtn').onclick = () => reloadJobs(true);
  $$('.jobrow', box).forEach((r) => {
    r.onclick = (e) => { if (e.target.closest('[data-star]')) return; location.hash = '#/jobs/' + r.dataset.id; };
    r.onkeydown = (e) => { if (e.key === 'Enter') location.hash = '#/jobs/' + r.dataset.id; };
  });
  $$('[data-star]', box).forEach((b) => b.onclick = async () => {
    const on = !b.classList.contains('on');
    await act(() => post('/api/jobs/' + b.dataset.star, { starred: on }));
    b.classList.toggle('on', on);
  });
}

function highlight(text, matched) {
  let h = esc(text);
  const terms = [];
  (matched || []).forEach((g) => g.terms.forEach((t) => terms.push([t.replace(/\*$/, ''), !g.positive, t.endsWith('*')])));
  terms.sort((a, b) => b[0].length - a[0].length);
  terms.slice(0, 30).forEach(([t, neg, star]) => {
    if (t.length < 3) return;
    const body = esc(t).replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/[\s-]+/g, '[\\s\\-]+');
    const re = new RegExp(`(^|[^A-Za-z0-9>])(${body}${star ? '[A-Za-zÀ-ÿ]*' : ''})(?![A-Za-z0-9])`, 'gi');
    h = h.replace(re, `$1<mark${neg ? ' class="neg"' : ''}>$2</mark>`);
  });
  return h;
}

async function openJob(id) {
  S.sel = id;
  $('#jsplit').classList.remove('solo');
  $$('.jobrow').forEach((r) => r.classList.toggle('on', +r.dataset.id === id));
  const box = $('#jdetail');
  box.innerHTML = '<div class="pad muted">加载中…</div>';
  const j = await act(() => api('/api/jobs/' + id));
  if (!j) { box.innerHTML = '<div class="pad">岗位不存在（可能已与其他网站上的同一岗位合并）。</div>'; return; }
  const sd = j.score_detail || {};
  const bars = [['topic', '主题', 40], ['profile', '与我匹配', 10], ['position', '职位类型', 10], ['institution', '单位', 15], ['pi', 'PI', 15], ['region', '地区', 5], ['timeliness', '时效', 5]]
    .map(([k, n, mx]) => `<span>${n}</span><div class="b"><i style="width:${Math.min(100, ((sd[k] || 0) / mx) * 100)}%"></i></div><span class="num">${sd[k] ?? 0}</span>`).join('');
  const why = (j.matched || []).map((g) => g.terms.slice(0, 5).map((t) => `<span class="tag ${g.positive ? (g.group === 'hydro' || g.group === 'cryo' ? 'river' : '') : 'neg'}" title="${esc(g.label)}">${esc(term(t))}</span>`).join('')).join('');
  const people = j.pis.map((p) => `
    <div class="person ${p.role === 'contact' ? 'contact' : ''}">
      <div class="who"><span><b><a href="#/pis/${p.id}">${esc(p.prefix ? p.prefix + ' ' : '')}${esc(p.name)}</a></b> <span class="tag">${L.role[p.role] || esc(p.role)}</span>${p.watch ? '<span class="tag warn">已关注</span>' : ''}</span>
        <span class="num">${p.fit_score != null ? '匹配 ' + Math.round(p.fit_score) : (p.status === 'queued' ? '画像中…' : p.status === 'ambiguous' ? '同名待确认' : '')}</span></div>
      <div class="small muted">${[p.institution, p.h_index != null ? 'h 指数 ' + p.h_index : '', p.cns ? `Nature/Science 一作或通讯 ${p.cns} 篇` : '', p.has_erc ? 'ERC 项目' : '', ...(p.hats || [])].filter(Boolean).map(esc).join('，')}${p.email ? `，<a href="mailto:${esc(p.email)}">${esc(p.email)}</a>` : ''}</div>
      ${(p.evidence || []).slice(0, 1).map((e) => `<div class="quote">${esc(e)}</div>`).join('')}
    </div>`).join('') || `<p class="muted">原文里没有写明导师或科研联系人。可在课题组主页或通过系里查询。</p>`;
  box.innerHTML = `<div class="pad">
    <h2>${esc(j.title)}</h2>
    <div class="muted" style="margin-top:4px">${esc(j.org_name || '单位未识别')}${j.institution ? `（${esc(j.tier_label)}${j.institution.qs ? '，QS 约 ' + j.institution.qs : ''}）` : ''}${j.country ? '，' + esc(j.country) : ''}${j.department ? '，' + esc(j.department) : ''}</div>
    <div class="facts">
      <div class="dl"><span>截止</span><b>${j.deadline ? esc(j.deadline) : (j.deadline_kind === 'rolling' ? '招满为止' : '未注明')}</b> ${j.deadline ? daysHtml(j.days_left) : ''}</div>
      <div><span>相关性</span><b class="rel ${esc(j.relevance)}">${esc(j.relevance_label)}</b></div>
      <div><span>职位类型</span><b>${esc(j.position_label)}</b></div>
      <div><span>推荐分</span><b class="num">${j.score}</b></div>
      ${j.duration ? `<div><span>时长</span><b>${esc(j.duration)}</b></div>` : ''}
      ${j.salary ? `<div><span>待遇</span><b>${esc(j.salary)}</b></div>` : ''}
      ${j.start_date ? `<div><span>开始时间</span><b>${esc(j.start_date)}</b></div>` : ''}
      ${j.posted_date ? `<div><span>发布</span><b>${esc(j.posted_date)}</b></div>` : ''}
    </div>
    ${j.deadline_text && j.deadline_text !== 'validThrough' ? `<div class="quote">截止日期依据：${esc(j.deadline_text)}</div>` : ''}
    <div class="btn-row" style="margin:12px 0">
      <a class="btn primary" href="${esc(safeUrl(j.url))}" target="_blank" rel="noopener">打开原文</a>
      ${j.apply_url ? `<a class="btn" href="${esc(safeUrl(j.apply_url))}" target="_blank" rel="noopener">投递页面</a>` : ''}
      ${j.archive ? `<a class="btn" href="${esc(j.archive)}" target="_blank">原文存档</a>` : ''}
      <button class="btn primary" id="jHub">发送到 LinkHub</button>
      <button class="btn" id="jRefetch">重新抓取</button>
      <button class="btn" id="jSum">中文摘要</button>
      <select id="jStatus">${Object.entries(L.status).map(([k, x]) => `<option value="${k}" ${j.status === k ? 'selected' : ''}>${x}</option>`).join('')}</select>
      <button class="star ${j.starred ? 'on' : ''}" id="jStar" title="星标">★</button>
    </div>
    ${j.summary_zh ? `<div class="desc" style="max-height:none;margin-bottom:12px">${esc(j.summary_zh)}</div>` : ''}
    <h3>导师与联系人</h3>${people}
    <hr class="sep"><h3>为什么这样分类</h3>
    <div class="why" style="margin-top:6px">${why || '<span class="muted">没有命中关键词</span>'}</div>
    ${j.excluded_reason ? `<p class="small" style="color:var(--sediment)">${esc(j.excluded_reason)}</p>` : ''}
    ${(j.profile_hits || []).length ? `<p class="small muted">与你的研究关键词重合：${j.profile_hits.map((t) => esc(term(t))).join('、')}</p>` : ''}
    <div class="scorebars">${bars}</div>
    ${sd.multiplier && sd.multiplier < 1 ? `<p class="small muted">总分乘以 ${sd.multiplier}（边缘/排除/已截止/已关闭的岗位降权）</p>` : ''}
    <hr class="sep"><h3>备注</h3><textarea id="jNotes" rows="3" placeholder="例如：已给 PI 发邮件 11/20">${esc(j.notes || '')}</textarea>
    <hr class="sep"><h3>来源（${j.source_links.length}）</h3>
    ${j.source_links.map((s) => `<div class="src"><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener">${esc(s.source || '链接')}</a> <span class="muted">${esc(s.url)}</span></div>`).join('')}
    <details ${j.is_stub ? '' : 'open'}><summary>招聘原文${j.is_stub ? '（尚未抓到详情，只有摘要）' : ''}</summary><div class="desc">${highlight(j.description || '', j.matched)}</div></details>
    <div class="btn-row" style="margin-top:10px"><button class="btn quiet danger" id="jDel">删除此岗位</button></div>
  </div>`;
  $('#jHub').onclick = () => shareJob('postdoc', j);
  $('#jStatus').onchange = (e) => act(() => post('/api/jobs/' + id, { status: e.target.value }), '状态已更新');
  $('#jStar').onclick = async (e) => { const on = !e.target.classList.contains('on'); await act(() => post('/api/jobs/' + id, { starred: on })); e.target.classList.toggle('on', on); };
  $('#jNotes').onchange = (e) => act(() => post('/api/jobs/' + id, { notes: e.target.value }), '备注已保存');
  $('#jRefetch').onclick = () => act(() => post(`/api/jobs/${id}/refetch`), '已加入队列');
  $('#jSum').onclick = async () => { toast('正在生成…'); const r = await act(() => post(`/api/jobs/${id}/summary`)); if (r) openJob(id); };
  $('#jDel').onclick = async () => { if (!confirm('删除这个岗位？')) return; await act(() => del('/api/jobs/' + id), '已删除'); location.hash = '#/jobs'; reloadJobs(); };
}

// ================================================================ PI
function viewPis(v) {
  v.innerHTML = `<div class="page-head"><div><h1>PI 画像</h1><p>从招聘原文识别出的导师，以及你关注的导师。画像来自 OpenAlex 和 ORCID 公开数据，每一项都给出来源。</p></div>
    <div class="btn-row"><input type="search" id="pq" placeholder="姓名或单位"><select id="psort"><option value="fit">按匹配分</option><option value="name">按姓名</option><option value="new">按加入时间</option></select>
    <label class="check"><input type="checkbox" id="pjobs"> 只看有岗位的</label><a class="btn" href="/api/export/pis.csv" download>导出表格</a></div></div>
  <div class="split" id="psplit"><div class="tbl-wrap"><table class="t" id="ptable"></table></div><div class="detail panel" id="pdetail"></div></div>`;
  const load = async () => {
    const q = new URLSearchParams({ q: $('#pq').value.trim(), sort: $('#psort').value, has_jobs: $('#pjobs').checked ? 1 : 0 });
    S.pis = (await act(() => api('/api/pis?' + q))) || [];
    paintPiTable();
  };
  let deb;
  $('#pq').oninput = () => { clearTimeout(deb); deb = setTimeout(load, 300); };
  $('#psort').onchange = load;
  $('#pjobs').onchange = load;
  load();
  if (S.param) openPi(+S.param); else $('#psplit').classList.add('solo');
}

function piStatus(p) {
  return { queued: '画像中', ambiguous: '同名待确认', not_found: '未找到', error: '出错', new: '未画像' }[p.status] || '';
}

function paintPiTable() {
  const t = $('#ptable');
  t.classList.toggle('narrow', !!S.piSel);
  t.innerHTML = `<thead><tr><th>匹配</th><th>姓名</th><th>单位</th><th title="h 指数">h</th><th title="近 3 年论文数">近3年</th><th title="Nature/Science 一作、末位或通讯 / 总数">CNS</th><th>基金/帽子</th><th class="opt" title="近 6 年 AI 相关论文">AI</th><th class="opt" title="近 6 年冰冻圈论文">冰冻圈</th><th class="opt">岗位</th></tr></thead><tbody>${
    S.pis.map((p) => `<tr class="click ${S.piSel === p.id ? 'on' : ''}" data-id="${p.id}">
      <td class="num">${p.fit_score != null ? Math.round(p.fit_score) : `<span class="muted small">${piStatus(p)}</span>`}</td>
      <td><b>${esc(p.name)}</b>${p.watch ? ' <span class="tag warn">关注</span>' : ''}${p.meteo_dominant ? ' <span class="tag neg" title="研究以气象为主">气象</span>' : ''}</td>
      <td>${esc(p.institution || '')}<div class="small muted">${esc(p.tier_label || '')}</div></td>
      <td class="num">${p.h_index ?? ''}</td><td class="num">${p.works_last3 ?? ''}</td>
      <td class="num">${p.cns_total ? `${p.cns_senior}/${p.cns_total}` : ''}</td>
      <td>${p.has_erc ? '<span class="tag river">ERC</span>' : ''}${(p.hats || []).filter((h) => !/ERC/.test(h)).slice(0, 2).map((h) => `<span class="tag">${esc(h)}</span>`).join('')}</td>
      <td class="num opt">${p.ml ?? ''}</td><td class="num opt">${p.cryo ?? ''}</td><td class="num opt">${p.n_jobs || ''}</td></tr>`).join('')
  }</tbody>`;
  if (!S.pis.length) t.innerHTML = '<tbody><tr><td class="empty"><b>还没有 PI</b>采集到岗位后会自动识别导师；也可以在“关注 PI”里手动添加。</td></tr></tbody>';
  $$('tr.click', t).forEach((r) => r.onclick = () => { location.hash = '#/pis/' + r.dataset.id; });
}

function paperList(list, label) {
  if (!list || !list.length) return '';
  return `<details ${label === '' ? 'open' : ''}><summary>${label}（${list.length}）</summary>${list.map((w) => {
    const senior = w.position === 'first' || w.position === 'last' || w.corresponding;
    const pos = [w.position === 'first' ? '第一作者' : w.position === 'last' ? '末位作者' : w.position === 'middle' ? '中间作者' : '', w.corresponding ? '通讯作者' : ''].filter(Boolean).join('、');
    return `<div class="paper">${w.doi ? `<a href="${esc(safeUrl(w.doi))}" target="_blank" rel="noopener">${esc(w.title)}</a>` : esc(w.title)}
      <div class="small muted">${esc(w.venue || '')} ${w.year || ''}${w.cited ? `，被引 ${w.cited}` : ''} <span class="pos ${senior ? 'senior' : ''}">${pos}</span></div></div>`;
  }).join('')}</details>`;
}

async function openPi(id) {
  S.piSel = id;
  $('#psplit').classList.remove('solo');
  $$('#ptable tr.click').forEach((r) => r.classList.toggle('on', +r.dataset.id === id));
  $('#ptable').classList.add('narrow');
  const box = $('#pdetail');
  box.innerHTML = '<div class="pad muted">加载中…</div>';
  const p = await act(() => api('/api/pis/' + id));
  if (!p) return;
  const m = p.metrics || {}, pr = p.profile || {}, fd = p.fit_detail || {};
  const cns = m.cns || {}, top = m.top_venues || {};
  const fitBars = [['overlap', '研究重合', 25], ['ai', 'AI 方向', 15], ['cryo', '冰冻圈', 10], ['cns', 'CNS 论文', 20], ['grants', '基金/帽子', 15], ['activity', '活跃度', 10], ['region', '地区', 5]]
    .map(([k, n, mx]) => `<span>${n}</span><div class="b"><i style="width:${Math.min(100, ((fd[k] || 0) / mx) * 100)}%"></i></div><span class="num">${fd[k] ?? 0}</span>`).join('');
  const cands = p.status === 'ambiguous' || p.status === 'not_found' ? `
    <div class="alert"><div class="grow"><b>${p.status === 'ambiguous' ? 'OpenAlex 里有多个同名学者，请选出正确的人' : 'OpenAlex 里没找到这个人'}</b>
    <div class="cands">${(p.candidates || []).map((c) => `<label><input type="radio" name="cand" value="${esc(c.openalex_id)}"> <b>${esc(c.display_name)}</b>，${esc((c.institutions || []).join('；'))}
      <div class="small muted">${c.works_count} 篇论文，h ${c.h_index ?? '?'}，${esc((c.topics || []).join('、'))}</div></label>`).join('') || '<p class="small">可以检查姓名拼写或单位后点“重新画像”。</p>'}</div>
    ${(p.candidates || []).length ? '<button class="btn primary" id="candOk">就是这个人</button>' : ''}</div></div>` : '';
  const grants = [...(m.grants || []), ...(m.grants_inferred || [])];
  box.innerHTML = `<div class="pad">
    <div class="btn-row" style="justify-content:space-between;align-items:flex-start">
      <div><h2>${esc(p.prefix ? p.prefix + ' ' : '')}${esc(p.name)}</h2>
        <div class="muted">${esc(pr.current_role || '')}${pr.current_role ? '，' : ''}${esc(p.institution || '单位未知')}${p.country ? '，' + esc(p.country) : ''}</div></div>
      <div style="text-align:right"><div class="fit">${p.fit_score != null ? Math.round(p.fit_score) : '—'}</div><div class="small muted">与你的匹配分</div></div>
    </div>
    <div class="btn-row" style="margin:10px 0">
      ${p.email ? `<a class="btn" href="mailto:${esc(p.email)}">${esc(p.email)}</a>` : ''}
      ${p.homepage ? `<a class="btn" href="${esc(safeUrl(p.homepage))}" target="_blank" rel="noopener">主页</a>` : ''}
      ${p.orcid ? `<a class="btn" href="${esc(safeUrl(p.orcid))}" target="_blank" rel="noopener">ORCID</a>` : ''}
      ${p.openalex_id ? `<a class="btn" href="https://openalex.org/${esc(p.openalex_id)}" target="_blank" rel="noopener">OpenAlex</a>` : ''}
      <a class="btn" href="${esc(p.scholar_url)}" target="_blank" rel="noopener">谷歌学术</a>
      <button class="btn" id="piWatch">${p.watch ? '取消关注' : '关注'}</button>
      <button class="btn" id="piRe">重新画像</button>
    </div>
    ${cands}
    ${p.status === 'queued' ? '<p class="muted">正在从 OpenAlex / ORCID 拉取数据，稍后刷新。</p>' : ''}
    ${m.openalex_id ? `
    <div class="metrics">
      <div><b>${m.h_index ?? '—'}</b><span>h 指数</span></div>
      <div><b>${m.works_last3 ?? '—'}</b><span>近 3 年论文</span></div>
      <div><b>${cns.senior ?? 0}/${cns.total ?? 0}</b><span>Nature/Science 一作·末位·通讯/总数</span></div>
      <div><b>${top.senior ?? 0}/${top.total ?? 0}</b><span>Nature 子刊等 一作·末位·通讯/总数</span></div>
      <div><b>${m.ml_works_6y ?? 0}</b><span>近 6 年 AI 相关论文</span></div>
      <div><b>${m.cryo_works_6y ?? 0}</b><span>近 6 年冰冻圈论文</span></div>
      <div><b>${m.senior_share_recent != null ? Math.round(m.senior_share_recent * 100) + '%' : '—'}</b><span>近 5 年末位/通讯占比</span></div>
      <div><b>${m.first_year || '—'}</b><span>首篇论文年份</span></div>
    </div>
    ${m.meteo_dominant ? '<div class="alert"><div class="grow">这个课题组的研究以气象/大气为主，按你的偏好已扣分。</div></div>' : ''}
    <div class="scorebars">${fitBars}</div>
    ${(fd.overlap_hits || []).length ? `<p class="small muted">与你研究重合：${fd.overlap_hits.map((t) => esc(term(t))).join('、')}</p>` : ''}
    <hr class="sep"><h3>基金与“帽子”</h3>
    ${(m.hats || []).length ? `<div class="why" style="margin:6px 0">${m.hats.map((h) => `<span class="tag river" title="${esc(h.source)}">${esc(h.label)}（${esc(h.cn)}）${h.year ? ' ' + h.year : ''}</span>`).join('')}</div>` : '<p class="muted small">未发现可对应国内“帽子”的基金。</p>'}
    ${grants.slice(0, 12).map((g) => `<div class="paper">${g.url ? `<a href="${esc(safeUrl(g.url))}" target="_blank" rel="noopener">${esc(g.title || g.scheme)}</a>` : esc(g.title || g.scheme)}
      <div class="small muted">${esc(g.funder)}${g.scheme ? '，' + esc(g.scheme) : ''}${g.start_year ? '，' + g.start_year : ''}${g.amount ? `，${Math.round(g.amount).toLocaleString()} ${esc(g.currency)}` : ''}，${esc(g.source)}${g.n_senior ? `（${g.n_senior} 篇末位/通讯作者论文致谢）` : ''}${g.note ? '，' + esc(g.note) : ''}</div></div>`).join('')}
    <p class="small muted">“帽子”对应关系仅为近似参考（如 ERC Starting≈优青、ERC Consolidator≈杰青、NWO Vidi≈优青、NSF CAREER≈优青）。</p>
    <hr class="sep"><h3>论文</h3>
    ${paperList(cns.list, 'Nature / Science')}
    ${paperList(top.list, 'Nature 子刊、PNAS、Science Advances 等')}
    ${paperList(m.recent_works, '近期论文')}
    ${paperList(m.top_cited, '高被引')}
    <hr class="sep"><h3>研究方向（OpenAlex 主题）</h3>
    <div class="why">${(m.topics || []).map((t) => `<span class="tag" title="${esc(t.field || '')}">${esc(t.name)}（${t.count}）</span>`).join('')}</div>` : ''}
    ${(pr.orcid_employment || []).length ? `<hr class="sep"><h3>任职经历（ORCID）</h3>${pr.orcid_employment.map((e) => `<div class="paper">${esc(e.role || '职位未填')}，${esc(e.org)}${e.department ? '，' + esc(e.department) : ''} <span class="muted small">${esc(e.start)}–${esc(e.end || '至今')}</span></div>`).join('')}${pr.phd ? `<p class="small muted">博士：${esc(pr.phd.org)} ${esc(pr.phd.end || '')}</p>` : ''}` : ''}
    ${pr.homepage_excerpt ? `<hr class="sep"><h3>主页摘录</h3><div class="quote">${esc(pr.homepage_excerpt)}</div>${(pr.homepage_openings || []).map((o) => `<div class="quote" style="border-color:var(--sediment)">提到招人：${esc(o)}</div>`).join('')}` : ''}
    ${p.talking_points ? `<hr class="sep"><h3>套磁要点</h3>
      ${p.talking_points.hooks.map((h) => `<div class="quote">${esc(h)}</div>`).join('')}
      ${p.talking_points.papers_to_mention.length ? `<p class="small">可以提到的论文：${p.talking_points.papers_to_mention.map((w) => `《${esc(w.title)}》（${w.year}）`).join('；')}</p>` : '<p class="small muted">近期论文里没有和你关键词重合的。</p>'}
      <div class="btn-row"><button class="btn" id="piMail">用大模型起草邮件</button></div><div id="mailOut"></div>` : ''}
    <hr class="sep"><h3>关联岗位（${p.jobs.length}）</h3>
    ${p.jobs.map((j) => `<div class="src"><a href="#/jobs/${j.id}">${esc(j.title)}</a> <span class="muted">${esc(L.role[j.role] || '')}，${fmtDay(j.first_seen)}${j.deadline ? '，截止 ' + esc(j.deadline) : ''}</span></div>`).join('') || '<p class="muted small">暂无。</p>'}
    ${p.events.length ? `<hr class="sep"><h3>招聘线索</h3>${p.events.map((e) => `<div class="event"><a href="${esc(safeUrl(e.url))}" target="_blank" rel="noopener">${esc(e.title)}</a><div class="small muted">${fmtDate(e.ts)} ${esc(e.snippet || '')}</div></div>`).join('')}` : ''}
    <hr class="sep"><h3>课题组主页（用于监控变化）</h3>
    <div class="btn-row"><input type="url" id="piLab" value="${esc(p.lab_url || '')}" placeholder="https://…" style="flex:1"><button class="btn" id="piLabSave">保存</button></div>
    <h3 style="margin-top:12px">备注</h3><textarea id="piNotes" rows="3">${esc(p.notes || '')}</textarea>
    <div class="btn-row" style="margin-top:10px"><button class="btn quiet danger" id="piDel">删除此 PI</button></div>
  </div>`;
  $('#piWatch').onclick = async () => { await act(() => post('/api/pis/' + id, { watch: !p.watch }), p.watch ? '已取消关注' : '已关注'); openPi(id); };
  $('#piRe').onclick = () => act(() => post(`/api/pis/${id}/enrich`), '已加入画像队列');
  $('#piNotes').onchange = (e) => act(() => post('/api/pis/' + id, { notes: e.target.value }), '备注已保存');
  $('#piLabSave').onclick = () => act(() => post('/api/pis/' + id, { lab_url: $('#piLab').value.trim() }), '已保存，关注检查时会对比页面变化');
  $('#piDel').onclick = async () => { if (!confirm('删除这个 PI？')) return; await act(() => del('/api/pis/' + id), '已删除'); location.hash = '#/pis'; };
  if ($('#candOk')) $('#candOk').onclick = async () => {
    const c = $('input[name=cand]:checked');
    if (!c) { toast('先选一个'); return; }
    await act(() => post(`/api/pis/${id}/choose`, { openalex_id: c.value }), '已确认，正在重新画像');
    setTimeout(() => openPi(id), 4000);
  };
  if ($('#piMail')) $('#piMail').onclick = async () => {
    $('#mailOut').innerHTML = '<p class="muted">生成中…</p>';
    const r = await act(() => post(`/api/pis/${id}/email`, {}));
    $('#mailOut').innerHTML = r ? `<textarea rows="12" style="margin-top:8px">${esc(r.draft)}</textarea>` : '';
  };
}

// ================================================================ 关注
function viewWatch(v) {
  v.innerHTML = `<div class="page-head"><div><h1>关注 PI</h1><p>定期用搜索引擎检查这些导师有没有新的招聘信息，并监控课题组主页的变化。“检查关注的 PI”需要 Chrome 扩展。</p></div>
    <div class="btn-row"><button class="btn primary" id="wRun">现在检查</button><button class="btn" id="wSeen">全部标为已读</button></div></div>
  <div class="ov-grid">
    <div class="panel pad"><h3>添加导师</h3>
      <div class="fgrid" style="margin-top:8px"><label>姓名（英文全名）<input type="text" id="wName" placeholder="Walter Immerzeel"></label>
      <label>单位<input type="text" id="wInst" placeholder="Utrecht University"></label>
      <label>备注<input type="text" id="wNote" placeholder="为什么关注"></label></div>
      <button class="btn primary" id="wAdd" style="margin-top:10px">添加并生成画像</button>
      <hr class="sep"><div id="wList"></div></div>
    <div class="panel pad"><h3>新线索</h3><div id="wEvents"></div></div>
  </div>`;
  const load = async () => {
    const [list, ev] = await Promise.all([api('/api/pis?watch=1&sort=fit'), api('/api/watch/events')]);
    $('#wList').innerHTML = list.map((p) => `<div class="list-rows"><div><span class="num">${p.fit_score != null ? Math.round(p.fit_score) : '—'}</span>
      <a class="t" href="#/pis/${p.id}">${esc(p.name)}</a><span class="muted small">${esc(p.institution || '')}</span></div></div>`).join('') || '<p class="muted">还没有关注任何导师。</p>';
    $('#wEvents').innerHTML = ev.map((e) => `<div class="event ${e.seen ? '' : 'new'}"><div><b>${esc(e.pi_name)}</b> ${e.kind === 'lab_changed' ? '<span class="tag warn">主页有变化</span>' : ''}</div>
      <a href="${esc(safeUrl(e.url))}" target="_blank" rel="noopener">${esc(e.title)}</a>
      <div class="small muted">${fmtDate(e.ts)} ${esc(e.snippet || '')}</div>${e.job_id ? `<a class="small" href="#/jobs/${e.job_id}">查看岗位</a>` : ''}</div>`).join('') || '<p class="muted">暂时没有。点“现在检查”。</p>';
  };
  $('#wRun').onclick = () => act(() => post('/api/campaign', { kind: 'watchlist' }), '已开始检查');
  $('#wSeen').onclick = async () => { await act(() => post('/api/watch/seen')); load(); poll(); };
  $('#wAdd').onclick = async () => {
    const r = await act(() => post('/api/pis', { name: $('#wName').value, institution: $('#wInst').value, note: $('#wNote').value, watch: true }), '已添加');
    if (r) { $('#wName').value = ''; $('#wInst').value = ''; $('#wNote').value = ''; load(); }
  };
  load();
}

// ================================================================ 数据源
function viewSources(v) {
  v.innerHTML = `<div class="page-head"><div><h1>数据源</h1><p>“直连”由本机程序直接读取（快）；“浏览器”交给你的 Chrome 打开（需要登录或有验证的网站）。新网址第一次用前可以点“测试”。</p></div></div>
  <div class="panel" style="margin-bottom:10px"><div class="tbl-wrap" style="max-height:none;border:0"><table class="t" id="btable"></table></div></div>
  <div class="panel pad" style="margin-bottom:18px"><h3>添加招聘网站</h3>
    <p class="small muted" style="margin:4px 0 8px">网址里写 {q} 会依次替换成设置里的关键词；不写则整页抓取后按主题过滤。课题组主页、系里的招聘页也可以加在这里。</p>
    <div class="btn-row"><input type="text" id="nbName" placeholder="名称，如 Uppsala 地球科学系招聘" style="width:240px">
      <input type="url" id="nbUrl" placeholder="https://…" style="flex:1;min-width:260px">
      <select id="nbKind"><option value="listing">网页列表</option><option value="rss">RSS</option></select>
      <select id="nbExec"><option value="auto">自动</option><option value="direct">直连</option><option value="browser">浏览器</option></select>
      <button class="btn primary" id="nbAdd">添加</button></div></div>
  <div class="page-head"><div><h2>院校与研究所</h2><p>院校扫描用搜索引擎的 site: 语法查找各校官网上的水文博后岗位。QS 名次为近似值，可在 data/resources/institutions.csv 里修改。</p></div>
    <div class="btn-row"><select id="iReg"><option value="">全部地区</option>${Object.entries(L.region).filter(([k]) => k !== 'unknown').map(([k, x]) => `<option value="${k}">${x}</option>`).join('')}</select>
    <input type="search" id="iq" placeholder="搜索院校"><button class="btn primary" id="iScan">扫描勾选的院校</button></div></div>
  <div class="tbl-wrap"><table class="t" id="itable"></table></div>`;
  const loadB = async () => {
    const d = await api('/api/sources');
    $('#btable').innerHTML = `<thead><tr><th>启用</th><th>网站</th><th>方式</th><th>最近测试</th><th>收录岗位</th><th></th></tr></thead><tbody>${d.boards.map((b, i) => `
      <tr><td><input type="checkbox" data-b="${i}" ${b.enabled ? 'checked' : ''}></td>
      <td><b>${esc(b.name)}</b>${b.verified ? '' : ' <span class="tag warn" title="网址格式未经实测，建议先测试">未实测</span>'}<div class="small muted">${esc(b.url || '领英搜索（关键词在设置里）')}</div></td>
      <td>${b.kind === 'rss' ? 'RSS 直连' : b.executor === 'browser' || b.kind === 'linkedin' ? '浏览器' : '直连'}</td>
      <td class="small">${b.probe ? `${fmtDate(b.probe.ts)}，找到 ${b.probe.count} 个链接<div class="muted">${esc((b.probe.sample || []).slice(0, 2).join('；'))}</div>` : '<span class="muted">未测试</span>'}</td>
      <td class="num">${b.jobs || ''}</td><td class="btn-row"><button class="btn" data-test="${esc(b.id)}">测试</button>${b.id.startsWith('custom_') ? `<button class="btn quiet danger" data-delb="${esc(b.id)}">删除</button>` : ''}</td></tr>`).join('')}</tbody>`;
    $$('[data-delb]').forEach((bt) => bt.onclick = async () => { if (!confirm('删除这个数据源？')) return; await act(() => del('/api/sources/' + bt.dataset.delb), '已删除'); loadB(); });
    $$('[data-b]').forEach((c) => c.onchange = async () => { d.boards[+c.dataset.b].enabled = c.checked; await act(() => post('/api/sources', { boards: d.boards }), '已保存'); });
    $$('[data-test]').forEach((b) => b.onclick = async () => { await act(() => post(`/api/sources/${b.dataset.test}/test`), '已加入测试，稍后刷新本页查看结果'); setTimeout(loadB, 8000); });
  };
  const loadI = async () => {
    const q = new URLSearchParams({ region: $('#iReg').value, q: $('#iq').value.trim() });
    const rows = await api('/api/institutions?' + q);
    $('#itable').innerHTML = `<thead><tr><th><input type="checkbox" id="iAll" aria-label="全选"></th><th>名称</th><th>档位</th><th>国家</th><th>域名</th><th>官网招聘页（可选）</th><th>相关岗位</th><th>参与扫描</th></tr></thead><tbody>${rows.map((r) => `
      <tr><td><input type="checkbox" class="isel" value="${esc(r.id)}"></td><td><b>${esc(r.name)}</b>${r.note ? `<div class="small muted">${esc(r.note)}</div>` : ''}</td>
      <td>${esc(r.tier_label)}${r.qs ? ` <span class="muted small">≈${r.qs}</span>` : ''}</td><td>${esc(r.country)}</td><td class="small">${esc(r.domains.join(', '))}</td>
      <td><input type="url" class="icu" data-id="${esc(r.id)}" value="${esc(r.careers_url || '')}" placeholder="扫描时直接读取" style="width:180px"></td>
      <td class="num">${r.jobs || ''}</td><td><input type="checkbox" class="ien" data-id="${esc(r.id)}" ${r.enabled ? 'checked' : ''}></td></tr>`).join('')}</tbody>`;
    $('#iAll').onchange = (e) => $$('.isel').forEach((c) => (c.checked = e.target.checked));
    $$('.ien').forEach((c) => c.onchange = () => act(() => post('/api/institutions/' + c.dataset.id, { enabled: c.checked }), '已保存'));
    $$('.icu').forEach((c) => c.onchange = () => act(() => post('/api/institutions/' + c.dataset.id, { careers_url: c.value.trim() }), '已保存'));
  };
  $('#nbAdd').onclick = async () => {
    const r = await act(() => post('/api/sources/add', { name: $('#nbName').value, url: $('#nbUrl').value.trim(), kind: $('#nbKind').value, executor: $('#nbExec').value }), '已添加，建议先点“测试”');
    if (r) { $('#nbName').value = ''; $('#nbUrl').value = ''; loadB(); }
  };
  $('#iReg').onchange = loadI;
  let deb;
  $('#iq').oninput = () => { clearTimeout(deb); deb = setTimeout(loadI, 300); };
  $('#iScan').onclick = async () => {
    const ids = $$('.isel:checked').map((c) => c.value);
    if (!ids.length) { toast('先勾选要扫描的院校'); return; }
    await act(() => post('/api/campaign', { kind: 'institutions', params: { institution_ids: ids } }), `已开始扫描 ${ids.length} 所院校`);
  };
  loadB();
  loadI();
}

// ================================================================ 任务
function viewTasks(v) {
  v.innerHTML = `<div class="page-head"><div><h1>任务队列</h1><p>每个任务是一次网页读取。同一网站之间自动间隔几秒，谷歌搜索间隔更长并有每小时上限，以减少验证码。</p></div>
    <div class="btn-row"><button class="btn" id="tPause"></button><button class="btn" id="tRetry">重试失败的</button><button class="btn" id="tCancel">取消排队中的</button><button class="btn" id="tClear">清理已完成</button></div></div>
  <div class="chips" id="tStates" style="margin-bottom:10px"></div>
  <div class="tbl-wrap"><table class="t" id="ttable"></table></div>
  <h2 style="margin:20px 0 8px">日志</h2><div class="panel pad log" id="tlog"></div>`;
  let filter = '';
  const load = async () => {
    const [rows, logs] = await Promise.all([api('/api/tasks?limit=300' + (filter ? '&state=' + filter : '')), api('/api/logs?limit=80')]);
    const b = S.ov ? S.ov.bridge : { by_state: {}, paused: false };
    $('#tPause').textContent = b.paused ? '继续' : '暂停';
    $('#tStates').innerHTML = `<span class="lbl">状态</span>` + [['', '全部'], ['waiting_user,running', '进行中'], ['pending', '排队'], ['failed', '失败'], ['done', '完成']].map(([k, x]) =>
      `<button class="chip" data-f="${k}" aria-pressed="${filter === k}">${x}${k && b.by_state[k.split(',')[0]] ? ' ' + b.by_state[k.split(',')[0]] : ''}</button>`).join('');
    $$('[data-f]').forEach((c) => c.onclick = () => { filter = c.dataset.f; load(); });
    $('#ttable').innerHTML = `<thead><tr><th>状态</th><th>类型</th><th>方式</th><th>网址</th><th>结果</th><th>时间</th><th></th></tr></thead><tbody>${rows.map((t) => `
      <tr><td><span class="st ${esc(t.state)}">${L.state[t.state] || esc(t.state)}</span></td><td>${L.purpose[t.purpose] || esc(t.purpose)}</td>
      <td class="small">${t.executor === 'browser' ? '浏览器' : '直连'}</td>
      <td class="small" style="max-width:420px;overflow-wrap:anywhere"><a href="${esc(safeUrl(t.url))}" target="_blank" rel="noopener">${esc(t.url.slice(0, 140))}</a></td>
      <td class="small">${esc(t.result_summary || t.error || t.status_detail || '')}</td><td class="small num">${fmtDate(t.finished_at || t.started_at || t.created_at)}</td>
      <td>${['pending', 'waiting_user', 'running'].includes(t.state) ? `<button class="btn quiet" data-skip="${t.id}">跳过</button>` : ''}</td></tr>`).join('')}</tbody>`;
    $$('#ttable [data-skip]').forEach((bt) => bt.onclick = async () => { await act(() => post(`/api/tasks/${bt.dataset.skip}/skip`), '已跳过'); load(); });
    $('#tlog').innerHTML = logs.map((l) => `<div class="lv-${esc(l.level)}"><span class="muted num">${fmtDate(l.ts)}</span><span>${esc(l.message)}</span></div>`).join('');
  };
  $('#tPause').onclick = async () => { await act(() => post('/api/pause', { paused: !(S.ov && S.ov.bridge.paused) })); await poll(); load(); };
  $('#tRetry').onclick = async () => { const r = await act(() => post('/api/tasks/retry_failed')); if (r) toast(`重试 ${r.retried} 个`); load(); };
  $('#tCancel').onclick = async () => { if (!confirm('取消所有排队中的任务？')) return; const r = await act(() => post('/api/tasks/cancel_pending')); if (r) toast(`取消 ${r.cancelled} 个`); load(); };
  $('#tClear').onclick = async () => { const r = await act(() => post('/api/tasks/clear_finished')); if (r) toast(`清理 ${r.deleted} 个`); load(); };
  load();
  S.timers.push(setInterval(load, 5000));
}

// ================================================================ 设置
function viewSettings(v) {
  v.innerHTML = '<div class="muted">加载中…</div>';
  api('/api/config').then((c) => { S.cfg = c; paintSettings(v); });
}

function paintSettings(v) {
  const c = S.cfg;
  const kw = Object.entries(c.profile.keywords || {}).map(([k, w]) => `${k}: ${w}`).join('\n');
  const groups = Object.entries(c.topics.groups).map(([k, g]) => `
    <div class="g ${g.positive ? '' : 'neg'}"><div class="btn-row" style="justify-content:space-between"><b>${esc(g.label)}</b>
      <label class="small">${g.positive ? '加分' : '减分'}权重 <input type="number" step="0.5" min="0" data-gw="${k}" value="${g.weight}" style="width:64px"></label></div>
      <textarea data-gt="${k}">${esc(g.terms.join('\n'))}</textarea></div>`).join('');
  const regions = Object.entries(L.region).filter(([k]) => k !== 'unknown');
  v.innerHTML = `<div class="page-head"><div><h1>设置</h1><p>修改后点底部“保存”。改了关键词想让已有岗位重新分类，点“按新规则重新分类”。</p></div></div>
  <div class="panel pad">
    <div class="form-sec"><h3>我的研究画像</h3><p>决定岗位的“与我匹配”和 PI 的“研究重合”。每行一个词，冒号后是权重；结尾 * 表示词干匹配。</p>
      <div class="fgrid"><label>研究关键词<textarea id="sKw" rows="10">${esc(kw)}</textarea></label>
      <label>个人简介（套磁要点与邮件草稿使用）<textarea id="sBio" rows="10">${esc(c.profile.bio)}</textarea></label></div>
      <div class="btn-row" style="margin-top:8px"><span class="small muted">偏好地区</span>${regions.map(([k, x]) => `<label class="check small"><input type="checkbox" class="sPref" value="${k}" ${c.profile.prefer_regions.includes(k) ? 'checked' : ''}> ${x}</label>`).join('')}
      <label class="check small"><input type="checkbox" id="sMeteo" ${c.profile.avoid_meteorology_groups ? 'checked' : ''}> 避开气象主导的课题组</label></div></div>
    <hr class="sep">
    <div class="form-sec"><h3>采集范围</h3>
      <div class="btn-row"><span class="small muted">院校扫描地区</span>${regions.map(([k, x]) => `<label class="check small"><input type="checkbox" class="sReg" value="${k}" ${c.scope.regions.includes(k) ? 'checked' : ''}> ${x}</label>`).join('')}</div>
      <div class="fgrid" style="margin-top:8px">
        <label>只扫描 QS 前<input type="number" id="sQs" value="${c.scope.max_qs}" min="10" max="1000"></label>
        <label>每次院校扫描轮转多少所<input type="number" id="sPer" value="${c.search.institutions_per_run}" min="5" max="300"></label>
        <label>搜索引擎<select id="sEng"><option value="google">Google</option><option value="bing">Bing</option><option value="duckduckgo">DuckDuckGo</option></select></label>
        <label>搜索时间范围<select id="sTf"><option value="">不限</option><option value="w">近一周</option><option value="m">近一月</option><option value="m3">近三月</option><option value="m6">近半年</option><option value="y">近一年</option></select></label>
        <label class="check"><input type="checkbox" id="sDisc" ${c.scope.include_discipline_strong ? 'checked' : ''}> 包含 QS200 外的水文强校</label>
        <label class="check"><input type="checkbox" id="sInst" ${c.scope.include_institutes ? 'checked' : ''}> 包含研究所</label>
      </div>
      <div class="fgrid" style="margin-top:8px">
        <label>招聘网站关键词（每行一个）<textarea id="sBk" rows="5">${esc(c.boards.keywords.join('\n'))}</textarea></label>
        <label>搜索：职位词（OR 连接）<textarea id="sPt" rows="5">${esc(c.search.position_terms.join('\n'))}</textarea></label>
        <label>搜索：主题词（OR 连接）<textarea id="sTt" rows="5">${esc(c.search.topic_terms.join('\n'))}</textarea></label>
        <label>领英搜索（每行：关键词 | 地点）<textarea id="sLi" rows="5">${esc(c.linkedin.queries.map((q) => q.keywords + ' | ' + q.location).join('\n'))}</textarea></label>
      </div></div>
    <hr class="sep">
    <div class="form-sec"><h3>主题分类（排除化学、地质）</h3><p>标题命中“减分”组且没有水文词的岗位会被排除；正文以减分组为主也会被排除。每行一个词，“词|0.5”表示该词权重减半。</p>
      <div class="groups">${groups}</div>
      <button class="btn" id="sRecl" style="margin-top:10px">按新规则重新分类（先保存）</button></div>
    <hr class="sep">
    <div class="form-sec"><h3>速度与验证码</h3>
      <div class="fgrid">
        <label>谷歌搜索间隔（秒，最少-最多）<input type="text" id="sGd" value="${c.rate.google_delay.join('-')}"></label>
        <label>谷歌每小时最多<input type="number" id="sGmax" value="${c.rate.google_max_per_hour}"></label>
        <label>普通网站间隔（秒）<input type="text" id="sDd" value="${c.rate.default_delay.join('-')}"></label>
        <label>领英间隔（秒）<input type="text" id="sLd" value="${c.rate.linkedin_delay.join('-')}"></label>
        <label>同时打开的工作标签页<input type="number" id="sConc" min="1" max="3" value="${c.rate.browser_concurrency}"></label>
        <label>等你过验证的最长时间（秒）<input type="number" id="sCap" value="${c.rate.captcha_timeout_s}"></label>
        <label>抓取方式<select id="sMode"><option value="auto">自动（能直连就直连，快）</option><option value="browser">全部用 Chrome</option></select></label>
        <label>已抓页面多少天内不重复抓<input type="number" id="sRef" value="${c.rate.refetch_days}"></label>
      </div></div>
    <hr class="sep">
    <div class="form-sec"><h3>PI 画像</h3><p>OpenAlex 免费使用；填写邮箱可进入其礼貌通道。若提示额度不足，可去 openalex.org 申请免费 API key。</p>
      <div class="fgrid"><label>OpenAlex 联系邮箱<input type="text" id="sMail" value="${esc(c.enrich.openalex_mailto)}"></label>
      <label>OpenAlex API key（可选）<input type="text" id="sKey" value="${esc(c.enrich.openalex_api_key)}"></label>
      <label class="check"><input type="checkbox" id="sAuto" ${c.enrich.auto ? 'checked' : ''}> 自动为新识别的 PI 画像</label>
      <label class="check"><input type="checkbox" id="sHome" ${c.enrich.homepage_search ? 'checked' : ''}> 用搜索引擎找 PI 主页</label></div></div>
    <hr class="sep">
    <div class="form-sec"><h3>大模型</h3><p>便携版默认在本机生成岗位摘要和套磁邮件草稿。在 <a href="/linkhub">LinkHub 的目录与端口</a> 中管理本机模型。启用并填写下方接口后优先使用自定义服务。使用云端接口时，相关内容会发给该服务。</p>
      <div class="fgrid"><label class="check"><input type="checkbox" id="sLlm" ${c.llm.enabled ? 'checked' : ''}> 启用自定义接口</label>
      <label>预设<select id="sPre"><option value="">选择后自动填写</option><option value="deepseek">DeepSeek</option><option value="qwen">通义千问</option><option value="kimi">Kimi</option><option value="zhipu">智谱</option><option value="ollama">本地 Ollama</option></select></label>
      <label>接口地址<input type="text" id="sUrl" value="${esc(c.llm.base_url)}"></label><label>模型名<input type="text" id="sModel" value="${esc(c.llm.model)}"></label>
      <label>API key<input type="text" id="sApi" value="${esc(c.llm.api_key)}"></label>
      <label class="check"><input type="checkbox" id="sSum" ${c.llm.use_for_summary ? 'checked' : ''}> 新岗位自动生成中文摘要</label></div>
      <button class="btn" id="sTest" style="margin-top:8px">测试连接</button></div>
    <hr class="sep">
    <div class="form-sec"><h3>定时采集</h3>
      <div class="fgrid"><label class="check"><input type="checkbox" id="sSch" ${c.schedule.enabled ? 'checked' : ''}> 每天自动采集</label>
      <label>时间<input type="text" id="sTime" value="${esc(c.schedule.time)}" placeholder="21:00"></label></div>
      <div class="btn-row" style="margin-top:6px">${Object.entries(L.camp).filter(([k]) => !['full', 'search', 'refresh'].includes(k)).map(([k, x]) => `<label class="check small"><input type="checkbox" class="sKind" value="${k}" ${c.schedule.kinds.includes(k) ? 'checked' : ''}> ${x}</label>`).join('')}</div></div>
    <hr class="sep">
    <div class="form-sec"><h3>导出与备份</h3><div class="btn-row">
      <a class="btn" href="/api/export/jobs.csv" download>岗位表格（Excel 可打开）</a><a class="btn" href="/api/export/pis.csv" download>PI 表格</a>
      <a class="btn" href="/api/export/report.md" download>Markdown 报告</a><a class="btn" href="/api/export/deadlines.ics" download>截止日期日历（星标/感兴趣）</a>
      <a class="btn" href="/api/export/backup.json" download>完整备份</a></div></div>
    <div class="savebar btn-row"><button class="btn primary" id="sSave">保存</button><button class="btn" id="sReset">恢复默认设置</button><button class="btn quiet danger" id="sQuit">退出程序</button></div>
  </div>`;
  $('#sEng').value = c.search.engine;
  $('#sTf').value = c.search.time_filter;
  $('#sMode').value = c.fetch.mode;
  $('#sPre').onchange = async (e) => {
    const p = await api('/api/llm/presets');
    const x = p[e.target.value];
    if (x) { $('#sUrl').value = x.base_url; $('#sModel').value = x.model; }
  };
  const lines = (id) => $(id).value.split('\n').map((s) => s.trim()).filter(Boolean);
  const range = (id, d) => { const p = $(id).value.split(/[-~,，\s]+/).map(Number).filter((n) => !isNaN(n) && n >= 0); return p.length ? [p[0], p[p.length - 1]] : d; };
  const collect = () => {
    const n = JSON.parse(JSON.stringify(c));
    n.profile.keywords = {};
    lines('#sKw').forEach((l) => { const m = l.match(/^(.+?)\s*[:：]\s*([\d.]+)\s*$/); if (m) n.profile.keywords[m[1].trim()] = +m[2]; else n.profile.keywords[l] = 1; });
    n.profile.bio = $('#sBio').value.trim();
    n.profile.prefer_regions = $$('.sPref:checked').map((x) => x.value);
    n.profile.avoid_meteorology_groups = $('#sMeteo').checked;
    n.scope.regions = $$('.sReg:checked').map((x) => x.value);
    n.scope.max_qs = +$('#sQs').value || 200;
    n.scope.include_discipline_strong = $('#sDisc').checked;
    n.scope.include_institutes = $('#sInst').checked;
    n.search.institutions_per_run = +$('#sPer').value || 40;
    n.search.engine = $('#sEng').value;
    n.search.time_filter = $('#sTf').value;
    n.search.position_terms = lines('#sPt');
    n.search.topic_terms = lines('#sTt');
    n.boards.keywords = lines('#sBk');
    n.linkedin.queries = lines('#sLi').map((l) => { const [k, loc] = l.split('|'); return { keywords: (k || '').trim(), location: (loc || 'Worldwide').trim() }; });
    $$('[data-gt]').forEach((t) => { n.topics.groups[t.dataset.gt].terms = t.value.split('\n').map((s) => s.trim()).filter(Boolean); });
    $$('[data-gw]').forEach((t) => { n.topics.groups[t.dataset.gw].weight = +t.value || 0; });
    n.rate.google_delay = range('#sGd', c.rate.google_delay);
    n.rate.default_delay = range('#sDd', c.rate.default_delay);
    n.rate.linkedin_delay = range('#sLd', c.rate.linkedin_delay);
    n.rate.google_max_per_hour = +$('#sGmax').value || 60;
    n.rate.browser_concurrency = Math.max(1, Math.min(3, +$('#sConc').value || 1));
    n.rate.captcha_timeout_s = +$('#sCap').value || 900;
    n.rate.refetch_days = +$('#sRef').value || 7;
    n.fetch.mode = $('#sMode').value;
    n.enrich.openalex_mailto = $('#sMail').value.trim();
    n.enrich.openalex_api_key = $('#sKey').value.trim();
    n.enrich.auto = $('#sAuto').checked;
    n.enrich.homepage_search = $('#sHome').checked;
    n.llm.enabled = $('#sLlm').checked;
    n.llm.base_url = $('#sUrl').value.trim();
    n.llm.model = $('#sModel').value.trim();
    n.llm.api_key = $('#sApi').value.trim();
    n.llm.use_for_summary = $('#sSum').checked;
    n.schedule.enabled = $('#sSch').checked;
    n.schedule.time = /^\d{1,2}:\d{2}$/.test($('#sTime').value.trim()) ? $('#sTime').value.trim() : '21:00';
    n.schedule.kinds = $$('.sKind:checked').map((x) => x.value);
    return n;
  };
  $('#sSave').onclick = async () => { const r = await act(() => post('/api/config', collect()), '设置已保存'); if (r) S.cfg = r; };
  $('#sRecl').onclick = () => act(() => post('/api/reclassify'), '已开始重新分类，完成后会写入日志');
  $('#sTest').onclick = async () => { await act(() => post('/api/config', collect())); const r = await act(() => post('/api/llm/test')); if (r) toast(r.ok ? '连接成功：' + r.reply : '失败：' + r.error); };
  $('#sReset').onclick = async () => { if (!confirm('恢复全部默认设置？')) return; S.cfg = await act(() => post('/api/config/reset'), '已恢复默认'); paintSettings(v); };
  $('#sQuit').onclick = async () => { if (!confirm('退出 JobFinder？正在进行的任务会在下次启动后继续。')) return; await post('/api/shutdown').catch(() => null); document.body.innerHTML = '<div class="empty"><b>已退出</b>需要时重新运行“启动.bat”。</div>'; };
}

// ================================================================ 启动
startFinder().catch(e => { toast(e.message); route(); });
poll();
setInterval(poll, 4000);
