#!/usr/bin/env node
// manga-gemini-generate: batch-generate Manga Gitflow panels via the Gemini web UI over CDP.
// Usage: node gemini_gen.mjs --master <episode.json> --out <dir> [--port 9222] [--only pA,pB] [--ref id=path]... [--retries 2] [--spacing 8000] [--force]
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { createPanelPrompt } from '../../../public/guides.mjs';
import { collectPanelReferenceAssets, isSafeProjectRelativeImagePath } from '../../../shared/reference-assets.mjs';

const CDP_PORT = 9222;
const args = process.argv.slice(2);
function arg(name, dflt){ const i = args.indexOf('--'+name); return i>=0 && args[i+1] && !args[i+1].startsWith('--') ? args[i+1] : dflt; }
function hasFlag(name){ return args.includes('--'+name); }

function die(msg){ console.error(msg); process.exit(1); }

const MASTER = arg('master');
const OUT = arg('out');
if (!MASTER || !OUT) die('usage: node gemini_gen.mjs --master <episode.json> --out <dir> [--ref id=path]... [--only ...] [--port 9222]');
if (!fs.existsSync(MASTER)) die('master not found: ' + MASTER);
const master = JSON.parse(fs.readFileSync(MASTER, 'utf8'));

const OPT = {
  port: parseInt(arg('port', String(CDP_PORT)), 10),
  retries: parseInt(arg('retries', '2'), 10),
  spacing: parseInt(arg('spacing', '8000'), 10),
};
const OUT_DIR = path.resolve(OUT);
const PROMPTS_DIR = path.join(OUT_DIR, 'prompts');
const DOWNLOAD_DIR = path.join(OUT_DIR, '.gemini-dl');
const STATE = path.join(OUT_DIR, '.gemini-gen-state.json');
const LOG = path.join(OUT_DIR, '.gemini-gen.log');
const ONLY = hasFlag('only') ? arg('only').split(',').map(s=>s.trim()) : null;
const FORCE = hasFlag('force');
const DRY = hasFlag('dry');
const TARGET_SCOPE = arg('target-scope', 'panel') === 'character' ? 'character' : 'panel';
const TARGET_CHARACTER_ID = arg('character-id', '') || null;
const TARGET_LAYER_ID = arg('layer-id', '') || null;
const PROJECT_ROOT = path.resolve(arg('project-root', path.dirname(path.resolve(MASTER)) && path.basename(path.dirname(path.resolve(MASTER))) === 'master' ? path.dirname(path.dirname(path.resolve(MASTER))) : process.cwd()));

function resolveGeminiPanelReferences(panel) {
  const collected = collectPanelReferenceAssets(panel, {
    targetScope: TARGET_SCOPE,
    characterId: TARGET_CHARACTER_ID,
    layerId: TARGET_LAYER_ID
  });
  if (collected.control.length > 0) {
    const types = [...new Set(collected.control.map(c => c.control_type || 'other'))].join(', ');
    throw new Error(`Panel ${panel.id}: Gemini Web UI は Canny / Depth 等の制御画像 (${types}) に非対応です`);
  }
  const attachments = [];
  const hashes = {};
  for (const ref of collected.regular) {
    if (!isSafeProjectRelativeImagePath(ref.path)) {
      throw new Error(`Panel ${panel.id}: 不正な参照画像パスです: ${ref.path}`);
    }
    const resolved = path.resolve(PROJECT_ROOT, ref.path);
    const rel = path.relative(PROJECT_ROOT, resolved);
    if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) {
      throw new Error(`Panel ${panel.id}: 参照画像がプロジェクト外を指しています: ${ref.path}`);
    }
    if (!fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
      throw new Error(`Panel ${panel.id}: 参照画像が見つかりません: ${ref.path}`);
    }
    const sha256 = crypto.createHash('sha256').update(fs.readFileSync(resolved)).digest('hex');
    hashes[ref.id] = sha256;
    attachments.push({ ...ref, resolved_path: resolved, sha256 });
  }
  return {
    attachments,
    reference_asset_ids: attachments.map(a => a.id),
    reference_hashes: hashes
  };
}

fs.mkdirSync(OUT_DIR, {recursive:true});
fs.mkdirSync(PROMPTS_DIR, {recursive:true});
fs.mkdirSync(DOWNLOAD_DIR, {recursive:true});

function log(msg){ const line = `[${new Date().toISOString()}] ${msg}\n`; fs.appendFileSync(LOG, line); console.error(msg); }

// ---- CLI --ref id=path mapping -------------------------------------------------
const REF_MAP = {};
for (const a of args){
  if (a.startsWith('--ref ')) { const kv = a.slice(6); const eq = kv.indexOf('='); if (eq>0) REF_MAP[kv.slice(0,eq)] = path.resolve(kv.slice(eq+1)); }
}
const REF_CLAUSE = (name) => `\n【添付リファレンス】添付画像はキャラクター『${name}』の公式設定資料（3面図・表情集・ディテール付き）。外見・髪型・服装・色味・小物はこの設定資料に厳密に従ってください。`;

// ---- manifest: expand panels ---------------------------------------------------
const manifest = [];
for (const page of master.pages){
  for (const panel of page.panels){
    if (ONLY && !ONLY.includes(panel.id)) continue;
    const refs = resolveGeminiPanelReferences(panel);
    manifest.push({
      id: panel.id,
      page,
      panel,
      prompt: createPanelPrompt(master, page, panel, 'gemini', {
        targetScope: TARGET_SCOPE,
        characterId: TARGET_CHARACTER_ID,
        layerId: TARGET_LAYER_ID
      }),
      ...refs,
    });
  }
}
for (const p of manifest) {
  fs.writeFileSync(path.join(PROMPTS_DIR, p.id + '.txt'), p.prompt, 'utf8');
  fs.writeFileSync(path.join(PROMPTS_DIR, p.id + '.plan.json'), JSON.stringify({
    panel_id: p.id,
    target_scope: TARGET_SCOPE,
    target_character_id: TARGET_CHARACTER_ID,
    target_layer_id: TARGET_LAYER_ID,
    reference_asset_ids: p.reference_asset_ids,
    reference_hashes: p.reference_hashes,
    attachments: p.attachments.map(a => ({ id: a.id, path: a.path, origin: a.origin, purpose: a.purpose, ...(a.role ? { role: a.role } : {}) })),
    generation_adapter: p.attachments.length ? 'gemini_i2i' : 'gemini'
  }, null, 2), 'utf8');
}
log(`manifest: ${manifest.length} panels from ${path.basename(MASTER)}`);
if (DRY){ log('dry run: prompts written, exiting'); console.log(`dry ok: ${manifest.length} prompts -> ${PROMPTS_DIR}`); process.exit(0); }

// ---- CDP client ----------------------------------------------------------------
class CDP {
  constructor(ws){ this.ws = ws; this.id = 0; this.pending = new Map(); this.closed = false; this.events = [];
    ws.onmessage = (e)=>{ const m = JSON.parse(e.data);
      if (m.id !== undefined && this.pending.has(m.id)) { const {resolve, reject} = this.pending.get(m.id); this.pending.delete(m.id);
        if (m.error) reject(new Error(JSON.stringify(m.error))); else resolve(m.result); }
      else if (m.method) this.events.push(m); };
    ws.onclose = ()=>{ this.closed = true; for (const [,p] of this.pending){ p.reject(new Error('ws closed')); } this.pending.clear(); };
    ws.onerror = ()=>{ this.closed = true; };
  }
  send(method, params={}){ return new Promise((resolve,reject)=>{
    if (this.closed) return reject(new Error('ws closed: '+method));
    const id=++this.id;
    const timer = setTimeout(()=>{ if (this.pending.has(id)){ this.pending.delete(id); reject(new Error('CDP timeout: '+method)); } }, 25000);
    this.pending.set(id,{ resolve:(v)=>{clearTimeout(timer); resolve(v);}, reject:(e)=>{clearTimeout(timer); reject(e);} });
    try { this.ws.send(JSON.stringify({id, method, params})); } catch(e){ clearTimeout(timer); reject(e); } });
  }
}
const sleep = ms => new Promise(r=>setTimeout(r,ms));

async function getGeminiWsUrl(port){
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const pages = list.filter(t=>t.type==='page' && /gemini\.google\.com/.test(t.url));
  if(!pages.length) throw new Error('no gemini.google.com tab open on port ' + port);
  pages.sort((a,b)=>(b.url.endsWith('/app')?1:0)-(a.url.endsWith('/app')?1:0));
  return pages[0].webSocketDebuggerUrl;
}

async function openConnection(port, downloadDir){
  const wsUrl = await getGeminiWsUrl(port);
  const ws = new WebSocket(wsUrl.replace('ws://localhost','ws://127.0.0.1'));
  await new Promise((res,rej)=>{ws.onopen=res; ws.onerror=()=>rej(new Error('ws error'));});
  const cdp = new CDP(ws);
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('DOM.enable');
  try {
    const ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
    const bws = new WebSocket(ver.webSocketDebuggerUrl.replace('ws://localhost','ws://127.0.0.1'));
    await new Promise((res,rej)=>{bws.onopen=res; bws.onerror=rej;});
    await new Promise((res, rej2)=>{
      bws.onmessage=(ev)=>{ const m=JSON.parse(ev.data); if(m.id===1) res(m); };
      bws.send(JSON.stringify({id:1, method:'Browser.setDownloadBehavior', params:{behavior:'allow', downloadPath: downloadDir, eventsEnabled:false}}));
      setTimeout(()=>rej2(new Error('setDownloadBehavior timeout')), 15000);
    });
    bws.close();
  } catch(e){ log('download behavior setup failed: ' + e.message); }
  return cdp;
}

async function evaluate(cdp, expr, awaitPromise=false){
  const r = await cdp.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise });
  if (r.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  return r.result?.value;
}
function safeList(dir){ try { return fs.readdirSync(dir); } catch(e){ return []; } }

async function waitEditor(cdp){
  for (let i=0;i<60;i++){
    try{
      const r = await evaluate(cdp, `(function(){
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

async function clickTrusted(cdp, selectorExpr){
  const rect = await evaluate(cdp, `(function(){
    const el = ${selectorExpr};
    if(!el) return null;
    const r = el.getBoundingClientRect();
    return {x:r.x+r.width/2, y:r.y+r.height/2};
  })()`);
  if (!rect) throw new Error('element for trusted click not found');
  const x = Math.round(rect.x), y = Math.round(rect.y);
  await cdp.send('Input.dispatchMouseEvent', { type:'mouseMoved', x, y });
  await cdp.send('Input.dispatchMouseEvent', { type:'mousePressed', x, y, clickCount:1, button:'left' });
  await cdp.send('Input.dispatchMouseEvent', { type:'mouseReleased', x, y, clickCount:1, button:'left' });
}

const UPLOAD_BUTTON_EXPR = `Array.from(document.querySelectorAll('button')).find(b=>(b.getAttribute('aria-label')||b.textContent||'').includes('\\u30A2\\u30C3\\u30D7\\u30ED\\u30FC\\u30C9'))`;
const DL_BUTTON_EXPR = `(function(){ return Array.from(document.querySelectorAll('button,a')).find(b=>(b.getAttribute('aria-label')||'').includes('\\u30d5\\u30eb\\u30b5\\u30a4\\u30ba')); })()`;

async function attachRef(cdp, refPath, charId){
  const found = await evaluate(cdp, `!!(${UPLOAD_BUTTON_EXPR})`);
  if (!found) throw new Error('upload button not found');
  let inputObj = null;
  for (let attempt=1; attempt<=4; attempt++){
    await clickTrusted(cdp, UPLOAD_BUTTON_EXPR);
    for (let i=0;i<15;i++){
      await sleep(400);
      if (await evaluate(cdp, `document.querySelectorAll('input[type=file]').length`)) break;
    }
    inputObj = await cdp.send('Runtime.evaluate', { expression:`document.querySelector('input[type=file]')`, returnByValue:false }).then(r=>r.result?.objectId ? r.result : null).catch(()=>null);
    if (inputObj) break;
    log(`upload menu did not provide file input (attempt ${attempt}); retrying`);
    await cdp.send('Input.dispatchKeyEvent', { type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
    await cdp.send('Input.dispatchKeyEvent', { type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
    await sleep(1500);
  }
  if (!inputObj) throw new Error('file input not found in upload menu (4 attempts)');
  await cdp.send('DOM.setFileInputFiles', { files: [refPath], objectId: inputObj.objectId });
  log('reference attached (' + path.basename(refPath) + ' for ' + charId + ')');
  await sleep(2500);
  await cdp.send('Input.dispatchKeyEvent', { type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
  await cdp.send('Input.dispatchKeyEvent', { type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27, nativeVirtualKeyCode:27 });
}

async function generateOne(cdp, item){
  await cdp.send('Page.navigate', { url:'https://gemini.google.com/app?x='+Date.now() });
  await waitEditor(cdp);

  let prompt = item.prompt.replace(/[\r\n]+/g,' ');
  const charId = item.panel.visual?.character;
  if (charId && REF_MAP[charId]){
    await attachRef(cdp, REF_MAP[charId], charId);
    const char = master.characters?.find(c=>c.id===charId);
    prompt += REF_CLAUSE(char?.name || charId);
  }
  for (const ref of item.attachments ?? []){
    await attachRef(cdp, ref.resolved_path, `${ref.purpose}:${ref.origin}`);
  }

  // focus guarantee
  let focused = false;
  for (let i=0;i<4;i++){
    await clickTrusted(cdp, `document.querySelector('rich-textarea, [contenteditable="true"]')`).catch(()=>{});
    await sleep(600);
    const fo = await evaluate(cdp, `document.activeElement ? (document.activeElement.isContentEditable ? 'editable' : document.activeElement.tagName) : 'none'`);
    if (fo === 'editable') { focused = true; break; }
    log(`${item.id} focus attempt ${i+1} -> ${fo}; retrying with .focus()`);
    await evaluate(cdp, `document.querySelector('rich-textarea, [contenteditable="true"]')?.focus()`);
    await sleep(500);
    const fo2 = await evaluate(cdp, `document.activeElement ? (document.activeElement.isContentEditable ? 'editable' : document.activeElement.tagName) : 'none'`);
    if (fo2 === 'editable') { focused = true; break; }
  }
  if (!focused) throw new Error('editor never focused');

  await cdp.send('Input.insertText', { text: prompt });
  await sleep(700);
  const len = await evaluate(cdp, `document.querySelector('rich-textarea')?.innerText?.length||0`);
  if (len < 200) throw new Error('prompt not inserted (len='+len+')');
  log(`${item.id} prompt inserted (${len} chars)`);

  await cdp.send('Input.dispatchKeyEvent', { type:'keyDown', key:'Enter', code:'Enter', windowsVirtualKeyCode:13, nativeVirtualKeyCode:13 });
  await cdp.send('Input.dispatchKeyEvent', { type:'keyUp', key:'Enter', code:'Enter', windowsVirtualKeyCode:13, nativeVirtualKeyCode:13 });

  // wait for completion: last model-response img + full-size download button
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
    if (Date.now()-t0 > 120000) log(`${item.id} waiting... (${Math.round((Date.now()-t0)/1000)}s) ${lastSt}`);
  }
  const st = JSON.parse(lastSt);
  if (!(st.r && st.img && st.w > 0)) throw new Error('image not produced in time: ' + lastSt);
  log(`${item.id} generation complete (img ${st.w}px)`);

  // download
  const userDl = path.join(process.env.USERPROFILE || '', 'Downloads');
  const filesBefore = safeList(DOWNLOAD_DIR).concat(safeList(userDl));
  await evaluate(cdp, `${DL_BUTTON_EXPR}?.scrollIntoView({block:'center'}); 'scrolled'`).catch(()=>{});
  await sleep(500);
  await clickTrusted(cdp, DL_BUTTON_EXPR).catch(e=>log('download click failed: ' + e.message));
  await sleep(2500);

  let outfile = null;
  const t1 = Date.now();
  while (Date.now()-t1 < 90000){
    await sleep(1500);
    for (const dir of [DOWNLOAD_DIR, userDl]){
      const files = safeList(dir).filter(f=>!f.endsWith('.crdownload'));
      const newf = files.find(f=>!filesBefore.includes(f));
      if (newf) { outfile = path.join(dir, newf); break; }
    }
    if (outfile) break;
  }

  let saved = false;
  if (outfile){
    const rawDest = path.join(OUT_DIR, item.id + '.raw');
    try { fs.copyFileSync(outfile, rawDest); } catch(e){ log('copy failed, retrying once: ' + e.message); await sleep(4000); fs.copyFileSync(outfile, rawDest); }
    const magic = Array.from(fs.readFileSync(rawDest).subarray(0,12)).map(x=>x.toString(16).padStart(2,'0')).join(' ');
    let ext = 'bin';
    if (magic.startsWith('ff d8')) ext = 'jpg';
    else if (magic.startsWith('89 50 4e 47')) ext = 'png';
    else if (magic.startsWith('52 49 46 46')) ext = 'webp';
    const dest = path.join(OUT_DIR, item.id + '.' + ext);
    fs.renameSync(rawDest, dest);
    log(`${item.id} saved -> ${dest} [${magic}]`);
    saved = true;
  }
  if (!saved) {
    log(`${item.id} download event missed; trying Page.getResourceContent`);
    const ft = await cdp.send('Page.getFrameTree');
    const frameId = ft.frameTree.frame.id;
    const src = await evaluate(cdp, `(function(){const im=document.querySelectorAll('model-response img'); return im.length?im[im.length-1].src:'';})()`);
    if (src && !src.startsWith('blob:')) {
      const res = await cdp.send('Page.getResourceContent', { frameId, url: src });
      const b64 = res.base64Encoded ? res.content : Buffer.from(res.content, 'binary').toString('base64');
      fs.writeFileSync(path.join(OUT_DIR, item.id + '.bin'), Buffer.from(b64, 'base64'));
      log(`${item.id} saved via getResourceContent`);
      return;
    }
    const dataUrl = await evaluate(cdp, `(async ()=>{
      const imgs = Array.from(document.querySelectorAll('model-response img'));
      if(!imgs.length) return '';
      const img = imgs[imgs.length-1];
      try {
        if(img.src.startsWith('blob:')){
          const blob = await (await fetch(img.src)).blob();
          return await new Promise(res=>{ const fr=new FileReader(); fr.onload=()=>res(fr.result); fr.readAsDataURL(blob); });
        }
        const c = document.createElement('canvas');
        c.width = img.naturalWidth; c.height = img.naturalHeight;
        c.getContext('2d').drawImage(img, 0, 0);
        return c.toDataURL('image/png');
      } catch(e){ return 'ERR:'+e.message; } })()`, true);
    if (!dataUrl || dataUrl.startsWith('ERR:')) throw new Error('fallbacks exhausted: ' + (dataUrl||'no img'));
    const m = /^data:image\/(\w+);base64,(.+)$/.exec(dataUrl);
    if (!m) throw new Error('unexpected image data');
    fs.writeFileSync(path.join(OUT_DIR, item.id + '.' + (m[1]==='jpeg'?'jpg':m[1])), Buffer.from(m[2], 'base64'));
    log(`${item.id} saved via DOM fetch`);
  }
}

// ---- main -----------------------------------------------------------------------
async function main(){
  let state = fs.existsSync(STATE) ? JSON.parse(fs.readFileSync(STATE,'utf8')) : {done:{}};
  let cdp = null;
  async function ensureConnection(){
    if (cdp && !cdp.closed) { try { await cdp.send('Runtime.evaluate', { expression:'1', returnByValue:true }); return; } catch(e){ log('connection dead: ' + e.message); } }
    if (cdp) { try { cdp.ws.close?.(); } catch(e){} }
    cdp = await openConnection(OPT.port, DOWNLOAD_DIR);
    log('connection (re)established');
  }
  const run = async (p, pass) => {
    try {
      log(`=== ${p.id} start${pass?` (retry ${pass})`:''}`);
      await ensureConnection();
      await generateOne(cdp, p);
      state.done[p.id] = {ok:true, ts:Date.now()};
      log(`=== ${p.id} OK`);
    } catch(e){
      log(`=== ${p.id} FAILED${pass?` (retry ${pass})`:''}: ${e.message}`);
      state.done[p.id] = {ok:false, error:e.message, ts:Date.now()};
      try { const shot = await cdp.send('Page.captureScreenshot', { format:'jpeg', quality:60 });
        fs.writeFileSync(path.join(OUT_DIR, '.debug-' + p.id + (pass?`-retry${pass}`:'') + '.jpg'), Buffer.from(shot.data, 'base64'));
      } catch(e2){}
    }
    fs.writeFileSync(STATE, JSON.stringify(state,null,2));
    await sleep(OPT.spacing);
  };

  for (const p of manifest){
    if (ONLY && !ONLY.includes(p.id)) continue;
    const done = state.done[p.id]?.ok && !FORCE;
    if (done && !(ONLY)) { log(`skip ${p.id} (done)`); continue; }
    await run(p, 0);
  }
  for (let pass=1; pass<=OPT.retries; pass++){
    const remaining = manifest.filter(p=>(!ONLY || ONLY.includes(p.id)) && !state.done[p.id]?.ok);
    if (!remaining.length) break;
    log(`--- retry pass ${pass} (${remaining.length} panels remaining) ---`);
    for (const p of remaining) await run(p, pass);
  }
  const failed = manifest.filter(p=>(!ONLY || ONLY.includes(p.id)) && !state.done[p.id]?.ok).map(p=>p.id);
  log(failed.length ? `ALL FINISHED with ${failed.length} failures: ${failed.join(' ')}` : 'ALL FINISHED');
}
main().catch(e=>{ log('FATAL: '+(e.stack||e.message)); process.exit(1); });
