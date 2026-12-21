"""Browser console - a third remote, useful when the phone is not at hand."""
from __future__ import annotations

CONSOLE_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PC Auto console</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 system-ui,Segoe UI,Roboto,sans-serif;background:#0b0d10;color:#e6e8eb}
header{display:flex;gap:12px;align-items:center;padding:10px 16px;background:#12151a;border-bottom:1px solid #23272e}
header b{font-size:15px;letter-spacing:.3px}
#dot{width:9px;height:9px;border-radius:50%;background:#c62828}
#dot.on{background:#2e7d32}
main{display:grid;grid-template-columns:minmax(0,1fr) 380px;height:calc(100vh - 51px)}
#view{position:relative;background:#000;display:flex;align-items:center;justify-content:center;overflow:hidden}
#screen{max-width:100%;max-height:100%;image-rendering:auto}
aside{border-left:1px solid #23272e;display:flex;flex-direction:column;min-height:0}
#log{flex:1;overflow:auto;padding:10px;font:12px/1.5 ui-monospace,Menlo,Consolas,monospace}
#log div{padding:2px 0;border-bottom:1px solid #171a1f;word-break:break-word}
#log .user{color:#7fd1ff}.warn{color:#ffb74d}.error{color:#ff6b6b}.debug{color:#8b949e}
.controls{display:flex;flex-wrap:wrap;gap:6px;padding:10px;border-top:1px solid #23272e}
button{background:#1d2229;color:#e6e8eb;border:1px solid #2f3640;border-radius:6px;padding:7px 11px;cursor:pointer}
button:hover{background:#262d36}
button.danger{background:#7f1d1d;border-color:#a33}
button.primary{background:#1b5e20;border-color:#2e7d32}
.pad .row{display:flex;gap:6px;margin:6px 0;align-items:center}
.pad button{flex:1;padding:9px 4px}
details{margin-top:12px;border:1px solid #2f3640;border-radius:8px;padding:8px}
summary{cursor:pointer;font-size:13px;color:#9aa4af}
form{display:flex;gap:6px;padding:10px;border-top:1px solid #23272e}
input,textarea{flex:1;background:#12151a;border:1px solid #2f3640;border-radius:6px;color:#e6e8eb;padding:8px}
#pair{max-width:520px;margin:80px auto;background:#12151a;border:1px solid #23272e;border-radius:10px;padding:22px}
.hidden{display:none}
small{color:#8b949e}
</style></head><body>
<header><b>PC Auto</b><span id="dot"></span><span id="status">disconnected</span>
<span style="flex:1"></span><small id="meta"></small></header>
<section id="pair">
  <h3 style="margin-top:0">Pair this browser</h3>
  <p><small>Enter the 6-digit code shown on the PC.</small></p>
  <form id="pairform"><input id="code" inputmode="numeric" placeholder="123456" autocomplete="one-time-code">
  <button class="primary">Pair</button></form>
  <p id="pairerr" class="error"></p>
</section>
<main id="app" class="hidden">
  <div id="view"><img id="screen" alt="remote screen"></div>
  <aside>
    <div id="log"></div>
    <form id="promptform"><input id="prompt" placeholder="Tell PC Auto what to do..."><button class="primary">Send</button></form>
    <div class="controls">
      <button id="btnStart">Start</button><button id="btnPause">Pause</button>
      <button id="btnStop" class="danger">Stop</button><button id="btnApprove">Approve</button>
      <button id="btnDeny">Deny</button><button id="btnTakeover">Take over</button>
    </div>
    <details id="padsection">
      <summary>Virtual gamepad</summary>
      <div class="pad">
        <div class="row"><button data-pad="lb">LB</button><button data-pad="y">Y</button>
          <button data-pad="x">X</button><button data-pad="rb">RB</button></div>
        <div class="row"><button data-pad="back">Back</button><button data-pad="b">B</button>
          <button data-pad="a">A</button><button data-pad="start">Start</button></div>
        <div class="row"><button data-pad="dpad_up">Up</button><button data-pad="dpad_left">Left</button>
          <button data-pad="dpad_right">Right</button><button data-pad="dpad_down">Down</button></div>
        <div class="row"><button id="padReset">Reset</button><span id="padstate"><small>idle</small></span></div>
      </div>
      <form id="vcdform"><input type="file" id="vcd" accept=".vcd,.json">
        <button class="primary">Load profile</button></form>
      <p id="paderr" class="error"></p>
    </details>
    <details id="powersection" open>
      <summary>Power</summary>
      <div class="row">
        <button data-power="sleep" data-confirm="1">Sleep</button>
        <button data-power="hibernate" data-confirm="1">Hibernate</button>
        <button data-power="lock">Lock</button>
        <button data-power="logoff" data-confirm="1">Log off</button>
      </div>
      <div class="row">
        <button data-power="restart" data-confirm="1" data-delay="30">Restart (30s)</button>
        <button data-power="shutdown" data-confirm="1" data-delay="30" class="danger">Shut down (30s)</button>
        <button data-power="cancel">Cancel</button>
      </div>
      <p id="powerinfo"><small>checking...</small></p>
      <form id="wakeform"><input id="wakemac" placeholder="MAC to wake (aa:bb:cc:dd:ee:ff)">
        <button>Wake on LAN</button></form>
    </details>
    <details id="camerasection">
      <summary>Phone camera (video source)</summary>
      <img id="camshot" alt="phone camera" style="width:100%;border-radius:6px;background:#0d1117">
      <p id="caminfo"><small>no frames yet</small></p>
      <p><small>MJPEG URL for OBS/VLC/Zoom:</small><br>
        <code id="camurl" style="font-size:11px;word-break:break-all"></code></p>
      <button id="btnCamShot">Snapshot to disk</button>
    </details>
    <details id="updatesection">
      <summary>Updates</summary>
      <p id="updateinfo"><small>checking...</small></p>
      <div class="row"><button id="btnUpdateCheck">Check</button>
        <button id="btnUpdateApply" class="primary">Update this PC</button>
        <button id="btnUpdatePush">Push to phones</button></div>
    </details>
    <details id="aisection" open>
      <summary>AI (chat + PC control)</summary>
      <p id="aiinfo"><small>checking...</small></p>
      <div class="row"><button id="btnAiLink" class="primary">Link phone / browser</button>
        <button id="btnAiPlugins">Plugins</button></div>
      <p id="ailinkinfo"><small></small></p>
      <img id="aiqr" alt="AI link QR" class="hidden"
           style="width:180px;image-rendering:pixelated;background:#fff;padding:6px;border-radius:6px">
      <div id="aichat" style="max-height:220px;overflow:auto;background:#0d1117;border-radius:6px;
           padding:6px;margin:6px 0;font-size:12px"></div>
      <form id="aiform"><input id="aiprompt" placeholder="Talk to the AI, or tell it what to do">
        <button class="primary">Ask</button></form>
      <p id="aierr" class="error"></p>
    </details>
    <details id="qrsection">
      <summary>Pair a phone (QR)</summary>
      <img id="qr" alt="pairing QR" style="width:220px;image-rendering:pixelated;background:#fff;padding:6px;border-radius:6px">
      <p id="qrinfo"><small></small></p>
    </details>
    <details id="remotesection">
      <summary>Full remote desktop (AnyDesk / spacedesk)</summary>
      <p id="anydeskinfo"><small>checking...</small></p>
      <button id="btnAnyDesk">Start AnyDesk</button>
      <p id="spacedeskinfo"><small>checking...</small></p>
      <div class="row"><button data-spacedesk="start">Start</button>
        <button data-spacedesk="stop">Stop</button>
        <button data-spacedesk="open">Open console</button></div>
    </details>
  </aside>
</main>
<script>
const $ = (id) => document.getElementById(id);
let ws = null, token = localStorage.getItem('pcauto_token') || '';
const logEl = $('log');
function log(text, level='info'){
  const d = document.createElement('div');
  d.className = level; d.textContent = text;
  logEl.appendChild(d); logEl.scrollTop = logEl.scrollHeight;
}
function setStatus(text, on){
  $('status').textContent = text;
  $('dot').classList.toggle('on', !!on);
}
function send(obj){ if(ws && ws.readyState===1) ws.send(JSON.stringify(obj)); }

function connect(){
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws/remote?token=${encodeURIComponent(token)}`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => { setStatus('connected', true); $('pair').classList.add('hidden'); $('app').classList.remove('hidden'); };
  ws.onclose = () => { setStatus('disconnected', false); setTimeout(connect, 2500); };
  ws.onerror = () => setStatus('error', false);
  ws.onmessage = (event) => {
    if (event.data instanceof ArrayBuffer){
      const bytes = new Uint8Array(event.data);
      const nl = bytes.indexOf(10);
      if (nl < 0) return;
      const blob = new Blob([bytes.subarray(nl+1)], {type:'image/jpeg'});
      const url = URL.createObjectURL(blob);
      const img = $('screen');
      const old = img.dataset.url;
      img.onload = () => { if (old) URL.revokeObjectURL(old); };
      img.src = url; img.dataset.url = url;
      return;
    }
    let m; try { m = JSON.parse(event.data); } catch(e){ return; }
    if (m.t === 'log') log(m.text, m.level);
    else if (m.t === 'state') { setStatus(m.state, true); log('state: ' + m.state); }
    else if (m.t === 'step') log(`step ${m.index+1}: ${m.description || ''} ${m.error ? '-> '+m.error : ''}`, m.error ? 'error' : 'debug');
    else if (m.t === 'task') log(`task ${m.status}: ${m.goal || ''}`, 'info');
    else if (m.t === 'approval_request') { log(`APPROVAL NEEDED: ${m.description} (${m.reason})`, 'warn'); }
    else if (m.t === 'frame_meta') { $('meta').textContent = `${m.w}x${m.h} q${m.quality} ${m.fps||''}fps`; }
    else if (m.t === 'error') log(m.text, 'error');
  };
}

$('pairform').onsubmit = async (e) => {
  e.preventDefault();
  $('pairerr').textContent = '';
  const res = await fetch('/api/pair', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({code: $('code').value, client: 'browser'})});
  if (!res.ok) { $('pairerr').textContent = (await res.json()).detail || 'pairing failed'; return; }
  const data = await res.json();
  token = data.token; localStorage.setItem('pcauto_token', token);
  log(data.admin ? `paired: admin access to ${(data.caps||[]).length} features`
                 : 'paired: limited access', 'info');
  connect();
};
$('promptform').onsubmit = (e) => {
  e.preventDefault();
  const text = $('prompt').value.trim(); if (!text) return;
  send({t:'prompt', text, mode:'auto'}); $('prompt').value=''; log('you: ' + text, 'user');
};
const control = (action) => () => send({t:'control', action});
$('btnStart').onclick = control('start');
$('btnPause').onclick = control('pause');
$('btnStop').onclick = control('stop');
$('btnApprove').onclick = control('approve');
$('btnDeny').onclick = control('deny');
$('btnTakeover').onclick = control('takeover');
$('vcdform').onsubmit = async (e) => {
  e.preventDefault();
  const file = $('vcd').files[0]; if (!file) return;
  $('paderr').textContent = '';
  const body = new FormData(); body.append('file', file);
  const res = await fetch('/api/gamepad/profile', {method:'POST',
    headers:{'Authorization': 'Bearer ' + token}, body});
  const data = await res.json();
  if (!res.ok) { $('paderr').textContent = data.detail || 'load failed'; return; }
  log('pad profile: ' + data.result, 'info');
  $('padstate').innerHTML = '<small>' + data.result + '</small>';
};
$('padReset').onclick = async () => {
  await fetch('/api/gamepad', {method:'POST', headers:{'Content-Type':'application/json',
    'Authorization':'Bearer ' + token}, body: JSON.stringify({kind:'reset'})});
  $('padstate').innerHTML = '<small>idle</small>';
};
document.querySelectorAll('[data-pad]').forEach((btn) => {
  const name = btn.dataset.pad;
  btn.onmousedown = () => fetch('/api/gamepad', {method:'POST', headers:{'Content-Type':'application/json',
      'Authorization':'Bearer ' + token},
      body: JSON.stringify({kind: name.startsWith('dpad') ? 'dpad' : 'button',
                            button: name, direction: name.replace('dpad_', ''), pressed: true})});
  btn.onmouseup = () => fetch('/api/gamepad', {method:'POST', headers:{'Content-Type':'application/json',
      'Authorization':'Bearer ' + token},
      body: JSON.stringify({kind: name.startsWith('dpad') ? 'dpad' : 'button',
                            button: name, direction: 'none', pressed: false})});
});
async function refreshAnyDesk(){
  const res = await fetch('/api/remote/anydesk', {headers:{'Authorization':'Bearer ' + token}});
  if (!res.ok) return;
  const d = await res.json();
  $('anydeskinfo').innerHTML = d.installed
    ? `<small>ID <b>${d.id || 'unknown'}</b>${d.version ? ' - v' + d.version : ''}</small>`
    : `<small>${d.hint}</small>`;
}
$('btnAnyDesk').onclick = async () => {
  const res = await fetch('/api/remote/anydesk', {method:'POST', headers:{'Content-Type':'application/json',
    'Authorization':'Bearer ' + token}, body: JSON.stringify({action:'start'})});
  const d = await res.json();
  if (!d.installed) { $('anydeskinfo').innerHTML = `<small>${d.hint}</small>`; return; }
  $('anydeskinfo').innerHTML = `<small>ID <b>${d.id}</b> - password <b>${d.password || '-'}</b></small>`;
  log('AnyDesk ready: ' + d.id, 'info');
};
async function refreshPower(){
  const res = await fetch('/api/power', {headers:{'Authorization':'Bearer ' + token}});
  if (!res.ok) return;
  const d = await res.json();
  $('powerinfo').innerHTML = `<small>MAC ${d.wol_mac || 'unknown'} &middot; wake timers ${d.wake_timers}
    &middot; up ${Math.round(d.uptime_seconds/60)} min</small>`;
  if (d.wol_mac && !$('wakemac').value) $('wakemac').value = d.wol_mac;
}
async function doPower(action, opts){
  if (opts.confirm && !confirm(`${action} the PC?`)) return;
  const res = await fetch('/api/power', {method:'POST', headers:{'Content-Type':'application/json',
    'Authorization':'Bearer ' + token},
    body: JSON.stringify({action, confirm: !!opts.confirm, delay: Number(opts.delay||0)})});
  const d = await res.json();
  log(`power ${action}: ${d.result || d.detail || 'sent'}`, res.ok ? 'warn' : 'error');
  refreshPower();
}
document.querySelectorAll('[data-power]').forEach((btn) => {
  btn.onclick = () => doPower(btn.dataset.power, {confirm: btn.dataset.confirm, delay: btn.dataset.delay});
});
$('wakeform').onsubmit = async (e) => {
  e.preventDefault();
  await doPower('wol', {});
};
async function refreshCamera(){
  const res = await fetch('/api/camera/status', {headers:{'Authorization':'Bearer ' + token}});
  if (!res.ok) return;
  const d = await res.json();
  $('caminfo').innerHTML = d.has_frame
    ? `<small>${d.width}x${d.height} &middot; ${d.fps} fps &middot; ${d.frames} frames &middot; ${d.age_seconds}s ago</small>`
    : `<small>no frames yet - open the Camera tab on the phone</small>`;
  $('camurl').textContent = `${location.origin}/api/camera/stream.mjpg?token=${token.slice(0,8)}...`;
  if (d.has_frame) $('camshot').src = `/api/camera/frame.jpg?token=${encodeURIComponent(token)}&t=${Date.now()}`;
}
$('btnCamShot').onclick = async () => {
  const res = await fetch('/api/camera/snapshot.jpg', {headers:{'Authorization':'Bearer ' + token}});
  const d = await res.json();
  log(res.ok ? 'camera snapshot: ' + d.path : (d.detail || 'failed'), res.ok ? 'info' : 'error');
};
async function refreshUpdate(){
  const res = await fetch('/api/update', {headers:{'Authorization':'Bearer ' + token}});
  const d = await res.json();
  $('updateinfo').innerHTML = d.ok
    ? `<small>this PC ${d.current} &middot; latest ${d.latest || '?'}
       ${d.update_available ? '&middot; <b>update available</b>' : '&middot; up to date'}</small>`
    : `<small>check failed: ${d.error || 'offline'}</small>`;
}
$('btnUpdateCheck').onclick = refreshUpdate;
$('btnUpdateApply').onclick = async () => {
  if (!confirm('Download the newest build and restart PC Auto?')) return;
  const res = await fetch('/api/update/apply', {method:'POST', headers:{'Content-Type':'application/json',
    'Authorization':'Bearer ' + token}, body: JSON.stringify({confirm:true})});
  const d = await res.json();
  log(res.ok ? (d.result || `updated to ${d.latest}`) : (d.detail || 'update failed'),
      res.ok ? 'info' : 'error');
};
$('btnUpdatePush').onclick = async () => {
  const res = await fetch('/api/update/push', {method:'POST', headers:{'Content-Type':'application/json',
    'Authorization':'Bearer ' + token}, body: '{}'});
  const d = await res.json();
  log(res.ok ? `update notice sent to ${d.pushed} phone(s)` : (d.detail || 'push failed'),
      res.ok ? 'info' : 'error');
};
async function refreshSpacedesk(){
  const res = await fetch('/api/remote/spacedesk', {headers:{'Authorization':'Bearer ' + token}});
  if (!res.ok) return;
  const d = await res.json();
  $('spacedeskinfo').innerHTML = `<small>${d.installed
    ? `installed &middot; service ${d.service}${d.version ? ' &middot; v' + d.version : ''}`
    : d.hint}</small>`;
}
document.querySelectorAll('[data-spacedesk]').forEach((btn) => {
  btn.onclick = async () => {
    const res = await fetch('/api/remote/spacedesk', {method:'POST', headers:{'Content-Type':'application/json',
      'Authorization':'Bearer ' + token}, body: JSON.stringify({action: btn.dataset.spacedesk})});
    const d = await res.json();
    log(`spacedesk ${btn.dataset.spacedesk}: ${d.result || d.error || 'ok'}`, res.ok ? 'info' : 'error');
    refreshSpacedesk();
  };
});
$('qr').src = '/api/qr.png?scale=6';
$('qrinfo').innerHTML = '<small>scan with the PC Auto app</small>';
refreshAnyDesk();
refreshSpacedesk();
refreshAi();
refreshPower();
refreshCamera();
refreshUpdate();
setInterval(() => { if (token) { refreshCamera(); refreshPower(); } }, 5000);

async function refreshAi(){
  const res = await fetch('/api/ai', {headers:{'Authorization':'Bearer ' + token}});
  if (!res.ok) return;
  const d = await res.json();
  const c = d.config || {};
  $('aiinfo').innerHTML = `<small>${c.enabled ? '' : 'no key yet &middot; '}${c.label} &middot; `
    + `${c.model || '-'} &middot; control ${c.allow_control ? 'on' : 'off'} &middot; `
    + `${(d.plugins || []).filter(p => p.enabled).length} plugins</small>`;
}
function aiSay(who, text, cls){
  const line = document.createElement('div');
  line.className = cls || '';
  line.textContent = who + ': ' + text;
  $('aichat').appendChild(line);
  $('aichat').scrollTop = $('aichat').scrollHeight;
}
$('aiform').onsubmit = async (event) => {
  event.preventDefault();
  const text = $('aiprompt').value.trim();
  if (!text) return;
  $('aiprompt').value = '';
  aiSay('you', text, 'user');
  $('aierr').textContent = 'thinking...';
  try {
    const res = await fetch('/api/ai/chat', {method:'POST',
      headers:{'Content-Type':'application/json','Authorization':'Bearer ' + token},
      body: JSON.stringify({text, control: true})});
    const d = await res.json();
    if (!res.ok) { $('aierr').textContent = d.detail || 'AI failed'; return; }
    (d.actions || []).forEach((a) => aiSay('tool', `${a.tool} -> `
      + (a.result && a.result.ok === false ? (a.result.error || 'failed') : 'ok'), 'debug'));
    aiSay('ai', d.reply);
    $('aierr').textContent = '';
    refreshAi();
  } catch (e) { $('aierr').textContent = String(e); }
};
$('btnAiLink').onclick = async () => {
  const password = prompt('Password for the link (leave empty for no password):', '') || '';
  const res = await fetch('/api/ai/link', {method:'POST',
    headers:{'Content-Type':'application/json','Authorization':'Bearer ' + token},
    body: JSON.stringify({password, scope: 'control'})});
  const d = await res.json();
  if (!res.ok) { $('aierr').textContent = d.detail || 'cannot create a link'; return; }
  $('ailinkinfo').innerHTML = `<small>code <b>${d.code}</b> &middot; `
    + `<a href="${d.web_link}" target="_blank">open the protected link</a> &middot; `
    + `phone link ${d.deep_link}</small>`;
  if (d.qr_png) { $('aiqr').src = d.qr_png; $('aiqr').classList.remove('hidden'); }
};
$('btnAiPlugins').onclick = async () => {
  const res = await fetch('/api/ai/plugins', {headers:{'Authorization':'Bearer ' + token}});
  const d = await res.json();
  const names = (d.plugins || []).map(p => `${p.enabled ? '[on]' : '[off]'} ${p.name}`).join(', ');
  $('aierr').textContent = names || 'no plugins';
};

if (token) connect();
</script></body></html>
"""
