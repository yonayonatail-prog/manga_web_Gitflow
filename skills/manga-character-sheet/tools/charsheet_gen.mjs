// Character-sheet part generator for Gemini web UI over CDP.
// Prompts live in ../prompts (identity + style + cut), parts are written to the out dir.
// Usage:
//   node skills/manga-character-sheet/tools/charsheet_gen.mjs --id blackdress --source <path>
//        [--style mono|color] [--only 01-front] [--out build/characters/blackdress]
//        [--port 9222] [--dry] [--force]
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SKILL = path.resolve(HERE, '..');
const PROMPTS = path.join(SKILL, 'prompts');

const argv = process.argv.slice(2);
const arg = (n, d) => { const i = argv.indexOf('--' + n); return i >= 0 ? argv[i + 1] : d; };
const has = (n) => argv.includes('--' + n);

const ID = arg('id', 'blackdress');
// Chrome resolves DOM.setFileInputFiles against its own CWD, so the source must be absolute.
const SOURCE = arg('source') ? path.resolve(arg('source')) : undefined;
const STYLE = arg('style', 'mono');
const PORT = Number(arg('port', 9222));
const OUT_DIR = path.resolve(arg('out', path.join('build', 'characters', ID)));
const ONLY = arg('only') ? arg('only').split(',').map(s => s.trim()).filter(Boolean) : null;
// --exclude drops cuts that do not belong to this character (e.g. 06-scissors for a prop-less character).
const EXCLUDE = arg('exclude') ? arg('exclude').split(',').map(s => s.trim()).filter(Boolean) : [];
const DRY = has('dry');
const FORCE = has('force');
const SPACING = Number(arg('spacing', 8000));
const RETRIES = Number(arg('retries', 1));
const WAIT = Number(arg('wait', 900)) * 1000;

const log = (...a) => console.log(`[${new Date().toISOString().slice(11, 19)}]`, ...a);
function die(m) { console.error('ERROR: ' + m); process.exit(2); }

const manifest = JSON.parse(fs.readFileSync(path.join(PROMPTS, 'manifest.json'), 'utf8'));
// Prompt files are authored as fenced markdown blocks; the fences are for humans, never for Gemini.
const read = (f) => fs.readFileSync(path.join(PROMPTS, f), 'utf8')
  .replace(/^\uFEFF/, '')
  .trim()
  .replace(/^```[^\n]*\n?/, '')
  .replace(/\n?```\s*$/, '')
  .trim();
const styleFile = manifest.styles[STYLE];
// Per-character identity: prompts/10-identity-<id>.txt overrides the default manifest.identity.
const identityFile = fs.existsSync(path.join(PROMPTS, `10-identity-${ID}.txt`))
  ? `10-identity-${ID}.txt`
  : manifest.identity;
if (!styleFile) die(`unknown --style ${STYLE} (have: ${Object.keys(manifest.styles).join(', ')})`);
if (!DRY && !SOURCE) die('--source <path to the character reference image> is required');
if (!DRY && SOURCE && !fs.existsSync(SOURCE)) die(`source image not found: ${SOURCE}`);

// Resolve a ref token: `source`, a cut id (`01-front`), or a cut role (`front`).
const EXT = ['png', 'jpg', 'webp'];
function resolveRef(token) {
  if (token === 'source') return SOURCE;
  const byRole = manifest.cuts.find(c => c.role === token);
  const id = byRole ? byRole.id : token;
  for (const e of EXT) {
    const p = path.join(OUT_DIR, `${id}.${e}`);
    if (fs.existsSync(p)) return p;
  }
  return null;
}

// Per-cut, per-character override: prompts/overrides/<id>/<cut-id>.txt wins over the shared cut file.
// Character-specific expressions (e.g. numata's skeptical/smirk set) belong here, not in the
// identity block - the identity is prepended to every cut, including the three-view ones.
function cutFileFor(cut) {
  const ov = `overrides/${ID}/${cut.id}.txt`;
  return fs.existsSync(path.join(PROMPTS, ov)) ? ov : cut.file;
}

function buildPrompt(cut) {
  return [read(identityFile), read(styleFile), read(cutFileFor(cut))].join('\n\n');
}

// ---- CDP --------------------------------------------------------------------
class CDP {
  constructor(ws) {
    this.ws = ws; this.id = 0; this.pending = new Map(); this.closed = false;
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.id !== undefined && this.pending.has(m.id)) {
        const { resolve, reject } = this.pending.get(m.id); this.pending.delete(m.id);
        m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
      }
    };
    ws.onclose = () => { this.closed = true; for (const [, p] of this.pending) p.reject(new Error('ws closed')); this.pending.clear(); };
    ws.onerror = () => { this.closed = true; };
  }
  send(method, params = {}) {
    return new Promise((resolve, reject) => {
      if (this.closed) return reject(new Error('ws closed: ' + method));
      const id = ++this.id;
      const timer = setTimeout(() => { if (this.pending.has(id)) { this.pending.delete(id); reject(new Error('CDP timeout: ' + method)); } }, 25000);
      this.pending.set(id, { resolve: (v) => { clearTimeout(timer); resolve(v); }, reject: (e) => { clearTimeout(timer); reject(e); } });
      try { this.ws.send(JSON.stringify({ id, method, params })); } catch (e) { clearTimeout(timer); reject(e); }
    });
  }
}
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

async function openConnection(downloadDir) {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
  const pages = list.filter(t => t.type === 'page' && /gemini\.google\.com/.test(t.url));
  if (!pages.length) throw new Error('no gemini.google.com tab on port ' + PORT);
  pages.sort((a, b) => (b.url.endsWith('/app') ? 1 : 0) - (a.url.endsWith('/app') ? 1 : 0));
  const ws = new WebSocket(pages[0].webSocketDebuggerUrl.replace('ws://localhost', 'ws://127.0.0.1'));
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('ws error')); });
  const cdp = new CDP(ws);
  await cdp.send('Page.enable'); await cdp.send('Runtime.enable'); await cdp.send('DOM.enable');
  try {
    const ver = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();
    const bws = new WebSocket(ver.webSocketDebuggerUrl.replace('ws://localhost', 'ws://127.0.0.1'));
    await new Promise((res, rej) => { bws.onopen = res; bws.onerror = rej; });
    await new Promise((res, rej) => {
      bws.onmessage = (ev) => { const m = JSON.parse(ev.data); if (m.id === 1) res(m); };
      bws.send(JSON.stringify({ id: 1, method: 'Browser.setDownloadBehavior', params: { behavior: 'allow', downloadPath: downloadDir, eventsEnabled: false } }));
      setTimeout(() => rej(new Error('setDownloadBehavior timeout')), 15000);
    });
    bws.close();
  } catch (e) { log('download behavior setup failed: ' + e.message); }
  return cdp;
}

async function evaluate(cdp, expression, awaitPromise = false) {
  const r = await cdp.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise });
  if (r.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  return r.result?.value;
}
const listDir = (d) => { try { return fs.readdirSync(d); } catch { return []; } };
const listFiles = (d) => {
  try { return fs.readdirSync(d, { withFileTypes: true }).filter(e => e.isFile()).map(e => e.name); } catch { return []; }
};

async function waitEditor(cdp) {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await evaluate(cdp, `(function(){
        if(document.readyState!=='complete') return 'loading';
        const eds=Array.from(document.querySelectorAll('rich-textarea, [contenteditable="true"]'));
        return eds.some(e=>{const r=e.getBoundingClientRect(); return r.width>50&&r.height>20&&r.bottom>0&&r.top<innerHeight;})?'ready':'no-editor';
      })()`);
      if (String(r).startsWith('ready')) { await sleep(1800); return true; }
    } catch { }
    await sleep(1000);
  }
  throw new Error('editor never appeared');
}

async function clickTrusted(cdp, selectorExpr) {
  const rect = await evaluate(cdp, `(function(){const el=${selectorExpr}; if(!el) return null; const r=el.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);
  if (!rect) throw new Error('element for trusted click not found');
  const x = Math.round(rect.x), y = Math.round(rect.y);
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, clickCount: 1, button: 'left' });
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, clickCount: 1, button: 'left' });
}

const UPLOAD_BTN = `Array.from(document.querySelectorAll('button')).filter(b=>{
  const l=b.getAttribute('aria-label')||''; const t=b.textContent||'';
  if(!(l.includes('\\u30A2\\u30C3\\u30D7\\u30ED\\u30FC\\u30C9')||t.includes('\\u30A2\\u30C3\\u30D7\\u30ED\\u30FC\\u30C9'))) return false;
  if(l.includes('\\u30E9\\u30A4\\u30C8\\u30DC\\u30C3\\u30AF\\u30B9')) return false; // skip the lightbox button
  const r=b.getBoundingClientRect();
  return r.width>10 && r.height>10 && r.top>0 && r.bottom<innerHeight;
})`;
const EDITOR = `Array.from(document.querySelectorAll('rich-textarea, [contenteditable="true"]')).filter(e=>{
  const r=e.getBoundingClientRect(); return r.width>50 && r.height>20 && r.top>0 && r.bottom<innerHeight;
})[0]`;
// Scope to the LAST response: the chat keeps earlier turns in the DOM, and the first matching
// download button belongs to an older image (that is how 05a ended up byte-identical to 04-back).
const DL_BTN = `(function(){
  const rs=document.querySelectorAll('model-response'); const last=rs[rs.length-1];
  const scope=last||document;
  return Array.from(scope.querySelectorAll('button,a')).find(b=>(b.getAttribute('aria-label')||'').includes('\\u30d5\\u30eb\\u30b5\\u30a4\\u30ba'));
})()`;
async function attachRefs(cdp, files) {
  if (!files.length) return;
  // A trusted CDP mouse click no longer opens the composer menu (Gemini 2026-11);
  // synthetic pointer/mouse events do. Open it, then use the file input it renders.
  const opened = await evaluate(cdp, `(function(){
    const b=(${UPLOAD_BTN})[0];
    if(!b) return 'no-button';
    const r=b.getBoundingClientRect(); const x=r.x+r.width/2, y=r.y+r.height/2;
    const o={bubbles:true,cancelable:true,clientX:x,clientY:y,pointerId:1,pointerType:'mouse',isPrimary:true,button:0,buttons:1};
    b.dispatchEvent(new PointerEvent('pointerdown',o));
    b.dispatchEvent(new MouseEvent('mousedown',o));
    b.dispatchEvent(new PointerEvent('pointerup',{...o,buttons:0}));
    b.dispatchEvent(new MouseEvent('mouseup',{...o,buttons:0}));
    b.dispatchEvent(new MouseEvent('click',{...o,buttons:0}));
    return 'clicked';
  })()`);
  if (opened !== 'clicked') throw new Error('upload button not found (composer)');

  for (let i = 0; i < 20; i++) {
    if (await evaluate(cdp, `document.querySelectorAll('input[type=file]').length`)) break;
    await sleep(400);
  }
  const n = await evaluate(cdp, `document.querySelectorAll('input[type=file]').length`);
  if (!n) throw new Error('file input did not appear after opening the upload menu');

  const ids = await evaluate(cdp, `document.querySelectorAll('input[type=file]').length`);
  let attached = false;
  for (let idx = 0; idx < ids && !attached; idx++) {
    const r = await cdp.send('Runtime.evaluate', {
      expression: `document.querySelectorAll('input[type=file]')[${idx}]`, returnByValue: false,
    });
    if (!r.result?.objectId) continue;
    await cdp.send('DOM.setFileInputFiles', { files, objectId: r.result.objectId });
    for (let i = 0; i < 20; i++) {
      await sleep(400);
      const menuOpen = await evaluate(cdp, `document.querySelectorAll('[role=dialog],[role=menu]').length`);
      if (!menuOpen) { attached = true; break; }
    }
    if (!attached) log(`file input #${idx} did not take the file, trying next`);
  }
  if (!attached) throw new Error('could not attach the reference image');
  log(`attached ${files.length} ref(s): ${files.map(f => path.basename(f)).join(', ')}`);
  await sleep(2500);
  await sendEsc(cdp);
}

async function sendEsc(cdp) {
  for (const type of ['keyDown', 'keyUp']) {
    await cdp.send('Input.dispatchKeyEvent', { type, key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 });
  }
}

async function focusEditor(cdp) {
  for (let i = 0; i < 4; i++) {
    await clickTrusted(cdp, `(${EDITOR})`).catch(() => { });
    await sleep(600);
    const st = await evaluate(cdp, `document.activeElement ? (document.activeElement.isContentEditable?'editable':document.activeElement.tagName) : 'none'`);
    if (st === 'editable') return true;
    await evaluate(cdp, `(${EDITOR})?.focus()`);
    await sleep(500);
    const st2 = await evaluate(cdp, `document.activeElement ? (document.activeElement.isContentEditable?'editable':document.activeElement.tagName) : 'none'`);
    if (st2 === 'editable') return true;
  }
  throw new Error('editor never focused');
}

async function generateOne(cdp, cut, prompt, refs) {
  await cdp.send('Page.navigate', { url: 'https://gemini.google.com/app?x=' + Date.now() });
  await waitEditor(cdp);
  await attachRefs(cdp, refs);
  await focusEditor(cdp);
  await cdp.send('Input.insertText', { text: prompt });
  await sleep(800);
  const len = await evaluate(cdp, `(${EDITOR})?.innerText?.length||0`);
  if (len < 120) throw new Error('prompt not inserted (len=' + len + ')');
  log(`${cut.id} prompt inserted (${len} chars)`);
  // The send button (and Enter) stay inert while the attachment is still uploading.
  // Firing the send into a disabled composer is a silent no-op - the classic
  // "send did not register (composer still holds the prompt)" failure around 2026-11.
  const sendBtnState = async () => JSON.parse(await evaluate(cdp, `(function(){
    const b=Array.from(document.querySelectorAll('button')).filter(b=>{
      const l=(b.getAttribute('aria-label')||'').toLowerCase();
      return l.includes('\\u9001\\u4fe1')||l.includes('send');
    })[0];
    if(!b) return JSON.stringify({found:false});
    const r=b.getBoundingClientRect();
    return JSON.stringify({found:true,dis:b.disabled,w:Math.round(r.width),x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)});
  })()`));
  for (let i = 0; i < 60; i++) {
    const btn = await sendBtnState();
    if (btn.found && !btn.dis) break;
    if (i % 6 === 0) log(`${cut.id} waiting for the send button to enable (i=${i})`);
    await sleep(500);
  }
  // Send: Enter first, then a synthetic click on the "プロンプトを送信" button.
  // Success is a new <model-response> appearing OR the composer emptying - because
  // Gemini keeps two contenteditables around and reading the wrong one lies.
  const responses = async () => (await evaluate(cdp, `document.querySelectorAll('model-response').length`)) || 0;
  const queries = async () => (await evaluate(cdp, `document.querySelectorAll('user-query').length`)) || 0;
  const composerLen = async () => (await evaluate(cdp, `Math.max(0, ...Array.from(document.querySelectorAll('rich-textarea, [contenteditable="true"]')).map(e=>e.innerText.trim().length))`)) || 0;
  const respBefore = await responses();
  const uqBefore = await queries();
  const okNow = async (tries) => {
    for (let i = 0; i < tries; i++) {
      await sleep(500);
      // <user-query> is the earliest and most reliable proof that the message left the composer.
      if ((await queries()) > uqBefore) return true;
      if ((await responses()) > respBefore) return true;
      if ((await composerLen()) < 10) return true;
    }
    return false;
  };
  // A composer that never submits can be reset by focusing the real editor and
  // re-dispatching Enter; a fresh page load is the last resort (handled by the retry loop in main()).
  const nudge = async () => {
    await focusEditor(cdp).catch(() => { });
    await sleep(300);
    for (const type of ['rawKeyDown', 'char', 'keyUp']) {
      await cdp.send('Input.dispatchKeyEvent', {
        type, key: 'Enter', code: 'Enter', text: type === 'char' ? '\r' : undefined,
        unmodifiedText: '\r', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13,
      });
    }
  };

  let how = null;
  for (const type of ['keyDown', 'keyUp']) {
    await cdp.send('Input.dispatchKeyEvent', {
      type, key: 'Enter', code: 'Enter', text: type === 'keyDown' ? '\r' : undefined,
      unmodifiedText: '\r', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13,
    });
  }
  if (await okNow(20)) how = 'enter';

  if (!how) {
    // trusted click at the button's coordinates (the synthetic one above is ignored)
    const rect = await evaluate(cdp, `(function(){
      const b=Array.from(document.querySelectorAll('button')).filter(b=>{
        const l=b.getAttribute('aria-label')||''; return l.includes('\\u9001\\u4fe1') && !b.disabled;
      })[0];
      if(!b) return null;
      b.scrollIntoView({block:'center'});
      const r=b.getBoundingClientRect();
      if (r.width<4 || r.height<4) return null;
      return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2});
    })()`);
    if (rect) {
      const { x, y } = JSON.parse(rect);
      for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased']) {
        await cdp.send('Input.dispatchMouseEvent', { type, x: Math.round(x), y: Math.round(y), button: 'left', clickCount: 1 });
      }
      log(`${cut.id} sent trusted click at ${Math.round(x)},${Math.round(y)}`);
      if (await okNow(30)) how = 'trusted-click';
    }
  }

  if (!how) {
    const clicked = await evaluate(cdp, `(function(){
      const b=Array.from(document.querySelectorAll('button')).filter(b=>{
        const l=b.getAttribute('aria-label')||'';
        return l.includes('\\u9001\\u4fe1') && !b.disabled;
      })[0];
      if(!b) return 'no-button';
      b.scrollIntoView({block:'center'});
      const r=b.getBoundingClientRect();
      if (r.width<4 || r.height<4) return 'zero-size';
      const x=r.x+r.width/2, y=r.y+r.height/2;
      if (y<0 || y>innerHeight) return 'offscreen:'+Math.round(y);
      const o={bubbles:true,cancelable:true,clientX:x,clientY:y,pointerId:1,pointerType:'mouse',isPrimary:true,button:0,buttons:1};
      b.dispatchEvent(new PointerEvent('pointerdown',o));
      b.dispatchEvent(new MouseEvent('mousedown',o));
      b.dispatchEvent(new PointerEvent('pointerup',{...o,buttons:0}));
      b.dispatchEvent(new MouseEvent('mouseup',{...o,buttons:0}));
      b.dispatchEvent(new MouseEvent('click',{...o,buttons:0}));
      return 'clicked';
    })()`);
    log(`${cut.id} send click -> ${clicked}`);
    if (clicked === 'clicked' && await okNow(30)) how = 'send-button';
  }
  if (!how) {
    await nudge();
    if (await okNow(12)) how = 'nudge';
  }
  // Gemini often registers the send 60-120s after the click when it is queueing (observed 2026-11-10:
  // numata 05e showed responses:0 for 48s, then the image arrived after the runner had moved on).
  if (!how && await okNow(240)) how = 'late'; // up to 120s
  if (!how) {
    const diag = await evaluate(cdp, `(function(){
      const eds=Array.from(document.querySelectorAll('rich-textarea, [contenteditable="true"]')).map(e=>{const r=e.getBoundingClientRect();
        return {w:Math.round(r.width),h:Math.round(r.height),y:Math.round(r.y),len:e.innerText.trim().length};});
      const btns=Array.from(document.querySelectorAll('button')).filter(b=>(b.getAttribute('aria-label')||'').includes('\\u9001\\u4fe1'))
        .map(b=>{const r=b.getBoundingClientRect(); return {l:b.getAttribute('aria-label'),dis:b.disabled,y:Math.round(r.y),w:Math.round(r.width)};});
      return JSON.stringify({visionH:innerHeight,eds,btns,responses:document.querySelectorAll('model-response').length});
    })()`);
    log(`${cut.id} diag: ${diag}`);
    throw new Error('send did not register (composer still holds the prompt)');
  }
  log(`${cut.id} sent via ${how}`);

  const doneExpr = `(function(){
    const rs=document.querySelectorAll('model-response'); const last=rs[rs.length-1];
    const img=last?last.querySelector('img'):null;
    const btn=Array.from(document.querySelectorAll('button,a')).find(b=>(b.getAttribute('aria-label')||'').includes('\\u30d5\\u30eb\\u30b5\\u30a4\\u30ba'));
    return JSON.stringify({n:rs.length,img:!!img,w:img?img.naturalWidth:0,r:!!btn});})()`;
  const t0 = Date.now();
  let st = null;
  // A new chat is NOT guaranteed: Gemini's SPA keeps the previous conversation on screen, so the
  // last <model-response> may still be the previous cut's image. Require the response count to grow
  // past what it was before we sent, otherwise the download grabs the stale picture (numata 05a was
  // byte-identical to 04-back because of this).
  while (Date.now() - t0 < 300000) {
    await sleep(5000);
    st = JSON.parse(await evaluate(cdp, doneExpr));
    if (st.r && st.img && st.w > 0 && st.n > respBefore) break;
    if (Date.now() - t0 > 90000) log(`${cut.id} waiting... ${Math.round((Date.now() - t0) / 1000)}s`);
  }
  if (!(st && st.r && st.img && st.w > 0 && st.n > respBefore)) {
    const txt = await evaluate(cdp, `(function(){const rs=document.querySelectorAll('model-response'); const last=rs[rs.length-1]; return last?(last.innerText||'').replace(/\\s+/g,' ').slice(0,300):'';})()`).catch(() => '');
    throw new Error('image not produced in time' + (txt ? ` (last response: ${String(txt).slice(0, 200)})` : ''));
  }
  log(`${cut.id} generated (${st.w}px)`);

  const userDl = path.join(process.env.USERPROFILE || '', 'Downloads');
  const before = [
    ...listFiles(OUT_DIR),
    ...listFiles(path.join(OUT_DIR, '.gemini-dl')),
    ...listFiles(userDl),
  ];
  await evaluate(cdp, `${DL_BTN}?.scrollIntoView({block:'center'}); 'ok'`).catch(() => { });
  await sleep(500);
  await clickTrusted(cdp, DL_BTN);
  await sleep(2500);

  let found = null;
  const t1 = Date.now();
  while (Date.now() - t1 < 90000 && !found) {
    await sleep(1500);
    for (const dir of [OUT_DIR, path.join(OUT_DIR, '.gemini-dl'), userDl]) {
      const f = listFiles(dir).filter(x => !x.endsWith('.crdownload')).find(x => !before.includes(x));
      if (f) { found = path.join(dir, f); break; }
    }
  }

  if (found) {
    const buf = fs.readFileSync(found);
    const head = buf.subarray(0, 12).toString('hex');
    const ext = head.startsWith('ffd8') ? 'jpg' : head.startsWith('89504e47') ? 'png' : head.startsWith('52494646') ? 'webp' : 'bin';
    const dest = path.join(OUT_DIR, `${cut.id}.${ext}`);
    fs.renameSync(found, dest);
    log(`${cut.id} saved -> ${dest}`);
    return;
  }

  log(`${cut.id} download missed; falling back to DOM capture`);
  const dataUrl = await Promise.race([
    evaluate(cdp, `(async()=>{
    const imgs=Array.from(document.querySelectorAll('model-response img')); if(!imgs.length) return '';
    const img=imgs[imgs.length-1];
    try{ if(img.src.startsWith('blob:')){ const b=await(await fetch(img.src)).blob();
      return await new Promise(r=>{const fr=new FileReader();fr.onload=()=>r(fr.result);fr.readAsDataURL(b);}); }
      const c=document.createElement('canvas'); c.width=img.naturalWidth; c.height=img.naturalHeight;
      c.getContext('2d').drawImage(img,0,0); return c.toDataURL('image/png');
    }catch(e){ return 'ERR:'+e.message; }})()`, true),
    sleep(45000).then(() => { throw new Error('DOM capture timeout'); }),
  ]);
  if (!dataUrl || dataUrl.startsWith('ERR:')) throw new Error('download failed: ' + (dataUrl || 'no image'));
  const m = /^data:image\/(\w+);base64,(.+)$/.exec(dataUrl);
  if (!m) throw new Error('unexpected image data');
  fs.writeFileSync(path.join(OUT_DIR, `${cut.id}.${m[1] === 'jpeg' ? 'jpg' : m[1]}`), Buffer.from(m[2], 'base64'));
  log(`${cut.id} saved via DOM capture`);
}

// ---- main -------------------------------------------------------------------
// ---- single-flight lock -----------------------------------------------------
// The Gemini tab is one shared resource: two runs against the same CDP port will
// interleave prompts and images. Serialize on the port, not on the output dir.
const LOCK_DIR = path.resolve('build', '.locks');
function lockPath() { return path.join(LOCK_DIR, `gemini-${PORT}.json`); }
function pidAlive(pid) { try { process.kill(pid, 0); return true; } catch { return false; } }

async function acquireLock(id, waitMs) {
  fs.mkdirSync(LOCK_DIR, { recursive: true });
  const p = lockPath();
  const t0 = Date.now();
  let waited = 0;
  for (;;) {
    let holder = null;
    if (fs.existsSync(p)) {
      try { holder = JSON.parse(fs.readFileSync(p, 'utf8')); } catch { holder = null; }
      const stale = !holder || !holder.pid || !pidAlive(holder.pid) || (Date.now() - holder.started > 20 * 60 * 1000);
      if (stale) {
        log(`stale lock (pid ${holder?.pid ?? '?'}) - taking over`);
        fs.unlinkSync(p);
        holder = null;
      }
    }
    if (!holder) {
      fs.writeFileSync(p, JSON.stringify({ pid: process.pid, id, started: Date.now(), port: PORT }, null, 2));
      const release = () => { try { if (JSON.parse(fs.readFileSync(p, 'utf8')).pid === process.pid) fs.unlinkSync(p); } catch { } };
      process.on('exit', release);
      process.on('SIGINT', () => { release(); process.exit(130); });
      return;
    }
    if (Date.now() - t0 > waitMs) {
      die(`Gemini tab is busy: port ${PORT} locked by pid ${holder.pid} (${holder.id}). ` +
          `Wait for it to finish, or run with --port <other CDP port>.`);
    }
    if (waited++ % 4 === 0) log(`waiting for port ${PORT} (held by pid ${holder.pid} / ${holder.id})`);
    await sleep(5000);
  }
}

async function main() {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const statePath = path.join(OUT_DIR, '.state.json');
  const state = fs.existsSync(statePath) ? JSON.parse(fs.readFileSync(statePath, 'utf8').replace(/^\uFEFF/, '')) : { done: {} };

  const queue = manifest.cuts.filter(c => (!ONLY || ONLY.includes(c.id)) && !EXCLUDE.includes(c.id) && (FORCE || !state.done[c.id]?.ok));
  if (ONLY && ONLY.includes('sheet') && manifest.compose && !EXCLUDE.includes('sheet')) {
    queue.push({ id: 'sheet', file: manifest.compose.file, refs: manifest.compose.refs, stage: 3, aspect: 'sheet' });
  }
  if (!queue.length) { log('nothing to do'); return; }

  log(`id=${ID} style=${STYLE} identity=${identityFile}`);

  if (DRY) {
    for (const c of queue) {
      const refs = c.refs.map(resolveRef);
      log(`--- ${c.id} (${c.aspect}) refs: ${refs.map(r => r ? path.basename(r) : 'MISSING').join(', ')}`);
      console.log(buildPrompt(c) + '\n');
    }
    return;
  }

  const dlDir = path.join(OUT_DIR, '.gemini-dl');
  fs.mkdirSync(dlDir, { recursive: true });
  await acquireLock(ID, WAIT);
  // Another process for the same --id may have finished a cut while we were queueing on
  // the CDP port; its .state.json write would otherwise be clobbered by our stale copy.
  if (fs.existsSync(statePath)) {
    try {
      const onDisk = JSON.parse(fs.readFileSync(statePath, 'utf8').replace(/^\uFEFF/, ''));
      for (const [k, v] of Object.entries(onDisk.done || {})) {
        if (v?.ok) state.done[k] = v;
      }
    } catch { }
  }
  let cdp = await openConnection(dlDir);

  for (const c of queue) {
    // The sheet is composed from whatever parts exist (a character may skip the prop cut).
    const refs = c.id === 'sheet' ? c.refs.map(resolveRef).filter(Boolean) : c.refs.map(resolveRef);
    if (c.id === 'sheet' && refs.length < 3) { log(`skip ${c.id}: only ${refs.length} part(s) available`); continue; }
    const missing = c.id === 'sheet' ? [] : c.refs.filter((t, i) => !refs[i]);
    if (missing.length) { log(`skip ${c.id}: missing ref(s) ${missing.join(', ')} (generate those cuts first)`); continue; }
    try {
      log(`=== ${c.id} start`);
      if (cdp.closed) cdp = await openConnection(dlDir);
      // A stuck composer is intermittent (shared tab, throttled SPA). A fresh page
      // load is the cheapest reliable reset, so retry the whole cut, not just the click.
      let lastErr = null;
      for (let attempt = 0; attempt <= RETRIES; attempt++) {
        try {
          if (attempt) log(`${c.id} retry ${attempt}/${RETRIES} (${lastErr.message})`);
          await generateOne(cdp, c, buildPrompt(c), refs);
          lastErr = null;
          break;
        } catch (e) {
          lastErr = e;
          try { cdp.ws.close(); } catch { }
          cdp = await openConnection(dlDir);
          await sleep(5000);
        }
      }
      if (lastErr) throw lastErr;
      state.done[c.id] = { ok: true, ts: Date.now() };
      log(`=== ${c.id} OK`);
    } catch (e) {
      log(`=== ${c.id} FAILED: ${e.message}`);
      state.done[c.id] = { ok: false, error: e.message, ts: Date.now() };
      try {
        const shot = await cdp.send('Page.captureScreenshot', { format: 'jpeg', quality: 60 });
        fs.writeFileSync(path.join(OUT_DIR, `.debug-${c.id}.jpg`), Buffer.from(shot.data, 'base64'));
      } catch { }
    }
    fs.writeFileSync(statePath, JSON.stringify(state, null, 2));
    await sleep(SPACING);
  }
  const failed = queue.filter(c => !state.done[c.id]?.ok).map(c => c.id);
  log(failed.length ? `finished with failures: ${failed.join(' ')}` : 'all finished');
  try { cdp.ws.close(); } catch { }
  process.exit(0);
}

main().catch(e => { console.error('FATAL: ' + (e.stack || e.message)); process.exit(1); });
