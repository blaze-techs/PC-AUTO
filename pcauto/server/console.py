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
  token = data.token; localStorage.setItem('pcauto_token', token); connect();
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
if (token) connect();
</script></body></html>
"""
