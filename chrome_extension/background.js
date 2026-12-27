/* JobFinder Bridge —— 在你自己的 Chrome 里执行本机 JobFinder 下发的抓取任务。
 *
 * 流程：长轮询 127.0.0.1 领取任务 → 在专用“工作窗口”的标签页里打开 → 等页面渲染 →
 *       检测验证码/登录墙（有则把窗口切到前台等你处理）→ 抽取页面内容 → 回传。
 * 只与 settings.server（默认 http://127.0.0.1:8766）通信，不收集其他数据。
 */
const VERSION = chrome.runtime.getManifest().version;
const DEFAULTS = { server: 'http://127.0.0.1:8766', enabled: true };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let loopActive = false;
let active = new Map();          // taskId -> promise
let lastHello = null;
let clientId = null;
let status = { connected: false, current: null, lastError: '', done: 0, waitingUser: null };

async function settings() {
  const s = await chrome.storage.local.get(['server', 'enabled', 'clientId']);
  if (!s.clientId) {
    s.clientId = 'ext-' + Math.random().toString(36).slice(2, 10);
    await chrome.storage.local.set({ clientId: s.clientId });
  }
  clientId = s.clientId;
  return { server: (s.server || DEFAULTS.server).replace(/\/+$/, ''), enabled: s.enabled !== false, clientId };
}

async function api(path, body, timeoutMs = 30000) {
  const st = await settings();
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const r = await fetch(st.server + path, {
      method: 'POST', signal: ctrl.signal,
      headers: { 'Content-Type': 'application/json', 'X-PF': '1' },
      body: JSON.stringify({ client_id: st.clientId, ...(body || {}) }),
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return await r.json();
  } finally {
    clearTimeout(t);
  }
}

function setBadge(text, color) {
  chrome.action.setBadgeText({ text: text || '' });
  if (color) chrome.action.setBadgeBackgroundColor({ color });
}

// ------------------------------------------------------------ 工作窗口
async function workerTab(slot) {
  let s = (await chrome.storage.session.get('pf')).pf || {};
  if (s.winId) {
    try { await chrome.windows.get(s.winId); } catch (e) { s = {}; }
  }
  if (!s.winId) {
    const w = await chrome.windows.create({ url: 'about:blank', focused: false, type: 'normal', width: 1280, height: 900 });
    s = { winId: w.id, tabs: { 0: w.tabs[0].id } };
  }
  s.tabs = s.tabs || {};
  let tid = s.tabs[slot];
  if (tid) {
    try {
      const t = await chrome.tabs.get(tid);
      if (t.windowId !== s.winId) tid = null;
    } catch (e) { tid = null; }
  }
  if (!tid) {
    const t = await chrome.tabs.create({ windowId: s.winId, url: 'about:blank', active: false });
    tid = t.id;
    s.tabs[slot] = tid;
  }
  await chrome.storage.session.set({ pf: s });
  return { tabId: tid, winId: s.winId };
}

function waitComplete(tabId, timeoutMs) {
  return new Promise((resolve) => {
    let done = false, sawLoading = false;
    const timer = setTimeout(() => finish('timeout'), timeoutMs);
    function finish(r) {
      if (done) return;
      done = true;
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(onUpd);
      resolve(r);
    }
    function onUpd(id, info) {
      if (id !== tabId) return;
      if (info.status === 'loading') sawLoading = true;
      if (info.status === 'complete' && sawLoading) finish('complete');
    }
    chrome.tabs.onUpdated.addListener(onUpd);
  });
}

async function navigate(tabId, url, timeoutMs) {
  const p = waitComplete(tabId, timeoutMs);
  await chrome.tabs.update(tabId, { url });
  return p;
}

async function exec(tabId, func, args = []) {
  const res = await chrome.scripting.executeScript({ target: { tabId }, func, args, world: 'ISOLATED' });
  return res && res[0] ? res[0].result : null;
}

// ------------------------------------------------------------ 页面内函数（注入执行，必须自包含）
function pfDetect() {
  const url = location.href;
  const title = (document.title || '').toLowerCase();
  const body = document.body ? (document.body.innerText || '') : '';
  const low = body.slice(0, 4000).toLowerCase();
  const short = body.length < 2500;
  const has = (sel) => !!document.querySelector(sel);
  let captcha = false, login = false, reason = '';
  if (/\/sorry\//.test(url) || has('form#captcha-form') || (low.includes('unusual traffic') && short)) {
    captcha = true; reason = 'Google 人机验证';
  } else if (title.includes('just a moment') || has('#challenge-running') || has('#challenge-form') ||
             (has('iframe[src*="challenges.cloudflare.com"]') && short)) {
    captcha = true; reason = 'Cloudflare 验证';
  } else if ((has('iframe[src*="recaptcha"]') || has('iframe[src*="hcaptcha"]') || has('.g-recaptcha') || has('.h-captcha')) && short) {
    captcha = true; reason = '验证码';
  } else if (short && /(verify you are human|are you a robot|press & hold|pardon our interruption|bots use duckduckgo)/.test(low)) {
    captcha = true; reason = '人机验证';
  }
  if (!captcha && /^https:\/\/consent\.(google|youtube)\./.test(url)) {
    captcha = true; reason = 'Google 隐私同意页（点“全部接受/拒绝”即可）';
  }
  if (!captcha && /linkedin\.com\/(authwall|checkpoint|uas\/login|login)/.test(url)) {
    login = true; reason = 'LinkedIn 需要登录';
  }
  return { captcha, login, reason, url, len: body.length };
}

async function pfSettle(maxMs) {
  const t0 = Date.now();
  let last = -1, stable = 0;
  while (Date.now() - t0 < maxMs) {
    const n = document.body ? document.body.innerText.length : 0;
    if (n === last && n > 200) { stable += 1; if (stable >= 2) break; } else { stable = 0; }
    last = n;
    await new Promise((r) => setTimeout(r, 500));
  }
  return last;
}

async function pfScroll(times) {
  for (let i = 0; i < times; i++) {
    window.scrollTo(0, document.body.scrollHeight);
    document.querySelectorAll('*').forEach((el) => {
      try {
        const cs = getComputedStyle(el);
        if (/(auto|scroll)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 50 && el.clientHeight > 200) {
          el.scrollTop = el.scrollHeight;
        }
      } catch (e) { /* ignore */ }
    });
    await new Promise((r) => setTimeout(r, 900));
  }
  window.scrollTo(0, 0);
  return true;
}

function pfExtract(opts) {
  const clip = (s, n) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const out = { url: location.href, final_url: location.href, title: document.title || '', lang: document.documentElement.lang || '' };
  out.jsonld = Array.from(document.querySelectorAll('script[type="application/ld+json"]')).slice(0, 25).map((s) => s.textContent || '');
  out.meta = {};
  document.querySelectorAll('meta[name],meta[property]').forEach((m) => {
    const k = (m.getAttribute('property') || m.getAttribute('name') || '').toLowerCase();
    const v = m.getAttribute('content');
    if (k && v && Object.keys(out.meta).length < 80) out.meta[k] = v.slice(0, 1000);
  });
  out.text = (document.body ? document.body.innerText : '').slice(0, opts.max_text || 400000);
  const cardRe = /(card|result|item|job|vacanc|posting|listing|row|entry|teaser|offer|position)/i;
  const ctxTags = new Set(['LI', 'ARTICLE', 'TR', 'SECTION', 'DD']);
  const links = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    if (links.length >= 3000) break;
    const href = a.href;
    if (!href || href.startsWith('javascript:')) continue;
    const text = clip(a.innerText || a.textContent || a.getAttribute('aria-label') || a.title || '', 300);
    const key = href + '|' + text;
    if (seen.has(key)) continue;
    seen.add(key);
    let el = a, best = '';
    for (let i = 0; i < 6; i++) {
      el = el.parentElement;
      if (!el || el === document.body) break;
      const t = clip(el.textContent, 1000);
      if (t.length > 900) break;
      if (t.length >= text.length + 15) {
        best = t;
        if (ctxTags.has(el.tagName) || cardRe.test((el.className && el.className.toString()) || '') || cardRe.test(el.id || '')) break;
      }
    }
    links.push({ href, text, ctx: best.slice(0, 600) });
  }
  out.links = links;
  if (opts.capture_html !== false) {
    out.html = document.documentElement.outerHTML.slice(0, opts.max_html || 2500000);
  }
  return out;
}

// ------------------------------------------------------------ 执行任务
async function waitUser(task, tabId, winId, det) {
  const kind = det.login ? 'login' : 'captcha';
  status.waitingUser = { task: task.id, reason: det.reason, url: det.url };
  setBadge('!', '#d97706');
  try { await api('/api/bridge/status', { task_id: task.id, state: kind, detail: det.reason, url: det.url }); } catch (e) { /* ignore */ }
  try {
    await chrome.windows.update(winId, { focused: true, drawAttention: true, state: 'normal' });
    await chrome.tabs.update(tabId, { active: true });
    chrome.notifications.create('pf-captcha-' + task.id, {
      type: 'basic', iconUrl: 'icons/icon128.png', title: 'JobFinder 需要你处理',
      message: (det.reason || '人机验证') + '：请在弹出的窗口里完成，完成后会自动继续。', priority: 2,
    });
  } catch (e) { /* ignore */ }
  const deadline = Date.now() + (task.options.captcha_timeout_s || 900) * 1000;
  while (Date.now() < deadline) {
    await sleep(2500);
    let ctl = 'continue';
    try { ctl = (await api('/api/bridge/status', { task_id: task.id, state: kind, detail: det.reason })).control; } catch (e) { /* ignore */ }
    if (ctl === 'skip' || ctl === 'abort') return 'skip';
    let tab;
    try { tab = await chrome.tabs.get(tabId); } catch (e) { return 'closed'; }
    if (tab.status !== 'complete') continue;
    let d2;
    try { d2 = await exec(tabId, pfDetect); } catch (e) { continue; }
    if (d2 && !d2.captcha && !d2.login) {
      // 登录后常跳到首页，或验证后停在别处：回到目标页
      if (kind === 'login' || (!['serp','work_serp'].includes(task.purpose) && !sameHost(tab.url, task.url))) {
        await navigate(tabId, task.url, (task.options.timeout_s || 45) * 1000);
        await sleep(task.options.settle_ms || 2000);
        const d3 = await exec(tabId, pfDetect);
        if (d3 && (d3.captcha || d3.login)) continue;
      }
      try { await api('/api/bridge/status', { task_id: task.id, state: 'resumed', detail: '已通过验证' }); } catch (e) { /* ignore */ }
      chrome.notifications.clear('pf-captcha-' + task.id);
      return 'ok';
    }
  }
  return 'timeout';
}

function sameHost(a, b) {
  try { return new URL(a).hostname.replace(/^www\./, '') === new URL(b).hostname.replace(/^www\./, ''); } catch (e) { return false; }
}

async function runFetchTask(task) {
  const o = task.options || {};
  const r = await fetch(task.url, { headers: { Accept: o.accept || '*/*' }, credentials: 'include' });
  const ct = r.headers.get('content-type') || '';
  const res = { ok: r.ok, status: r.status, final_url: r.url, content_type: ct };
  if (/pdf/i.test(ct) || /\.pdf($|\?)/i.test(task.url)) {
    const buf = new Uint8Array(await r.arrayBuffer());
    let bin = '';
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    res.bytes_b64 = btoa(bin);
  } else {
    res.text = (await r.text()).slice(0, 4000000);
  }
  if (!r.ok) res.error = 'HTTP ' + r.status;
  return res;
}

async function runPageTask(task, slot) {
  const o = task.options || {};
  if (/\.pdf($|\?)/i.test(task.url)) return runFetchTask(task);
  const { tabId, winId } = await workerTab(slot);
  const nav = await navigate(tabId, task.url, (o.timeout_s || 45) * 1000);
  await sleep(o.settle_ms || 2000);
  let det = await exec(tabId, pfDetect).catch(() => null);
  if (!det) {
    const tab = await chrome.tabs.get(tabId);
    if ((tab.url || '').startsWith('chrome-error') || nav === 'timeout') {
      return { ok: false, error: nav === 'timeout' ? '页面加载超时' : '页面打不开（网络错误）' };
    }
    return { ok: false, error: '无法读取页面（可能是 PDF 或浏览器内部页）' };
  }
  if (det.captcha || det.login) {
    const r = await waitUser(task, tabId, winId, det);
    status.waitingUser = null;
    setBadge('', null);
    if (r !== 'ok') return { ok: false, error: r === 'skip' ? 'skipped_by_user' : (r === 'closed' ? '工作标签页被关闭' : '等待验证超时'), blockers: { captcha: true } };
  }
  await exec(tabId, pfSettle, [6000]).catch(() => null);
  if (o.scroll) await exec(tabId, pfScroll, [o.scroll]).catch(() => null);
  const data = await exec(tabId, pfExtract, [{ capture_html: o.capture_html !== false }]);
  if (!data) return { ok: false, error: '抽取失败' };
  data.ok = true;
  data.executor = 'browser';
  data.status = 200;
  return data;
}

async function runTask(task, slot) {
  status.current = { id: task.id, url: task.url, purpose: task.purpose, slot };
  setBadge('…', '#2563eb');
  let result;
  try {
    result = task.kind === 'fetch' ? await runFetchTask(task) : await runPageTask(task, slot);
  } catch (e) {
    result = { ok: false, error: String(e && e.message ? e.message : e).slice(0, 300) };
  }
  try {
    await api('/api/bridge/result', { task_id: task.id, ...result }, 60000);
  } catch (e) {
    status.lastError = '回传失败：' + e;
  }
  status.done += 1;
  status.current = null;
  setBadge('', null);
}

async function mainLoop() {
  if (loopActive) return;
  loopActive = true;
  try {
    while (true) {
      const st = await settings();
      if (!st.enabled) { status.connected = false; setBadge('停', '#6b7280'); break; }
      let conc = 1;
      try {
        lastHello = await api('/api/bridge/hello', { version: VERSION, ua: navigator.userAgent, state: active.size ? 'busy' : 'idle' }, 8000);
        conc = Math.max(1, Math.min(3, (lastHello.config || {}).concurrency || 1));
        status.connected = true;
        status.lastError = '';
        if (!active.size && !status.waitingUser) setBadge('', null);
      } catch (e) {
        status.connected = false;
        status.lastError = '连不上本机服务（' + st.server + '），请先启动 JobFinder';
        setBadge('off', '#9ca3af');
        await sleep(5000);
        continue;
      }
      if (active.size >= conc) {
        await Promise.race(Array.from(active.values()));
        continue;
      }
      let r;
      try {
        r = await api('/api/bridge/next', { wait: 20, state: active.size ? 'busy' : 'idle' }, 28000);
      } catch (e) {
        await sleep(2000);
        continue;
      }
      if (r && r.task) {
        const used = new Set(Array.from(active.keys()).map((k) => k.split(':')[1]));
        let slot = 0;
        while (used.has(String(slot))) slot++;
        const key = r.task.id + ':' + slot;
        const p = runTask(r.task, slot).finally(() => active.delete(key));
        active.set(key, p);
      }
    }
  } finally {
    loopActive = false;
  }
}

// ------------------------------------------------------------ 手动收录当前页
async function captureActiveTab(tab) {
  const t = tab || (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
  if (!t || !/^https?:/.test(t.url || '')) return { ok: false, error: '当前页面不能收录' };
  const data = await exec(t.id, pfExtract, [{ capture_html: true }]);
  if (!data) return { ok: false, error: '读取页面失败' };
  data.executor = 'browser';
  data.status = 200;
  const st = await settings();
  const r = await fetch(st.server + '/api/bridge/manual', {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-PF': '1' }, body: JSON.stringify({ page: data }),
  });
  if (!r.ok) return { ok: false, error: 'HTTP ' + r.status };
  return await r.json();
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    if (msg.type === 'status') {
      const st = await settings();
      sendResponse({ ...status, server: st.server, enabled: st.enabled, active: active.size, version: VERSION });
    } else if (msg.type === 'toggle') {
      await chrome.storage.local.set({ enabled: !!msg.enabled });
      if (msg.enabled) mainLoop();
      sendResponse({ ok: true });
    } else if (msg.type === 'setServer') {
      await chrome.storage.local.set({ server: msg.server });
      sendResponse({ ok: true });
      mainLoop();
    } else if (msg.type === 'capture') {
      try { sendResponse(await captureActiveTab()); } catch (e) { sendResponse({ ok: false, error: String(e) }); }
    } else if (msg.type === 'showWorker') {
      const s = (await chrome.storage.session.get('pf')).pf || {};
      if (s.winId) { try { await chrome.windows.update(s.winId, { focused: true, state: 'normal' }); } catch (e) { /* ignore */ } }
      sendResponse({ ok: !!s.winId });
    }
  })();
  return true;
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId === 'pf-capture') {
    const r = await captureActiveTab(tab).catch((e) => ({ ok: false, error: String(e) }));
    chrome.notifications.create({
      type: 'basic', iconUrl: 'icons/icon128.png', title: 'JobFinder',
      message: r.ok ? `已收录：${(r.title || '').slice(0, 60)}${r.people && r.people.length ? '｜PI：' + r.people.join('、') : ''}` : ('收录失败：' + r.error),
    });
  }
});

function setup() {
  chrome.alarms.create('pf-keepalive', { periodInMinutes: 0.5 });
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: 'pf-capture', title: 'JobFinder：收录此招聘页', contexts: ['page'] });
  });
  mainLoop();
}

chrome.runtime.onInstalled.addListener(setup);
chrome.runtime.onStartup.addListener(setup);
chrome.alarms.onAlarm.addListener((a) => { if (a.name === 'pf-keepalive') mainLoop(); });
chrome.windows.onRemoved.addListener(async (wid) => {
  const s = (await chrome.storage.session.get('pf')).pf || {};
  if (s.winId === wid) await chrome.storage.session.set({ pf: {} });
});
mainLoop();
