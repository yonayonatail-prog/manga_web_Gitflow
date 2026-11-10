// Gemini batch image generator via CDP (attaches to user-launched Chrome w/ --remote-debugging-port=9222)
import fs from 'node:fs';
import path from 'node:path';
import { runJobs } from './jobs.mjs';
import { atomicWrite, waitForDownload } from './job-files.mjs';

const OUT_DIR = 'C:/works/manga_web_Gitflow/examples/kurorekishi';
const PROMPTS_DIR = path.join(OUT_DIR, 'prompts');
const DOWNLOAD_DIR = path.join(OUT_DIR, '_downloads');
const REF_AOI = path.join(PROMPTS_DIR, '黒歴史回収課 白瀬葵 設定資料.png');
const PANELS_IN_AOI = new Set(['p001_03','p002_01','p002_02','p002_03_d0x','p002_04','p004_02','p004_04','p006_02','p006_04','p007_02','p007_03']);
const CDP_PORT = 9222;
const LOG = 'C:/Users/minx-/Documents/就活/.tmp/gen_gemini.log';
const STATE = 'C:/Users/minx-/Documents/就活/.tmp/gen_gemini.state.json';

function log(msg){ const line = `[${new Date().toISOString()}] ${msg}\n`; fs.appendFileSync(LOG, line); console.error(msg); }

class CDP {
  constructor(ws){ this.ws = ws; this.id = 0; this.pending = new Map(); this.closed = false;
    ws.onmessage = (e)=>{ const m = JSON.parse(e.data);
      if (m.id !== undefined && this.pending.has(m.id)) { const {resolve, reject} = this.pending.get(m.id); this.pending.delete(m.id);
        if (m.error) reject(new Error(JSON.stringify(m.error))); else resolve(m.result); } };
    ws.onclose = ()=>{ this.closed = true;
      for (const [,p] of this.pending) { p.reject(new Error('ws closed')); } this.pending.clear(); };
    ws.onerror = ()=>{ this.closed = true; };
  }
  send(method, params={}){ return new Promise((resolve,reject)=>{ if (this.closed) return reject(new Error('ws closed: '+method));
    const id=++this.id; const timer = setTimeout(()=>{ if (this.pending.has(id)){ this.pending.delete(id); reject(new Error('CDP timeout: '+method)); } }, 25000);
    this.pending.set(id,{ resolve:(v)=>{clearTimeout(timer); resolve(v);}, reject:(e)=>{clearTimeout(timer); reject(e);} });
    try { this.ws.send(JSON.stringify({id, method, params})); } catch(e){ this.pending.delete(id); clearTimeout(timer); reject(e); } }); }

}

const sleep = ms => new Promise(r=>setTimeout(r,ms));

async function chromeJson(endpoint){
  try {
    const r = await fetch(`http://127.0.0.1:${CDP_PORT}/json/${endpoint}`, { signal: AbortSignal.timeout(2500) });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return await r.json();
  } catch (e) {
    throw new Error(`Chrome CDP unavailable on 127.0.0.1:${CDP_PORT} (/json/${endpoint}): ${e.message}`);
  }
}

async function connect(url){
  if (!url) throw new Error('Chrome did not return a CDP WebSocket URL');
  const ws = new WebSocket(url.replace('ws://localhost', 'ws://127.0.0.1'));
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('CDP WebSocket connection timed out')), 3000);
      ws.onopen = () => { clearTimeout(timer); resolve(); };
      ws.onerror = () => { clearTimeout(timer); reject(new Error('CDP WebSocket connection failed')); };
    });
    return new CDP(ws);
  } catch (e) {
    ws.close();
    throw e;
  }
}

async function openPage(){
  const tabs = await chromeJson('list');
  const pages = tabs.filter(t => t.type === 'page' && t.webSocketDebuggerUrl &&
    URL.canParse(t.url) && new URL(t.url).origin === 'https://gemini.google.com');
  const tab = pages.find(t => new URL(t.url).pathname === '/app') ?? pages[0];
  if (!tab) throw new Error('No Gemini tab in Chrome on port 9222. Open https://gemini.google.com/app first.');
  const cdp = await connect(tab.webSocketDebuggerUrl);
  try {
    for (const domain of ['Page', 'Runtime', 'DOM']) await cdp.send(domain + '.enable');
    return cdp;
  } catch (e) {
    cdp.ws.close();
    throw e;
  }
}

const openBrowser = async () => connect((await chromeJson('version')).webSocketDebuggerUrl);

async function openSession(){
  const session = { page: await openPage(), configured: false };
  try { session.browser = await openBrowser(); }
  catch (e) { session.page.ws.close(); throw e; }
  session.close = async () => {
    try {
      if (session.configured && !session.browser.closed) {
        await session.browser.send('Browser.setDownloadBehavior', { behavior: 'default' });
      }
    } catch (e) { log('Could not restore Chrome download behavior: ' + e.message); }
    finally { session.page.ws.close(); session.browser.ws.close(); }
  };
  return session;
}

async function generate(session, job, dir){
  if (session.page.closed) session.page = await openPage();
  if (session.browser.closed) session.browser = await openBrowser();
  // Set the destination only immediately before downloading; keep each attempt isolated.
  return generateOne(session.page, job, dir, async () => {
    await session.browser.send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: dir });
    session.configured = true;
  });
}

async function diagnose(session, base){
  const cdp = session.page;
  if (cdp.closed) return { screenshotError: 'CDP disconnected', domError: 'CDP disconnected' };
  const info = {};
  await Promise.all([
    cdp.send('Page.captureScreenshot', { format: 'jpeg', quality: 60 }).then(shot => {
      atomicWrite(base + '.jpg', Buffer.from(shot.data, 'base64'));
      info.screenshot = base + '.jpg';
    }).catch(e => { info.screenshotError = e.message; }),
    evaluate(cdp, `({
      path: location.pathname, ready: document.readyState,
      editors: document.querySelectorAll('rich-textarea,[contenteditable=true]').length,
      responses: document.querySelectorAll('model-response').length,
      responseImages: document.querySelectorAll('model-response img').length
    })`).then(dom => { info.dom = dom; }).catch(e => { info.domError = e.message; })
  ]);
  return info;
}

async function evaluate(cdp, expr, awaitPromise=false){
  const r = await cdp.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise });
  if (r.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  return r.result?.value;
}

async function generateOne(cdp, p, dir, prepareDownload){
  // fresh new chat
  const previousDocument = await evaluate(cdp, 'performance.timeOrigin');
  const navigation = await cdp.send('Page.navigate', { url:'https://gemini.google.com/app?x='+Date.now() });
  if (navigation.errorText) throw new Error('Gemini navigation: ' + navigation.errorText);
  await waitEditor(cdp, previousDocument);

  // attach reference for aoi panels
  if (PANELS_IN_AOI.has(p.id)) await attachRef(cdp);

  // insert prompt (trusted click on editor first to guarantee focus)
  const prompt = p.prompt.replace(/[\r\n]+/g,' ');
  let focused = false;
  for (let i=0;i<4;i++){
    await clickTrusted(cdp, `document.querySelector('rich-textarea, [contenteditable="true"]')`, 'editor');
    await sleep(600);
    const fo = await evaluate(cdp, `document.activeElement ? (document.activeElement.isContentEditable ? 'editable' : document.activeElement.tagName) : 'none'`);
    if (fo === 'editable') { focused = true; break; }
    log(`${p.id} focus attempt ${i+1} -> ${fo}, retrying with .focus()`);
    await evaluate(cdp, `document.querySelector('rich-textarea, [contenteditable="true"]')?.focus()`);
    await sleep(500);
    const fo2 = await evaluate(cdp, `document.activeElement ? (document.activeElement.isContentEditable ? 'editable' : document.activeElement.tagName) : 'none'`);
    if (fo2 === 'editable') { focused = true; break; }
  }
  if (!focused) throw new Error('editor never focused');
  await cdp.send('Input.insertText', { text: prompt });
  await sleep(700);
  const len = await evaluate(cdp, `document.querySelector('rich-textarea')?.innerText?.length||0`);
  if (len < Math.min(200, prompt.length)) throw new Error('prompt not inserted (len='+len+')');
  log(`${p.id} prompt inserted (${len} chars)`);

  // send
  await cdp.send('Input.dispatchKeyEvent', { type:'keyDown', key:'Enter', code:'Enter', windowsVirtualKeyCode:13, nativeVirtualKeyCode:13 });
  await cdp.send('Input.dispatchKeyEvent', { type:'keyUp', key:'Enter', code:'Enter', windowsVirtualKeyCode:13, nativeVirtualKeyCode:13 });

  const submitDeadline = Date.now() + 15000;
  let submitted = false;
  while (Date.now() < submitDeadline) {
    submitted = await evaluate(cdp, `Boolean(document.querySelector('user-query, model-response'))`);
    if (submitted) break;
    await sleep(500);
  }
  if (!submitted) throw new Error('Prompt submission was not observed');
  log(`${p.id} prompt submitted`);
  log(`${p.id} generation wait started`);

  // wait generation complete: last response has image + full-size download button
  const doneExpr = `(function(){
    const resp = document.querySelectorAll('model-response');
    const last = resp[resp.length-1];
    const img = last ? last.querySelector('img') : null;
    const btn = Array.from(document.querySelectorAll('button,a')).find(b=>(b.getAttribute('aria-label')||'').includes('\\u30d5\\u30eb\\u30b5\\u30a4\\u30ba'));
    return JSON.stringify({img: !!img, w: img ? img.naturalWidth : 0, r: !!btn});
  })()`;
  const t0 = Date.now();
  let lastSt = null;
  while (Date.now() - t0 < 300000){
    await sleep(5000);
    lastSt = await evaluate(cdp, doneExpr);
    const st = JSON.parse(lastSt);
    if (st.r && st.img && st.w > 0) break;
    if (Date.now()-t0 > 120000 && (Date.now() % 30000 < 6000)) log(`${p.id} waiting... (${Math.round((Date.now()-t0)/1000)}s) ${lastSt}`);
  }
  const st = JSON.parse(lastSt);
  if (!(st.r && st.img && st.w > 0)) throw new Error('image not produced in time: ' + lastSt);
  log(`${p.id} generation complete (img ${st.w}px)`);

  const dlSel = `Array.from(document.querySelectorAll('button,a')).find(b =>
    (b.getAttribute('aria-label') || '').includes('フルサイズ'))`;
  await prepareDownload();
  await clickTrusted(cdp, dlSel, 'full-size download');
  log(`${p.id} waiting for download`);
  return waitForDownload(dir, { onDetected: (file, size) =>
    log(`${p.id} download detected ${path.basename(file)} (${size} bytes)`) });
}

async function attachRef(cdp){
  // debug diagnostics
  log('diag: ' + JSON.stringify(await evaluate(cdp, `({url:location.href, title:document.title, btns:Array.from(document.querySelectorAll('button')).slice(0,30).map(b=>b.getAttribute('aria-label')||b.textContent||'').filter(t=>t).length})`)));
  // open upload menu with trusted CDP click
  const sel = `Array.from(document.querySelectorAll('button')).find(b=>(b.getAttribute('aria-label')||b.textContent||'').includes('\\u30A2\\u30C3\\u30D7\\u30ED\\u30FC\\u30C9'))`;
  // retry opening the upload menu up to 4 times
  let inputObj = null;
  for (let attempt=1; attempt<=4; attempt++){
    await clickCenter(cdp, sel);
    for (let i=0;i<15;i++){
      await sleep(400);
      const hasInput = await evaluate(cdp, `document.querySelectorAll('input[type=file]').length`);
      if (hasInput) { log(`file input appeared (attempt ${attempt}, after ${i+1} polls)`); break; }
    }
    inputObj = await queryNodes(cdp, `document.querySelector('input[type=file]')`);
    if (inputObj) break;
    log(`upload menu did not provide file input (attempt ${attempt}); retrying`);
    await cdp.send('Input.dispatchKeyEvent', { type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
    await cdp.send('Input.dispatchKeyEvent', { type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
    await sleep(1500);
  }
  if (!inputObj) throw new Error('file input not found in upload menu (4 attempts)');
  await cdp.send('DOM.setFileInputFiles', { files: [REF_AOI], objectId: inputObj.objectId });
  log('reference attached');
  await sleep(2500);
  // close menu if open (Escape)
  await cdp.send('Input.dispatchKeyEvent', { type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
  await cdp.send('Input.dispatchKeyEvent', { type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
}

async function clickTrusted(cdp, selectorExpr, label){
  const rect = await evaluate(cdp, `(function(){
    const el = ${selectorExpr};
    if(!el) return null;
    el.scrollIntoView({block:'center'});
    const r = el.getBoundingClientRect();
    return {x:r.x+r.width/2, y:r.y+r.height/2, w:r.width, h:r.height};
  })()`);
  if (!rect || rect.w <= 0 || rect.h <= 0) throw new Error('visible element for trusted click not found: ' + label);
  const x = Math.round(rect.x), y = Math.round(rect.y);
  await cdp.send('Input.dispatchMouseEvent', { type:'mouseMoved', x, y });
  await cdp.send('Input.dispatchMouseEvent', { type:'mousePressed', x, y, clickCount:1, button:'left' });
  await cdp.send('Input.dispatchMouseEvent', { type:'mouseReleased', x, y, clickCount:1, button:'left' });
}

async function queryNodes(cdp, expr){
  // returns the node object usable for clickCenter / setFileInputFiles via remote object
  const r = await cdp.send('Runtime.evaluate', { expression: expr, returnByValue:false });
  if (r.exceptionDetails || !r.result || r.result.subtype === 'null' || r.result.type==='undefined') return null;
  if (!r.result.objectId) return null;
  return r.result;
}

async function clickCenter(cdp, expr){
  // evaluate rect of element matched by expr directly (viewport coords)
  const rect = await evaluate(cdp, `(function(){
    const el = ${expr};
    if(!el) return null;
    const r = el.getBoundingClientRect();
    return {x:r.x+r.width/2, y:r.y+r.height/2, w:r.width, h:r.height, top:r.top};
  })()`);
  if (!rect) throw new Error('element for click not found');
  log('click target rect: ' + JSON.stringify(rect));
  const x = Math.round(rect.x), y = Math.round(rect.y);
  await cdp.send('Input.dispatchMouseEvent', { type:'mouseMoved', x, y });
  await cdp.send('Input.dispatchMouseEvent', { type:'mousePressed', x, y, clickCount:1, button:'left' });
  await cdp.send('Input.dispatchMouseEvent', { type:'mouseReleased', x, y, clickCount:1, button:'left' });
}

async function waitEditor(cdp, previousDocument){
  for (let i=0;i<60;i++){
    try{
      const r = await evaluate(cdp, `(function(){
        if (performance.timeOrigin === ${JSON.stringify(previousDocument)}) return 'previous-document';
        if(document.readyState !== 'complete') return 'loading:' + document.readyState;
        const eds = Array.from(document.querySelectorAll('rich-textarea, [contenteditable="true"]'));
        const ok = eds.filter(e=>{const r=e.getBoundingClientRect(); return r.width>50 && r.height>20 && r.bottom>0 && r.top < innerHeight;});
        return ok.length ? 'ready' : 'no-editor';
      })()`);
      if (String(r).startsWith('ready')){ await sleep(1800); return true; }
    }catch(e){}
    await sleep(1000);
  }
  throw new Error('editor never appeared');
}

runJobs({
  prompts: PROMPTS_DIR, out: OUT_DIR, stateFile: STATE, downloads: DOWNLOAD_DIR,
  log, open: openSession, generate, diagnose, hasReference: id => PANELS_IN_AOI.has(id), pause: sleep
}).catch(e => {
  const message = 'FATAL: ' + (e.stack || e.message) + (e.cause ? '\nCause: ' + e.cause.message : '');
  if (process.argv.includes('--dry-run')) console.error(message);
  else { try { log(message); } catch { console.error(message); } }
  process.exitCode = 1;
});
