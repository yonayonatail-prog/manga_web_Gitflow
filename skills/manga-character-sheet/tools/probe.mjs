// Probe the Gemini tab: what page is it on, is the editor/upload button there,
// and is a generation still running? Usage: node tools/probe.mjs [--port 9222]
const argv = process.argv.slice(2);
const arg = (n, d) => { const i = argv.indexOf('--' + n); return i >= 0 ? argv[i + 1] : d; };
const PORT = Number(arg('port', 9222));

const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const pages = list.filter(t => t.type === 'page' && /gemini\.google\.com/.test(t.url));
if (!pages.length) { console.log('no gemini tab'); process.exit(1); }
const page = pages.find(p => p.url.endsWith('/app')) || pages[0];
console.log('tab   :', page.title, '|', page.url);

const ws = new WebSocket(page.webSocketDebuggerUrl.replace('ws://localhost', 'ws://127.0.0.1'));
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let id = 0;
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const myId = ++id;
  const t = setTimeout(() => reject(new Error('timeout ' + method)), 15000);
  const onMsg = (e) => {
    const m = JSON.parse(e.data);
    if (m.id === myId) { clearTimeout(t); ws.removeEventListener('message', onMsg); m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result); }
  };
  ws.addEventListener('message', onMsg);
  ws.send(JSON.stringify({ id: myId, method, params }));
});

const expr = `(function(){
  const btns = Array.from(document.querySelectorAll('button'));
  const upload = btns.filter(b => (b.getAttribute('aria-label')||'') .includes('\\u30A2\\u30C3\\u30D7\\u30ED\\u30FC\\u30C9') || (b.textContent||'').includes('\\u30A2\\u30C3\\u30D7\\u30ED\\u30FC\\u30C9'));
  const editors = Array.from(document.querySelectorAll('rich-textarea, [contenteditable="true"]'));
  const visible = el => { const r = el.getBoundingClientRect(); return r.width>10 && r.height>10; };
  const running = !!Array.from(document.querySelectorAll('button')).find(b => (b.getAttribute('aria-label')||'').includes('\\u505c\\u6b62'));
  return JSON.stringify({
    readyState: document.readyState,
    editors: editors.filter(visible).length,
    uploadButtons: upload.length,
    uploadDetail: upload.map(b => { const r=b.getBoundingClientRect();
      return { label: b.getAttribute('aria-label'), text: (b.textContent||'').trim().slice(0,20),
               x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), vis: visible(b) }; }),
    fileInputs: document.querySelectorAll('input[type=file]').length,
    modelResponses: document.querySelectorAll('model-response').length,
    running,
    dialogs: Array.from(document.querySelectorAll('[role=dialog]')).map(d => (d.textContent||'').trim().slice(0,60)),
    bodyText: (document.body.innerText||'').trim().slice(0,160)
  });
})()`;
const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
console.log(JSON.parse(r.result.value));
ws.close();
process.exit(0);
