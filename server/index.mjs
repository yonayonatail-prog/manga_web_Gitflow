import http from 'node:http';
import { spawn } from 'node:child_process';
import { existsSync, readdirSync } from 'node:fs';
import { readFile, writeFile, mkdir, rename, readdir, copyFile, stat } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import { resolve, dirname, join, basename, extname, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { validateMaster, stableJSON } from '../shared/model.mjs';
import { inspectPNG } from './png.mjs';
import { zip } from './zip.mjs';
import { exportViewer } from '../scripts/export.mjs';

const ROOT=resolve(dirname(fileURLToPath(import.meta.url)),'..');
const PROJECT=process.env.MANGA_PROJECT_DIR?resolve(process.env.MANGA_PROJECT_DIR):ROOT;
const DATA=join(PROJECT,'.manga'),MASTER=join(PROJECT,'master/script.json'),BUILD=join(PROJECT,'build'),CONFIG=join(PROJECT,'config/builder.json');
const hash=value=>createHash('sha256').update(typeof value==='string'?value:stableJSON(value)).digest('hex');
async function readJSON(file,fallback=null){try{return JSON.parse(await readFile(file,'utf8'));}catch(e){if(e.code==='ENOENT')return fallback;throw e;}}
async function atomicJSON(file,value){await mkdir(dirname(file),{recursive:true});const tmp=file+'.'+randomUUID()+'.tmp';await writeFile(tmp,JSON.stringify(value,null,2));await rename(tmp,file);}
function pythonExecutable(){
  if(process.env.PYTHON)return process.env.PYTHON;
  if(process.platform==='win32') {
    const bundled=process.env.USERPROFILE&&join(process.env.USERPROFILE,'.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe');
    if(bundled&&existsSync(bundled))return bundled;
    const home=process.env.LOCALAPPDATA;
    const parent=home&&join(home,'Python');
    if(parent&&existsSync(parent))for(const dir of readdirSync(parent).sort().reverse()){const candidate=join(parent,dir,'python.exe');if(existsSync(candidate))return candidate;}
    return 'python';
  }
  return 'python3';
}
const PYTHON=pythonExecutable();
function python(args,onData){return new Promise((resolveResult,reject)=>{
  const child=spawn(PYTHON,[join(ROOT,'build.py'),MASTER,'--output',BUILD,'--config',CONFIG,...args],{cwd:ROOT,windowsHide:true,env:{...process.env,PYTHONIOENCODING:'utf-8'}});
  let output='',error='';child.stdout.on('data',chunk=>{output+=chunk.toString();onData?.(chunk.toString());});child.stderr.on('data',chunk=>error+=chunk.toString());
  child.on('error',reject);child.on('close',code=>code===0?resolveResult(output):reject(new Error(error.trim()||'Builder failed ('+code+')')));
});}
let busy=false,job={running:false,error:null},cachedPlan=null;
async function refreshPlan(){cachedPlan=JSON.parse(await python(['--plan']));return cachedPlan;}
async function state(){
  const [master,manifest,settings,history,head,status]=await Promise.all([readJSON(MASTER),readJSON(join(BUILD,'build_manifest.json'),{panels:{}}),readJSON(CONFIG),readJSON(join(DATA,'history.json'),[]),readJSON(join(DATA,'head.json')),readJSON(join(BUILD,'status.json'),{})]);
  const activeStatus=busy&&status.started_at<job.started_at?job:status;
  return {master,manifest,settings,history,head,plan:cachedPlan,job:busy?{...activeStatus,running:true,error:activeStatus.error??null}:{...status,...job,running:false}};
}
async function createRevision(master,message,restoreManifest=null){
  validateMaster(master);
  const current=await readJSON(MASTER),oldHead=await readJSON(join(DATA,'head.json'));
  if(current&&oldHead&&hash(master)===hash(current)&&!restoreManifest)throw new Error('正本に変更がありません');
  // The current source revision keeps its completed artifact snapshot.
  if(oldHead){const oldManifest=await readJSON(join(BUILD,'build_manifest.json'),{panels:{}});await atomicJSON(join(DATA,'revisions',oldHead.id,'manifest.json'),oldManifest);}
  const history=await readJSON(join(DATA,'history.json'),[]);
  const revision={id:hash({master,parent:oldHead?.id,time:Date.now(),salt:randomUUID()}).slice(0,12),number:history.length+1,parent:oldHead?.id??null,message:message.trim()||'正本を更新',created_at:new Date().toISOString(),source_hash:hash(master)};
  await atomicJSON(join(DATA,'revisions',revision.id,'master.json'),master);
  await atomicJSON(join(DATA,'revisions',revision.id,'manifest.json'),restoreManifest??await readJSON(join(BUILD,'build_manifest.json'),{panels:{}}));
  await atomicJSON(MASTER,master);
  if(restoreManifest)await atomicJSON(join(BUILD,'build_manifest.json'),restoreManifest);
  await atomicJSON(join(DATA,'history.json'),[revision,...history]);await atomicJSON(join(DATA,'head.json'),revision);
  await refreshPlan();return revision;
}
function startBuild(args){
  if(busy)throw new Error('ビルド中です。完了してから操作してください');
  busy=true;job={running:true,error:null,started_at:Date.now()/1000,events:[]};
  (async()=>{
    try {
      const head=await readJSON(join(DATA,'head.json'));
      await python(['--revision',head.id,...args]);
      await atomicJSON(join(DATA,'revisions',head.id,'manifest.json'),await readJSON(join(BUILD,'build_manifest.json')));
      job={running:false,error:null,finished_at:Date.now()/1000};
    }catch(error){job={running:false,error:error.message,finished_at:Date.now()/1000};}
    finally{try{await refreshPlan();}catch(error){job.error=error.message;}busy=false;}
  })();
}
function validateSettings(settings){
  if(!['mock','comfy'].includes(settings.mode))throw new Error('modeはmock / comfyを指定してください');
  for(const value of [settings.comfy_url,settings.planner?.api_base].filter(Boolean)){const url=new URL(value);if(!['http:','https:'].includes(url.protocol))throw new Error('接続先はHTTP/HTTPSで指定してください');}
  if(settings.planner?.enabled&&(!settings.planner.model||!settings.planner.api_base))throw new Error('Plannerにapi_base / modelが必要です');
  for(const spec of [...Object.values(settings.workflows??{}),...Object.values(settings.characters??{})]) {
    if(!spec||!spec.workflow||typeof spec.bindings!=='object'||(!spec.outputs&&!spec.output_node))throw new Error('workflow / bindings / outputs が必要です');
    if(typeof spec.workflow==='string'){const file=resolve(ROOT,spec.workflow);if(!file.startsWith(ROOT+sep))throw new Error('workflowはプロジェクト内のファイルを指定してください');if(!existsSync(file))throw new Error('workflowファイルがありません: '+spec.workflow);}
  }
  return settings;
}
async function body(req){let length=0;const chunks=[];for await(const chunk of req){length+=chunk.length;if(length>24*1024*1024)throw new Error('ファイルは24MB以内にしてください');chunks.push(chunk);}return Buffer.concat(chunks);}
function send(res,data,code=200){res.writeHead(code,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify(data));}
function safePath(base,path){const file=resolve(base,'.'+path);if(file!==base&&!file.startsWith(base+sep))throw new Error('Invalid path');return file;}
const TYPES={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8','.json':'application/json; charset=utf-8','.png':'image/png','.svg':'image/svg+xml'};
async function serveFile(res,file){const content=await readFile(file);res.writeHead(200,{'Content-Type':TYPES[extname(file)]??'application/octet-stream','Cache-Control':'no-cache','X-Content-Type-Options':'nosniff'});res.end(content);}
async function collectFiles(dir,prefix=''){const files={};for(const entry of await readdir(dir,{withFileTypes:true})){const name=prefix+entry.name;if(entry.isDirectory())Object.assign(files,await collectFiles(join(dir,entry.name),name+'/'));else files[name]=await readFile(join(dir,entry.name));}return files;}
async function route(req,res){
  const url=new URL(req.url,'http://localhost');const path=decodeURIComponent(url.pathname);
  if(req.method==='POST') {
    const origin=req.headers.origin;
    if(origin&&new URL(origin).host!==req.headers.host)return send(res,{error:'Origin mismatch'},403);
    if(busy)return send(res,{error:'ビルド中です。完了してから操作してください'},409);
  }
  if(path==='/api/state'&&req.method==='GET')return send(res,await state());
  if(path==='/api/commit'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString());validateMaster(data.master);
    for(const page of data.master.pages)for(const p of page.panels)for(const file of [p.asset?.file,p.background?.file,...(p.layers??[]).map(layer=>layer.asset),...(p.sfx??[]).map(item=>item.image)].filter(Boolean))if(!existsSync(join(BUILD,'assets',basename(file))))throw new Error('素材が見つかりません: '+file);
    await createRevision(data.master,data.message??'正本を更新');return send(res,await state());
  }
  if(path==='/api/restore'&&req.method==='POST'){
    const {id}=JSON.parse((await body(req)).toString());if(!/^[a-f0-9]{12}$/.test(id))throw new Error('Revision ID invalid');
    const master=await readJSON(join(DATA,'revisions',id,'master.json'));if(!master)throw new Error('リビジョンがありません');
    await createRevision(master,`復元: ${id}`,await readJSON(join(DATA,'revisions',id,'manifest.json'),{panels:{}}));return send(res,await state());
  }
  if(path==='/api/revision'&&req.method==='GET'){
    const id=url.searchParams.get('id');if(!/^[a-f0-9]{12}$/.test(id??''))throw new Error('Invalid revision');return send(res,await readJSON(join(DATA,'revisions',id,'master.json')));
  }
  if(path==='/api/build'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString()),args=[];
    if(data.panel)args.push('--panel',String(data.panel));if(data.from)args.push('--from',String(data.from));if(data.force)args.push('--force');if(data.planner_only)args.push('--planner-only');
    startBuild(args);return send(res,{started:true},202);
  }
  if(path==='/api/settings'&&req.method==='POST'){
    const settings=validateSettings(JSON.parse((await body(req)).toString()));await atomicJSON(CONFIG,settings);await refreshPlan();return send(res,await state());
  }
  if(path==='/api/local-config'&&req.method==='GET')return send(res,await readJSON(join(ROOT,'config/local.json'),{}));
  if(path==='/api/connection'&&req.method==='POST'){
    const {comfy_url}=JSON.parse((await body(req)).toString());const base=new URL(comfy_url);if(!['http:','https:'].includes(base.protocol))throw new Error('HTTP/HTTPS required');
    const response=await fetch(new URL('/object_info',base),{signal:AbortSignal.timeout(8000)});if(!response.ok)throw new Error('ComfyUI HTTP '+response.status);
    const catalog=await response.json(),names=Object.keys(catalog);return send(res,{connected:true,node_count:names.length,sam:names.filter(n=>/SAM3_Detect|Sam2Segmentation/.test(n)),line:names.filter(n=>/AnyLine/.test(n))});
  }
  if(path==='/api/asset'&&req.method==='POST'){
    const bytes=await body(req),info=inspectPNG(bytes,url.searchParams.get('role')!=='background'),name='manual_'+hash(bytes.toString('base64')).slice(0,20)+'.png';
    await mkdir(join(BUILD,'assets'),{recursive:true});await writeFile(join(BUILD,'assets',name),bytes);return send(res,{file:'/assets/'+name,...info});
  }
  if(path==='/api/export'&&req.method==='GET'){
    if(busy)throw new Error('ビルド完了後に書き出してください');
    if(cachedPlan?.dirty_count)throw new Error('正本の変更をビルドしてから書き出してください');
    const master=await readJSON(MASTER),manifest=await readJSON(join(BUILD,'build_manifest.json'));
    await exportViewer(master,manifest,join(BUILD,'assets'),join(BUILD,'viewer'));
    const files=await collectFiles(join(BUILD,'viewer'));
    files['README.txt']='Web漫画成果物。python -m http.server 9000 でこのフォルダを配信し http://localhost:9000 を開く。キャラクターPNGにはアルファ付き、台詞はmaster.jsonとHTML内に保持。';
    const zipped=zip(files);res.writeHead(200,{'Content-Type':'application/zip','Content-Disposition':'attachment; filename="manga-artifact.zip"'});return res.end(zipped);
  }
  if(path.startsWith('/assets/'))return serveFile(res,safePath(join(BUILD,'assets'),path.slice(7)));
  if(path==='/live'||path.startsWith('/live/'))return serveFile(res,safePath(join(BUILD,'live/viewer'),path==='/live'||path==='/live/'?'/index.html':path.slice(5)));
  if(path.startsWith('/viewer/'))return serveFile(res,safePath(join(BUILD,'viewer'),path.slice(7)==='/'?'/index.html':path.slice(7)));
  if(path.startsWith('/shared/'))return serveFile(res,safePath(join(ROOT,'shared'),path.slice(7)));
  if(path.startsWith('/api/'))return send(res,{error:'Not found'},404);
  return serveFile(res,safePath(join(ROOT,'public'),path==='/'?'/index.html':path));
}
await mkdir(DATA,{recursive:true});await mkdir(BUILD,{recursive:true});
if(!existsSync(CONFIG))await atomicJSON(CONFIG,await readJSON(join(ROOT,'config/builder.json')));
if(!existsSync(join(DATA,'head.json'))){
  const sample=await readJSON(MASTER)??await readJSON(join(ROOT,'examples/master.json'));
  sample.locales??={en:{d001_01:'Hey, Ren.\nCan we talk\nfor a minute?',d001_02:'Of course.\nWhat is it?',d001_03:'I have always…'}};
  await createRevision(sample,'はじめの正本 · 放課後、まだ言えない。');
}
await refreshPlan();
if(!existsSync(join(BUILD,'build_manifest.json'))) {
  console.log('Building first demo…');const head=await readJSON(join(DATA,'head.json'));await python(['--mock','--revision',head.id]);
  await atomicJSON(join(DATA,'revisions',head.id,'manifest.json'),await readJSON(join(BUILD,'build_manifest.json')));await refreshPlan();
}
const port=Number(process.env.PORT??4173),host=process.env.HOST??'127.0.0.1';
const server=http.createServer((req,res)=>{route(req,res).catch(error=>{if(error.code==='ENOENT')send(res,{error:'Not found'},404);else send(res,{error:error.message},400);});});
server.listen(port,host,()=>console.log(`Manga Gitflow Studio: http://${host}:${port}\nPython: ${PYTHON}`));
server.on('error',error=>{console.error(error.message);process.exitCode=1;});
