"""The local control panel. All resources are inline and all API calls stay on this origin."""


def render_index_html() -> str:
    """Return the same offline document for every session, without embedding credentials."""
    return _PAGE


_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'self'">
<title>Maa-Agent · 本地控制台</title>
<style>
:root{color-scheme:dark;--bg:#0c121a;--panel:#151f2b;--line:#344559;--ink:#edf5ff;--soft:#adbed2;
 --sky:#6cd9ff;--ok:#78e4be;--warn:#ffd07b;--red:#ff7983;--mono:Consolas,monospace}
*{box-sizing:border-box;min-width:0}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 "Segoe UI","Microsoft YaHei",system-ui,sans-serif;overflow-wrap:anywhere}
h1,h2,h3,p,pre,dl,dd{margin:0}
h1{font-size:21px;letter-spacing:-.6px}
h2{font-size:17px}h3{font-size:15px}
small,.hint,dt{font-size:13px;color:var(--soft)}
button,input,select,textarea{border:1px solid #455970;border-radius:4px;background:#0e1721;color:inherit;font:inherit;padding:6px 10px;max-width:100%}
input:not([type=checkbox]),textarea{width:100%}
input::placeholder,textarea::placeholder{color:#90a4bc}
input[type=checkbox]{margin:0;accent-color:var(--sky);width:16px;height:16px}
label{display:flex;align-items:center;gap:7px;color:var(--soft)}
.field{display:grid;gap:4px;flex:1 1 95px}
button,summary,select,label:has(input[type=checkbox]){cursor:pointer}
button{background:#203145;font-weight:600}
button:hover:not(:disabled),select:hover{border-color:var(--sky);color:var(--sky)}
button:disabled,[aria-busy=true]{opacity:.65;cursor:wait}
:focus-visible{outline:3px solid var(--sky);outline-offset:3px}
.primary,.primary:hover:not(:disabled){background:var(--sky);border-color:var(--sky);color:#062332}
.primary:hover:not(:disabled){background:#a9ecff}
.danger{border-color:#a74f5b;color:var(--red);background:#351d29}
.danger:hover:not(:disabled),#stop.live{background:var(--red);border-color:var(--red);color:#2b0a11}
#stop{min-width:112px;padding:8px 15px;white-space:nowrap}
#stop::before{content:"";display:inline-block;width:10px;height:10px;background:currentColor;margin-right:8px}
.row,.between,.brand,.identity{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.between{justify-content:space-between}
.stack{display:grid;gap:13px;align-content:start}
header{background:#101a26;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:3}
.bar,main{max-width:1740px;margin:auto;padding:16px clamp(12px,2.2vw,38px)}
.brand{gap:8px}
.identity{margin-left:auto}
#custom{width:130px}
#account{max-width:160px}
.pill{display:inline-flex;align-items:center;gap:7px;font-size:12px;padding:3px 9px;border-radius:20px;
 border:1px solid var(--line);color:var(--soft);background:#101a26}
#doctor{padding:6px 11px}
#doctor::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.good{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--red)}
main{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(425px,1fr);gap:20px;align-items:start;padding-top:22px}
.panel,dialog{background:var(--panel);border:1px solid var(--line);border-radius:6px;color:inherit}
.panel{padding:16px}
#monitor{border-top:2px solid var(--sky)}
#screen{position:relative;aspect-ratio:16/9;display:grid;place-items:center;background:#070c12;
 background-image:linear-gradient(#23314355 1px,transparent 1px),linear-gradient(90deg,#23314355 1px,transparent 1px);
 background-size:6.25% 11.111%;border:1px solid var(--line);color:var(--soft)}
#screen::before,#screen::after{content:"";position:absolute;width:17px;height:17px;border:2px solid var(--sky)}
#screen::before{top:-1px;left:-1px;border-right:0;border-bottom:0}
#screen::after{bottom:-1px;right:-1px;border-top:0;border-left:0}
#screen img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#070c12}
#screenNote{text-align:center;padding:18px}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(88px,1fr));gap:10px}
.facts div{border-left:2px solid var(--line);padding-left:10px}
dd{font-weight:600;font-size:16px}
nav{display:grid;grid-template-columns:repeat(4,1fr);background:var(--panel);border-bottom:1px solid var(--line)}
nav button{border:0;border-bottom:3px solid transparent;border-radius:0;background:none;color:var(--soft);padding:14px 3px}
nav [aria-selected=true]{color:var(--sky);border-color:var(--sky);background:#1a3042}
[role=tabpanel]{gap:12px}
summary{color:var(--sky);padding:5px 0}
details[open]>summary{margin-bottom:6px}
pre,code,textarea,.mono{font:13px/1.6 var(--mono)}
pre{white-space:pre-wrap;max-height:340px;overflow:auto;background:#0c141e;padding:12px;border-radius:4px}
textarea{display:block;resize:vertical;min-height:74px}
.run{border-left:3px solid var(--line)}
.run.active{border-left-color:var(--ok)}
.tools{gap:6px}
.tools button,.copy{font-size:13px;padding:5px 9px}
.copy{color:var(--sky);background:transparent}
#inspector{scroll-margin-top:120px;border-color:var(--sky)}
.frames{display:grid;grid-template-columns:repeat(auto-fill,minmax(128px,1fr));gap:8px}
.frames button{padding:4px;font-size:12px}
.frames img,dialog img{display:block;width:100%;height:auto}
.scroll{overflow:auto;max-height:320px}
table{width:100%;border-collapse:collapse;text-align:left;font-variant-numeric:tabular-nums}
th,td{padding:7px 10px;border-bottom:1px solid var(--line)}
th{position:sticky;top:0;color:var(--soft);background:#1d2b3c}
#transcript{max-height:55vh;overflow:auto}
.message{white-space:pre-wrap;padding:9px 12px;background:#0d1723;border-left:2px solid var(--sky)}
.message.user{background:#20354a;border-left:0;border-right:2px solid var(--soft);margin-left:8%}
.proposal,#confirmation{border-color:var(--warn)}
dialog{width:min(680px,94vw);max-height:90vh;padding:20px}
dialog::backdrop{background:#040a12cc}
#viewer:has(img){width:min(1200px,95vw)}
#notice{position:fixed;z-index:5;bottom:16px;left:50%;transform:translateX(-50%);width:max-content;max-width:94%;
 box-shadow:0 6px 30px #0008;border-color:currentColor}
#noticeText{flex:1;max-height:33vh;overflow:auto;white-space:pre-wrap}
@media(min-width:1161px) and (min-height:800px){#monitor:not(:has(details[open])){position:sticky;top:96px}}
@media(max-width:1160px){.identity{order:3;margin:0;width:100%}#stop{margin-left:auto}#inspector{scroll-margin-top:155px}}
@media(max-width:1000px){main{grid-template-columns:1fr;gap:14px}}
@media(max-width:560px){
 .bar,main{padding:10px}.bar,.identity,.brand{gap:7px}.panel{padding:12px}
 h1{font-size:18px}#stop{min-width:0;padding:7px 9px}#doctor{order:4}
 .identity{order:5}#account,#custom{max-width:105px}.facts{grid-template-columns:repeat(2,1fr)}
 nav button{font-size:13px}#inspector{scroll-margin-top:210px}
}
@media(max-height:600px){header{position:static}}
</style>
</head>
<body>
<header>
 <div class="bar row">
  <div class="brand">
   <svg width="34" height="36" viewBox="0 0 36 36" aria-hidden="true">
    <path fill="#6cd9ff" d="M18 1 35 33H25L13 10ZM1 33 11 14 15 22 9 33Z"/>
    <path fill="#edf5ff" d="M13 33 18 24 23 33Z"/>
   </svg>
   <h1>Maa-Agent</h1><span class="pill" id="version">本地</span>
  </div>
  <button class="pill" id="doctor" aria-haspopup="dialog">环境检查中</button>
  <div class="identity">
   <label>账号<select id="account" disabled><option>载入中</option></select></label>
   <input id="custom" aria-label="自定义账号" placeholder="输入档案名" hidden>
   <button id="verify">核验首页 UID</button><small id="uid" role="status"></small>
  </div>
  <button class="danger" id="stop">紧急停止</button>
 </div>
</header>
<main>
 <section id="monitor" class="panel stack" aria-label="只读画面">
  <div class="between"><h2>实时画面</h2><span class="pill good">只读观察 · 首页 UID 已自动遮罩</span></div>
  <div id="screen">
   <span id="screenNote">正在读取模拟器画面…</span>
   <img id="preview" width="1280" height="720" alt="模拟器只读截图" hidden>
  </div>
  <div class="row">
   <button class="primary" id="refresh">刷新画面</button>
   <label>自动刷新<select id="interval"><option value="0">关闭</option><option value="1500">1.5s</option><option value="3000">3s</option><option value="5000">5s</option></select></label>
   <label>区域<select id="roi"><option value="0,0,1280,720">全屏</option><option value="640,0,640,360">右上角</option><option value="0,360,640,360">左下角</option><option value="320,180,640,360">居中</option></select></label>
  </div>
  <div class="row">
   <label><input type="checkbox" id="approximate">近似去重</label>
   <label><input type="checkbox" id="full">完整 OCR</label>
   <small id="captureStatus" role="status"></small>
  </div>
  <dl class="facts" id="facts"></dl>
  <div class="between hint"><span>观察时间 <time id="observed">—</time></span><span>1280 × 720</span></div>
  <details><summary>观察详情 JSON</summary><pre id="observation">等待观察</pre></details>
 </section>
 <div class="stack">
  <nav role="tablist" aria-label="控制台">
   <button role="tab" id="tab-runs" aria-controls="runs" aria-selected="true">任务监控</button>
   <button role="tab" id="tab-actions" aria-controls="actions" aria-selected="false">快捷操作</button>
   <button role="tab" id="tab-account" aria-controls="accountPanel" aria-selected="false">账号看板</button>
   <button role="tab" id="tab-agent" aria-controls="agent" aria-selected="false">通用 Agent</button>
  </nav>
  <section id="runs" class="stack" role="tabpanel" aria-labelledby="tab-runs">
   <div class="row">
    <label><input type="checkbox" id="active">仅活跃</label><label><input type="checkbox" id="managed">仅托管</label>
    <button id="reloadRuns">刷新任务</button><small id="runCount" role="status"></small>
   </div>
   <div id="runList" class="stack"></div>
   <article class="panel stack" id="inspector" tabindex="-1" hidden>
    <div class="between"><h3 id="inspectTitle"></h3><button id="closeInspector">收起</button></div>
    <div id="inspectBody" class="stack"></div>
   </article>
  </section>
  <section id="actions" class="stack" role="tabpanel" aria-labelledby="tab-actions" hidden>
   <p class="hint">无需 Agent。执行前请核对模拟器账号与当前画面。理智药、临期药和源石用量均为 0。</p>
   <form class="panel stack" id="daily">
    <h3>日常收菜</h3>
    <div class="row"><label><input id="skip" type="checkbox">跳过基建</label>
     <label class="field">超时（秒）<input id="dailyTimeout" type="number" min="60" max="7200" value="1800" required></label></div>
    <div class="row"><button class="primary" value="preview">先预览（--dry-run）</button><button value="run">直接运行</button></div>
    <div id="dailyResult"></div>
   </form>
   <form class="panel stack" id="fight">
    <h3>代理刷本</h3>
    <div class="row">
     <label class="field">关卡代号<input id="stage" placeholder="PR-D-1" required></label>
     <label class="field">次数<input id="times" type="number" min="1" max="999" value="1" required></label>
     <label class="field">连战（0 自动）<input id="series" type="number" min="0" max="6" value="0" required></label>
     <label class="field">超时（秒）<input id="fightTimeout" type="number" min="60" max="28800" value="7200" required></label>
    </div>
    <div class="row">
     <label><input type="checkbox" id="fromStage">从当前关卡页开始</label>
     <label><input type="checkbox" id="background">后台计划任务</label>
     <button class="primary">开始刷本</button>
    </div>
   </form>
   <form class="panel stack" id="sync">
    <div class="between"><h3>同步账号</h3><span class="pill current"></span></div>
    <div class="row">
     <label><input id="catalog" type="checkbox">刷新干员目录</label>
     <label class="field">超时（秒）<input id="syncTimeout" type="number" min="60" max="7200" value="1800" required></label>
     <button>开始同步</button>
    </div>
   </form>
   <div class="panel between"><h3>游戏导航</h3><button id="home">返回首页</button></div>
   <form class="panel stack" id="search">
    <h3>搜作业</h3>
    <div class="row">
     <label class="field">关卡<input id="searchStage" required placeholder="4-3"></label>
     <label class="field">难度<select id="difficulty"><option value="standard">普通</option><option value="adverse">磨难</option></select></label>
     <label class="field">关键词<input id="keyword" placeholder="可选"></label>
    </div>
    <div class="row"><label><input id="owned" type="checkbox">仅看已有干员</label><button>搜索</button></div>
    <div class="stack" id="candidates"></div>
   </form>
   <form class="panel stack" id="planForm">
    <h3>离线养成算材料</h3>
    <label class="field">养成计划 JSON<textarea id="plan" required placeholder='{"operator":"芬","native":{"elite":1,"skill_level":7}}'></textarea></label>
    <div class="row"><button>计算材料</button><small>只读取本地档案，不执行养成。</small></div>
    <div class="stack" id="estimate"></div>
   </form>
   <article class="panel stack">
    <div class="between"><h3>本窗口任务队列</h3><button id="reloadJobs">刷新队列</button></div>
    <small id="jobStatus" role="status"></small><div id="jobs" class="stack"></div>
   </article>
  </section>
  <section id="accountPanel" role="tabpanel" aria-labelledby="tab-account" class="stack" hidden>
   <div class="between"><h2 class="current"></h2><button id="reloadAccount">刷新档案</button></div>
   <p id="binding" role="status"></p>
   <dl class="facts" id="stats"></dl>
   <details><summary id="guardTitle">货币守护</summary><pre id="guard"></pre></details>
   <article class="panel stack">
    <div class="row"><h3>干员</h3><input type="search" id="filter" class="field" aria-label="搜索干员" placeholder="按干员名称搜索">
     <label><input type="checkbox" id="elite">仅精二</label></div>
    <div class="scroll"><table><thead><tr><th>干员名</th><th>精英</th><th>等级</th><th>技能</th></tr></thead><tbody id="operators"></tbody></table></div>
   </article>
   <article class="panel stack">
    <h3>仓库库存</h3>
    <div class="scroll"><table><thead><tr><th>物品</th><th>数量</th></tr></thead><tbody id="depot"></tbody></table></div>
   </article>
  </section>
  <section id="agent" role="tabpanel" aria-labelledby="tab-agent" class="stack" hidden>
   <article class="panel stack">
    <h3>接入任意外部 Agent</h3>
    <p class="hint">Codex、Claude Code、OpenCode、Antigravity 等均可接入。MCP 只读。外部助手可通过 CLI 执行任务，在这里监控或紧急停止。</p>
    <div class="between">只读 MCP · stdio<button id="copyMcp">复制 JSON</button></div><pre id="mcp"></pre>
    <div class="between">CLI 命令<button id="copyCli">复制命令</button></div><pre id="cli"></pre>
   </article>
   <article class="panel stack">
    <div class="between"><h3>内置对话 · OpenAI 兼容接口</h3><span class="pill" id="agentState">未配置</span></div>
    <form id="config" class="stack" autocomplete="off">
     <label class="field">Base URL<input id="base" type="url" placeholder="http://127.0.0.1:11434/v1" required></label>
     <div class="row">
      <label class="field">Model<input id="model" required></label>
      <label class="field">API Key<input id="key" type="password" autocomplete="off" placeholder="按需填写"></label>
     </div>
     <div class="row"><button>保存（仅内存）</button><button type="button" id="clearKey">清除密钥</button></div>
    </form>
    <p class="hint">发送后，对话内容和勾选的画面摘要会交给所配置的模型服务。请先核对服务地址。</p>
    <div id="transcript" class="stack" role="log" aria-label="对话记录"></div>
    <form id="chat" class="stack">
     <label><input type="checkbox" id="includeScreen">附带当前只读画面摘要</label>
     <textarea id="message" required aria-label="消息" placeholder="输入消息，例如「帮我分析最近一次任务」"></textarea>
     <div class="between"><small class="current"></small><button class="primary">发送</button></div>
    </form>
   </article>
  </section>
 </div>
</main>
<dialog id="viewer" aria-labelledby="viewTitle">
 <div class="stack"><div class="between"><h2 id="viewTitle"></h2><form method="dialog"><button>关闭</button></form></div><div id="viewBody" class="stack"></div></div>
</dialog>
<dialog id="confirmation" aria-labelledby="riskTitle">
 <div class="stack">
  <h2 id="riskTitle" class="warn">消耗与风险确认</h2>
  <p>请核对账号、变更、预计消耗与未知项。确认后会操作游戏。</p>
  <p class="warn" id="riskSummary"></p>
  <pre id="risks"></pre><strong class="warn" id="countdown"></strong>
  <div class="between"><form method="dialog"><button autofocus>取消</button></form><button class="primary" id="confirmDaily">确认并执行（--confirm）</button></div>
 </div>
</dialog>
<div id="notice" class="panel row" role="status" hidden><span id="noticeText"></span><button id="dismiss" aria-label="关闭提示">关闭</button></div>
<script>
(() => {
'use strict';
const $ = id => document.getElementById(id);
const value = id => $(id).value.trim();
const checked = id => $(id).checked;
const flag = id => Number(checked(id));
const label = (id, text) => { $(id).textContent = text ?? '—'; };
const pretty = data => JSON.stringify(data, (key, item) =>
  /^(api_key|confirmation_token|uid|verified_uid|uid_sha256)$/i.test(key) ? undefined : item, 2);
const time = raw => raw && !isNaN(Date.parse(raw)) ? new Date(raw).toLocaleString('zh-CN', {hour12:false}) : raw || '—';

function node(tag, text, style) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (style) item.className = style;
  return item;
}
const box = style => node('div', null, style);
const json = item => node('pre', pretty(item) ?? '—');
function details(title, data) {
  const part = node('details');
  part.append(node('summary', title), json(data));
  return part;
}
function facts(id, pairs) {
  $(id).replaceChildren(...pairs.map(([name, data]) => {
    const cell = box();
    cell.append(node('dt', name), node('dd', data ?? '—'));
    return cell;
  }));
}
function segment(raw) {
  if (!raw || typeof raw !== 'string' || /[/\\]/.test(raw) || raw === '.' || raw === '..')
    throw Error('无效的资源标识');
  return encodeURIComponent(raw);
}
async function api(path, body) {
  const options = {credentials: 'same-origin', mode:'same-origin', cache:'no-store', redirect:'error'};
  if (body !== undefined) {
    options.method = 'POST';
    options.headers = {'Content-Type':'application/json'};
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok || result.ok !== true)
    throw Error([result.error_code, result.error || '请求失败 ' + response.status].filter(Boolean).join(' · '));
  return result.data;
}
let noticeTimer;
function notify(text, failed = false) {
  clearTimeout(noticeTimer);
  label('noticeText', text);
  $('notice').classList.toggle('bad', failed);
  $('notice').hidden = false;
  if (!failed) noticeTimer = setTimeout(() => { $('notice').hidden = true; }, 4500);
}
$('dismiss').onclick = () => { $('notice').hidden = true; };
async function busy(target, work) {
  if (target.inert) return;
  target.inert = true;
  target.setAttribute('aria-busy', 'true');
  try { await work(); }
  catch (error) { notify(error.message, true); }
  finally { target.inert = false; target.removeAttribute('aria-busy'); }
}
function on(id, work) {
  $(id).onclick = () => busy($(id), work);
}
function submit(id, work) {
  $(id).onsubmit = event => {
    event.preventDefault();
    busy($(id), () => work(event.submitter?.value));
  };
}
function button(text, work, style) {
  const item = node('button', text, style);
  item.type = 'button';
  item.onclick = () => busy(item, work);
  return item;
}
function view(title, ...content) {
  label('viewTitle', title);
  $('viewBody').replaceChildren(...content);
  if (!$('viewer').open) $('viewer').showModal();
}
async function copy(text) {
  if (!text) throw Error('暂无内容可复制');
  try { await navigator.clipboard.writeText(text); notify('已复制'); }
  catch { view('请手动复制', node('pre', text)); }
}

let tab = 'runs';
const tabs = [...document.querySelectorAll('[role=tab]')];
function switchTab(next) {
  tab = next;
  for (const item of tabs) {
    const selected = item.id === 'tab-' + next;
    item.setAttribute('aria-selected', String(selected));
    item.tabIndex = selected ? 0 : -1;
    $(item.getAttribute('aria-controls')).hidden = !selected;
  }
  if (next === 'runs') loadRuns();
  if (next === 'actions') loadJobs();
  if (next === 'account') loadAccount();
}
tabs.forEach((item, index) => {
  item.onclick = () => switchTab(item.id.slice(4));
  item.onkeydown = event => {
    const step = {ArrowLeft:-1, ArrowRight:1}[event.key];
    if (!step) return;
    event.preventDefault();
    const next = tabs[(index + step + tabs.length) % tabs.length];
    next.focus();
    next.click();
  };
});

// The selected profile never switches the account in the emulator.
let accountEpoch = 0;
let profile = '';
function account() {
  if (!profile) throw Error('请先选择或输入账号档案名');
  return profile;
}
function accountChanged() {
  $('custom').hidden = Boolean(value('account'));
  profile = value('account') || value('custom');
  accountEpoch++;
  document.querySelectorAll('.current').forEach(item => { item.textContent = profile || '未选账号'; });
  label('uid', '');
  for (const id of ['candidates', 'estimate', 'dailyResult', 'stats', 'guard', 'operators', 'depot']) $(id).replaceChildren();
  operators = [];
  label('binding', '');
  label('guardTitle', '货币守护');
  resetChat();
  if (tab === 'account') loadAccount();
}
$('account').onchange = accountChanged;
$('custom').oninput = accountChanged;
function prefix(raw) {
  return typeof raw === 'string' && /^[a-f0-9]+$/i.test(raw) ? ' · #' + raw.slice(0, 8) + '…' : '';
}
on('verify', async () => {
  const key = account(), epoch = accountEpoch;
  const states = new Map(Object.entries({matched:'匹配', mismatch:'不匹配', occluded:'被遮挡',
    missing:'未识别', wrong_page:'请返回首页', unbound:'未绑定'}));
  label('uid', '核验中…');
  try {
    const data = await api('/api/verify-uid?account=' + encodeURIComponent(key));
    const matched = data.status === 'matched' && data.can_write !== false && !data.error_code;
    let hash = data.uid_hash_prefix ?? data.binding?.uid_hash_prefix;
    if (matched && !hash && epoch === accountEpoch)
      hash = (await api('/api/accounts/' + segment(key)).catch(() => null))?.binding?.uid_hash_prefix;
    if (epoch !== accountEpoch) return;
    $('uid').className = matched ? 'good' : 'warn';
    label('uid', (data.status === 'matched' && !matched ? '暂不可写' : states.get(data.status) || '未核实') + prefix(hash));
  } catch {
    if (epoch === accountEpoch) { $('uid').className = 'bad'; label('uid', '核验失败，请检查首页'); }
  }
});

let health;
async function doctor(observe = 0) {
  const pill = $('doctor');
  try {
    health = await api('/api/doctor?observe=' + observe);
    const checks = health.checks || [];
    const bad = health.ok === false || health.status === 'error' || checks.some(c => c.ok === false || c.status === 'failed');
    const warning = health.status === 'warning' || checks.some(c => c.status === 'warning') || health.warnings?.length;
    pill.className = 'pill ' + (bad ? 'bad' : warning ? 'warn' : 'good');
    label('doctor', bad ? '环境异常' : warning ? '环境警告' : '环境正常');
  } catch (error) {
    health = {error:error.message};
    pill.className = 'pill bad';
    label('doctor', '检查失败');
  }
}
function showDoctor() {
  const again = button('重新检查并观察', async () => {
    await doctor(1);
    if ($('viewer').open) showDoctor();
  });
  view('环境检查', again, json(health));
}
on('doctor', showDoctor);

let captureTimer, capturing = false, pending = false;
function scheduleCapture() {
  clearTimeout(captureTimer);
  const delay = Number(value('interval'));
  if (delay && !document.hidden) captureTimer = setTimeout(observe, delay);
}
async function observe() {
  clearTimeout(captureTimer);
  if (capturing) { pending = true; return; }
  capturing = true;
  const roi = value('roi'), img = $('preview');
  label('captureStatus', '读取中…');
  try {
    const data = await api('/api/observe?image=1&max_width=960&deduplicate=1&approximate=' +
      flag('approximate') + '&full=' + flag('full') + '&roi=' + roi);
    if (roi !== value('roi')) return;
    const obs = data.observation;
    if (data.image_base64) {
      img.src = 'data:image/png;base64,' + data.image_base64;
      img.hidden = false;
    }
    label('screenNote', '未收到图片，请刷新画面');
    label('captureStatus', data.image_base64 ? '画面已更新' : img.hidden ? '仅有识别结果' : '已去重，保留上帧');
    const sanity = obs.sanity != null && obs.sanity_capacity != null ? obs.sanity + ' / ' + obs.sanity_capacity : obs.sanity;
    facts('facts', [['页面状态', obs.state], ['理智', sanity], ['关卡', [].concat(obs.stage_text || []).join(' ') || '—'], ['战果', obs.outcome]]);
    label('observed', time(obs.observed_at));
    label('observation', pretty(obs));
  } catch (error) {
    if (img.hidden) label('screenNote', '未取得画面，请检查环境后刷新');
    label('captureStatus', '观察失败，已有数据可能过期 · ' + error.message);
  }
  finally {
    capturing = false;
    if (pending) { pending = false; observe(); } else scheduleCapture();
  }
}
$('preview').onerror = () => { $('preview').hidden = true; label('screenNote', '无法解码图片'); };
$('refresh').onclick = observe;
$('interval').onchange = scheduleCapture;
$('roi').onchange = () => { $('preview').hidden = true; label('screenNote', '正在切换区域…'); observe(); };
for (const id of ['approximate', 'full']) $(id).onchange = observe;

// The emergency query always ignores both list filters, including on other tabs.
const activePath = '/api/runs?active=1&managed=0&limit=20';
let activeBusy = false;
async function countActive() {
  if (activeBusy) return;
  activeBusy = true;
  try {
    const data = await api(activePath);
    const count = data.total ?? data.runs.length;
    $('stop').classList.toggle('live', count > 0);
    label('stop', '紧急停止' + (count ? ' (' + count + ')' : ''));
  } catch { label('stop', '紧急停止 (?)'); }
  finally { activeBusy = false; }
}
async function cancel(run, mode = 'now') {
  const data = await api('/api/actions/cancel', {
    run_id:run.run_id, managed:Boolean(run.managed), after_current:mode === 'current', after_battle:mode === 'battle'
  });
  return data.result;
}
on('stop', async () => {
  const {runs, total} = await api(activePath);
  if (!runs.length) return notify('当前没有活跃任务');
  const targets = runs.map(r => (r.kind || r.context?.kind || '任务') + ' · ' + r.run_id).join('\n');
  const more = total > runs.length ? '仅列出前 20 条，请停止后复查。\n' : '';
  if (!window.confirm('立即请求停止以下 ' + runs.length + ' 个任务？游戏战斗可能继续。\n' + more + targets)) return;
  const results = await Promise.allSettled(runs.map(r => cancel(r)));
  view('停止请求结果 · 请复查执行器状态', ...results.map((item, i) => details(runs[i].run_id +
    (item.status === 'fulfilled' ? ' · 已响应' : ' · 请求失败'), item.value ?? item.reason?.message)));
  countActive();
  if (tab === 'runs') loadRuns();
});
function frameSegment(raw) {
  if (!raw || typeof raw !== 'string' || !/^(?:battle-frames\/)?[A-Za-z0-9._-]+\.png$/.test(raw))
    throw Error('无效的帧路径');
  return raw.split('/').map(encodeURIComponent).join('/');
}
function thumbnails(id, frames) {
  const gallery = box('frames');
  const base = '/api/runs/' + segment(id) + '/frame/';
  for (const frame of frames) {
    if (frame.screenshot_available === false) continue;
    let name = frame.name || frame.filename || frame.path?.split(/[/\\]/).pop();
    let source;
    try {
      if (frame.url?.startsWith(base)) name = decodeURIComponent(frame.url.slice(base.length));
      source = base + frameSegment(name);
    } catch { continue; }
    const img = node('img');
    img.alt = name;
    img.loading = 'lazy';
    img.src = source;
    const item = button(frame.relative_seconds != null ? frame.relative_seconds + ' s' : name,
      () => view(name, img.cloneNode(), details('帧信息', frame)));
    item.prepend(img);
    gallery.append(item);
  }
  if (!gallery.childElementCount) gallery.append(node('small', '没有可用战斗帧'));
  return gallery;
}
let inspection = 0;
$('closeInspector').onclick = () => { inspection++; $('inspector').hidden = true; };
async function inspect(id, kind) {
  if (tab !== 'runs') switchTab('runs');
  const current = ++inspection;
  const body = $('inspectBody');
  const names = {poll:'任务详情', why:'诊断事件', frames:'战斗帧', bundle:'脱敏包'};
  label('inspectTitle', names[kind] + ' · ' + id);
  $('inspector').hidden = false;
  body.replaceChildren(node('small', '读取中…'));
  $('inspector').focus();
  $('inspector').scrollIntoView({block:'nearest'});
  try {
    const base = '/api/runs/' + segment(id);
    const data = kind === 'bundle' ? (await api('/api/actions/support-bundle', {run_id:id})).result :
      await api(base + {poll:'/poll', why:'/why?limit=100', frames:'/frames?limit=12'}[kind]);
    if (current !== inspection) return;
    if (kind === 'frames') body.replaceChildren(thumbnails(id, data.frames), details('时间线', data));
    else if (kind === 'why') body.replaceChildren(json(data.events ?? data.facts ?? data), details('完整诊断', data));
    else body.replaceChildren(json(data));
    $('inspector').scrollIntoView({block:'nearest'});
  } catch (error) {
    if (current === inspection) body.replaceChildren(node('p', error.message, 'bad'));
  }
}
function links(id) {
  return [button('详情', () => inspect(id, 'poll')), button('诊断', () => inspect(id, 'why'))];
}
function runCard(run) {
  const id = run.run_id;
  const active = run.active ?? ['queued','starting','running','cancellation_requested'].includes(run.executor);
  const card = node('article', null, 'panel stack run' + (active ? ' active' : ''));
  const heading = box('between'), title = box('row'), controls = box('row tools');
  const copyId = button(id.slice(0, 8) + ' · 复制', () => copy(id), 'mono copy');
  copyId.title = id;
  title.append(node('strong', run.kind || run.context?.kind || '任务'), copyId);
  if (run.managed) title.append(node('span', '托管', 'pill'));
  heading.append(title, node('small', time(run.updated_at)));
  const state = box('row');
  state.append(node('small', '执行器'), node('code', run.executor ?? '—', active ? 'good' : ''),
    node('small', '游戏结果'), node('code', run.game_result ?? '未知'));
  controls.append(...links(id), button('战斗帧', () => inspect(id, 'frames')),
    button('导出脱敏包', () => inspect(id, 'bundle')));
  if (active) {
    const stop = (text, mode) => button(text, async () => {
      const result = await cancel(run, mode);
      view(text + ' · 请复查执行器状态', json(result));
      countActive();
      loadRuns();
    }, mode === 'now' ? 'danger' : '');
    controls.append(stop('停止', 'now'));
    if (run.managed) controls.append(stop('本局后停', 'current'), stop('本战后停', 'battle'));
  }
  card.append(heading, state, controls);
  return card;
}
let runsEpoch = 0, lastRuns, loadingRuns = false;
async function loadRuns() {
  const epoch = ++runsEpoch;
  loadingRuns = true;
  const path = '/api/runs?active=' + flag('active') + '&managed=' + flag('managed') + '&limit=20';
  try {
    const {runs, total} = await api(path);
    if (epoch !== runsEpoch) return;
    label('runCount', '显示 ' + runs.length + ' / ' + (total ?? runs.length));
    const signature = JSON.stringify(runs);
    if (lastRuns === signature) return;
    $('runList').replaceChildren(...(runs.length ? runs.map(runCard) : [node('p', '暂无符合条件的任务', 'hint')]));
    lastRuns = signature;
  } catch (error) {
    if (epoch === runsEpoch) label('runCount', '刷新失败 · ' + error.message);
  } finally { if (epoch === runsEpoch) loadingRuns = false; }
}
on('reloadRuns', loadRuns);
$('active').onchange = $('managed').onchange = loadRuns;

let jobsEpoch = 0, lastJobs, loadingJobs = false;
async function loadJobs() {
  const epoch = ++jobsEpoch;
  loadingJobs = true;
  try {
    const {jobs} = await api('/api/jobs');
    if (epoch !== jobsEpoch) return;
    label('jobStatus', jobs.length ? '共 ' + jobs.length + ' 项 · 展开查看结果与错误' : '尚未从本窗口提交任务');
    const signature = JSON.stringify(jobs);
    if (lastJobs === signature) return;
    const opened = new Set([...$('jobs').querySelectorAll('details[open]')].map(item => item.dataset.job));
    $('jobs').replaceChildren(...jobs.map(job => {
      const row = box('stack'), heading = box('row tools');
      heading.append(node('strong', job.action), node('span', job.status, 'pill' + (job.exit_code ? ' bad' : '')),
        node('small', '退出码 ' + (job.exit_code ?? '—')));
      if (job.run_id) heading.append(...links(job.run_id));
      const info = details(time(job.started_at || job.created_at) + ' · ' + job.job_id, job);
      info.dataset.job = job.job_id;
      info.open = opened.has(job.job_id);
      row.append(heading, info);
      return row;
    }));
    lastJobs = signature;
  } catch (error) {
    if (epoch === jobsEpoch) label('jobStatus', '队列刷新失败 · ' + error.message);
  } finally { if (epoch === jobsEpoch) loadingJobs = false; }
}
on('reloadJobs', loadJobs);
function queued(job) {
  notify('已提交 ' + job.action + ' · ' + job.job_id + '，请在队列查看执行结果');
  loadJobs();
  countActive();
}

// Only the explicit confirmation button can reuse a preview's token and original options.
function reviewDaily(result, options) {
  const dialog = $('confirmation'), confirm = $('confirmDaily');
  const token = result.confirmation_token, epoch = accountEpoch;
  const deadline = Date.now() + Number(result.expires_in_seconds) * 1000;
  const remaining = () => Math.ceil((deadline - Date.now()) / 1000);
  const valid = () => epoch === accountEpoch && typeof token === 'string' && token.length > 0 &&
    Number.isFinite(deadline) && remaining() > 0;
  function tick() {
    confirm.disabled = !valid();
    label('countdown', valid() ? '还可确认 ' + remaining() + ' 秒' : '确认已失效，请重新预览');
  }
  label('riskSummary', '账号 ' + (result.account || '未知') + ' · 风险 ' + (result.risks?.length ?? '未知') +
    ' 项 · ' + (result.estimate || result.estimates ? '请核对下方估算' : '未提供消耗估算'));
  label('risks', pretty(result));
  const timer = setInterval(tick, 1000);
  dialog.onclose = () => { clearInterval(timer); confirm.onclick = null; label('risks', ''); };
  confirm.onclick = () => {
    if (!valid() || !dialog.open) return tick();
    dialog.close();
    busy($('daily'), async () => {
      const data = await api('/api/actions/daily', {...options, dry_run:false, confirm:token});
      queued(data.job);
    });
  };
  tick();
  dialog.showModal();
}
submit('daily', async action => {
  const dry = action !== 'run';
  const options = {skip_infrast:checked('skip'), timeout:Number(value('dailyTimeout'))};
  const epoch = accountEpoch;
  $('dailyResult').replaceChildren();
  const data = await api('/api/actions/daily', {...options, dry_run:dry, confirm:null});
  if (!dry) return queued(data.job);
  if (epoch !== accountEpoch) return;
  const info = details('日常预览 · 尚未执行', data.result);
  info.open = true;
  $('dailyResult').append(info);
  if (data.result.confirmation_required === true) reviewDaily(data.result, options);
});
submit('fight', async () => {
  const stage = value('stage');
  if (!stage) throw Error('请输入关卡代号');
  queued((await api('/api/actions/fight', {
    stage, times:Number(value('times')), series:Number(value('series')), from_current_stage:checked('fromStage'),
    background:checked('background'), timeout:Number(value('fightTimeout'))
  })).job);
});
submit('sync', async () => queued((await api('/api/actions/sync-account', {
  account:account(), refresh_catalog:checked('catalog'), timeout:Number(value('syncTimeout'))
})).job));
on('home', async () => {
  if (window.confirm('确认操作模拟器返回游戏首页？')) queued((await api('/api/actions/home', {})).job);
});
submit('search', async () => {
  const epoch = accountEpoch;
  $('candidates').replaceChildren();
  const {result} = await api('/api/actions/copilot-search', {
    stage:value('searchStage'), account:account(), difficulty:value('difficulty'), owned_only:checked('owned'), keyword:value('keyword')
  });
  if (epoch !== accountEpoch) return;
  const items = result.candidates ?? result.results ?? [];
  $('candidates').append(node('strong', '候选作业 ' + (result.candidate_count ?? items.length)),
    ...items.map((item, i) => details(item.title || item.name || '作业 ' + (i + 1), item)), details('完整结果', result));
});
submit('planForm', async () => {
  const epoch = accountEpoch;
  $('estimate').replaceChildren();
  let plan;
  try { plan = JSON.parse(value('plan')); } catch { throw Error('请检查养成计划的 JSON 格式'); }
  const {result} = await api('/api/actions/plan-training', {account:account(), plan});
  if (epoch !== accountEpoch) return;
  $('estimate').append(node('strong', '材料缺口与合成 · ' + (result.status ?? '未知')),
    json({缺口:result.shortages ?? result.missing ?? '未知', 合成:result.crafts ?? '未知', 未确定:result.unresolved}),
    details('完整估算', result));
});

let operators = [], boardEpoch = 0;
function table(id, rows, columns) {
  const body = $(id);
  body.replaceChildren(...rows.map(fields => {
    const row = node('tr');
    row.append(...fields.map(field => node('td', field ?? '—')));
    return row;
  }));
  if (!rows.length) {
    const row = node('tr'), cell = node('td', '暂无符合条件的记录', 'hint');
    cell.colSpan = columns;
    row.append(cell);
    body.append(row);
  }
}
function filterOperators() {
  const term = value('filter').toLowerCase();
  const rows = operators.filter(op => String(op.name ?? '').toLowerCase().includes(term) &&
    (!checked('elite') || Number(op.elite) === 2));
  table('operators', rows.map(op => [op.name, op.elite, op.level, op.skill_level]), 4);
}
$('filter').oninput = $('elite').onchange = filterOperators;
async function loadAccount() {
  const epoch = ++boardEpoch, selected = accountEpoch;
  operators = [];
  for (const id of ['stats', 'guard', 'operators', 'depot']) $(id).replaceChildren();
  label('binding', '正在读取本地档案…');
  label('guardTitle', '货币守护');
  try {
    const data = await api('/api/accounts/' + segment(account()));
    if (epoch !== boardEpoch || selected !== accountEpoch) return;
    const binding = data.binding || {}, summary = data.summary || {};
    label('binding', !data.exists ? '暂无本地档案，请先同步账号' : binding.bound ?
      '已绑定' + prefix(binding.uid_hash_prefix) + ' · 核验于 ' + time(binding.verified_at) : '未绑定首页 UID');
    facts('stats', [['干员', summary.operator_count], ['精二', summary.elite2_count], ['仓库物品', summary.depot_item_count]]);
    label('guardTitle', '货币守护 · ' + (data.guard?.status ?? '未知') + '　档案更新于 ' + time(summary.updated_at));
    label('guard', pretty(data.guard));
    operators = data.operators || [];
    filterOperators();
    const stock = data.depot?.items ?? data.depot ?? {};
    table('depot', Object.entries(stock).map(([id, item]) =>
      [item?.name ?? item?.id ?? id, typeof item === 'object' ? item?.count ?? item?.have ?? item?.quantity : item]), 2);
  } catch (error) {
    if (epoch === boardEpoch && selected === accountEpoch) label('binding', error.message);
  }
}
on('reloadAccount', loadAccount);

on('copyMcp', () => copy($('mcp').textContent));
on('copyCli', () => copy($('cli').textContent));
let messages = [], chatEpoch = 0, provider;
function resetChat() {
  chatEpoch++;
  messages = [];
  $('transcript').replaceChildren();
  $('message').value = '';
  $('includeScreen').checked = false;
}
function showConfig(config) {
  provider = config;
  $('base').value = config.base_url || '';
  $('model').value = config.model || '';
  $('key').value = '';
  label('agentState', (config.configured ? '已配置' : '未配置') + (config.has_api_key ? ' · 已设密钥' : ' · 无密钥'));
}
async function configure(clear) {
  const key = $('key').value;
  const base = clear ? provider?.base_url || '' : value('base');
  if (!clear && provider?.has_api_key && provider.base_url !== base && !key)
    throw Error('更换服务地址前，请先清除原密钥或输入新密钥');
  $('key').value = '';
  try {
    const config = await api('/api/agent/config', {
      base_url:base, model:clear ? provider?.model || '' : value('model'), api_key:clear ? '' : key, clear_key:clear
    });
    showConfig(config);
    resetChat();
    notify(clear ? '密钥已清除' : '配置已保存到本次服务内存');
  } catch { throw Error('配置更新失败，请检查服务地址和模型'); }
}
submit('config', () => configure(false));
$('clearKey').onclick = () => busy($('config'), () => configure(true));

function proposalCard(proposal, epoch) {
  const id = proposal.proposal_id || proposal.id;
  const card = node('article', null, 'panel stack proposal');
  const controls = box('row'), status = node('p', '待人工审批', 'warn');
  const action = proposal.action ?? proposal.name;
  const params = proposal.params ?? proposal.parameters ?? proposal.args ?? proposal.arguments;
  card.append(status, node('h3', action || '未知操作'), json(params ?? proposal), node('p', '理由 · ' + (proposal.reason || '未提供')), controls);
  if (!id || !action) { status.textContent = '提案信息不完整，无法执行'; return card; }
  let base;
  try { base = '/api/agent/proposals/' + segment(id); }
  catch { status.textContent = '无效的提案编号'; return card; }
  function decide(approve) {
    return busy(controls, async () => {
      if (epoch !== chatEpoch) return;
      const data = await api(base + (approve ? '/approve' : '/reject'), {});
      controls.remove();
      status.textContent = data.status ?? '已响应';
      if (data.job) queued(data.job);
      if (data.result !== undefined) card.append(details('处理结果', data.result));
    });
  }
  controls.append(button('确认执行', () => decide(true), 'primary'), button('拒绝', () => decide(false)));
  return card;
}
submit('chat', async () => {
  if (!provider?.configured || value('base') !== provider.base_url || value('model') !== provider.model || $('key').value)
    throw Error('请先保存模型配置');
  const content = value('message'), epoch = chatEpoch;
  if (!content) throw Error('请输入消息');
  const request = [...messages, {role:'user', content}];
  const data = await api('/api/agent/chat', {messages:request, account:account(), include_screen:checked('includeScreen')});
  if (epoch !== chatEpoch) return;
  messages = [...request, {role:'assistant', content:data.reply}];
  const log = $('transcript');
  const reply = node('p', data.reply, 'message');
  log.append(node('p', content, 'message user'), reply);
  for (const event of data.tool_events || []) {
    const outcome = event.status || (event.ok === false ? '失败' : event.summary || '完成');
    const badge = details('工具 · ' + (event.tool || event.name || '调用') + ' · ' + outcome, event);
    badge.querySelector('summary').className = 'pill';
    log.append(badge);
  }
  for (const proposal of data.proposed_actions || []) log.append(proposalCard(proposal, epoch));
  $('message').value = '';
  reply.scrollIntoView({block:'nearest'});
});

async function initialize() {
  const select = $('account');
  select.replaceChildren();
  $('config').inert = true;
  try {
    const meta = await api('/api/meta');
    label('version', meta.version);
    const accounts = new Set([meta.default_account, ...(meta.accounts || []).map(item =>
      typeof item === 'string' ? item : item.key ?? item.account ?? item.name)]);
    for (const key of accounts) if (key) select.add(new Option(key, key));
    label('mcp', pretty(meta.mcp_snippet));
    label('cli', Array.isArray(meta.cli_command) ? meta.cli_command.join(' ') : meta.cli_command);
    if (meta.agent) showConfig(meta.agent);
  } catch (error) { notify('读取本地配置失败 · ' + error.message, true); }
  finally {
    select.add(new Option('自定义账号…', ''));
    select.disabled = false;
    accountChanged();
  }
  try { showConfig(await api('/api/agent/config')); }
  catch { if (!provider) label('agentState', '读取失败'); }
  finally { $('config').inert = false; }
}
function refreshLists() {
  if (document.hidden) return;
  countActive();
  if (tab === 'runs' && !loadingRuns) loadRuns();
  if (tab === 'actions' && !loadingJobs) loadJobs();
}
document.addEventListener('visibilitychange', () => { scheduleCapture(); refreshLists(); });
initialize();
doctor();
observe();
switchTab('runs');
countActive();
setInterval(refreshLists, 5000);
})();
</script>
</body>
</html>
"""
