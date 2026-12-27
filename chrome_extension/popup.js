const $ = (id) => document.getElementById(id);
const send = (msg) => new Promise((res) => chrome.runtime.sendMessage(msg, res));

async function refresh() {
  const s = await send({ type: 'status' });
  if (!s) return;
  $('ver').textContent = 'v' + s.version;
  $('enabled').checked = s.enabled;
  $('server').value = s.server;
  $('dot').className = 'dot ' + (s.connected ? (s.waitingUser ? 'warn' : 'ok') : '');
  $('conn').textContent = s.connected ? (s.active ? `已连接 · 正在执行 ${s.active} 个任务` : '已连接 · 空闲') : '未连接本机服务';
  $('current').textContent = s.current ? `当前：${s.current.purpose} · ${s.current.url.slice(0, 90)}` : `本次已完成 ${s.done} 个任务`;
  $('waiting').innerHTML = s.waitingUser
    ? `<div class="alert">需要你处理：${s.waitingUser.reason || '人机验证'}。请切到“工作窗口”完成验证，完成后自动继续。</div>` : '';
  $('err').textContent = s.lastError || '';
}

$('enabled').onchange = async (e) => { await send({ type: 'toggle', enabled: e.target.checked }); refresh(); };
$('save').onclick = async () => { await send({ type: 'setServer', server: $('server').value.trim() }); refresh(); };
$('open').onclick = async () => { const s = await send({ type: 'status' }); chrome.tabs.create({ url: s.server }); };
$('worker').onclick = () => send({ type: 'showWorker' });
$('capture').onclick = async () => {
  $('result').textContent = '读取中…';
  const r = await send({ type: 'capture' });
  if (r && r.ok) {
    const rel = { core: '核心', related: '相关', edge: '边缘', excluded: '已排除' }[r.relevance] || r.relevance;
    $('result').textContent = `已收录 #${r.job_id}：${r.title} · ${rel}` + (r.people && r.people.length ? ` · 识别到：${r.people.join('、')}` : '');
  } else {
    $('result').textContent = '失败：' + (r ? r.error : '无响应');
  }
};
refresh();
setInterval(refresh, 1500);
