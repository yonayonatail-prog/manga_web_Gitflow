import http from 'node:http';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { readFile, writeFile, mkdir, rename, readdir, copyFile, stat, appendFile, unlink } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import { resolve, dirname, join, basename, extname, sep, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { validateMaster, stableJSON } from '../shared/model.mjs';
import { sameDraftBase, validateWorkingDraft, WORKING_DRAFT_SCHEMA } from '../shared/working-draft.mjs';
import { extractExplicitDirectionNotes } from '../shared/semantic-diff.mjs';
import { inspectPNG } from './png.mjs';
import { zip } from './zip.mjs';
import { listTrainingDatasets, trainingZip, setWorkflowLora } from './comfy-studio.mjs';
import { exportViewer } from '../scripts/export.mjs';
import {
  applyMaskCutoutWithPython,
  readGenerationHistory,
  resolveProjectAssetPath,
  resolvePythonExecutable,
  saveUploadedReferenceAsset,
  syncBlenderPoseReferences,
  validateMasterReferenceFiles
} from './reference-assets.mjs';
import { generatePanelWithAdapter } from './generation-adapters.mjs';
import {
  readPanelVisualPlanState,
  rebuildLearningReports,
  saveManualVisualPlan
} from './visual-plan-store.mjs';
import { MAX_AUDIO_BYTES, loadEnvFiles, resolveWhisperConfig, transcribeAudio } from './transcribe.mjs';
import {
  APPROVAL_SYNC_SCHEMA,
  buildPendingApprovalView,
  clearPendingApprovalFiles,
  findMatchingCommittedSync,
  listApprovalSyncRecords,
  readApprovalSyncRecord,
  readPendingApproval,
  recoverApprovalJournal,
  sanitizeApprovalId,
  summarizeApprovalSync,
  writeApprovalSyncRecord,
} from './approval-journal.mjs';

const ROOT=resolve(dirname(fileURLToPath(import.meta.url)),'..');
const PROJECT=process.env.MANGA_PROJECT_DIR?resolve(process.env.MANGA_PROJECT_DIR):ROOT;
loadEnvFiles([join(PROJECT,'.env'),join(ROOT,'.env')]);
const DATA=join(PROJECT,'.manga'),MASTER=join(PROJECT,'master/script.json'),BUILD=join(PROJECT,'build'),CONFIG=join(PROJECT,'config/builder.json'),LOCAL_CONFIG=join(PROJECT,'config/local.json');
const WORKING_DRAFT=join(DATA,'working-draft.json');
const SHEETS_SYNC_REQUESTS_DIR=join(DATA,'sheets-sync-requests');
const HISTORY_DIR=join(PROJECT,'history'),EDITS_LOG=join(HISTORY_DIR,'edits.jsonl'),LEARNING_DIR=join(PROJECT,'learning'),DIFF_REPORT=join(LEARNING_DIR,'diff_report.json'),SKILL_CANDIDATES=join(LEARNING_DIR,'skill_candidates.json');
const QA_MOCK=join(BUILD,'qa-mock'),QA_COMFY=join(BUILD,'qa-comfy');
const POSES_DIR=join(PROJECT,'master/poses'),POSES_STAGING_DIR=join(POSES_DIR,'staging');
const POSE_COMMITS_FILE=join(DATA,'pose_commits.json');
const LOG_TARGETS={build:{label:'Studio Build',dir:BUILD},mock:{label:'QA Mock',dir:QA_MOCK},comfy:{label:'QA Comfy',dir:QA_COMFY}};
const rel=path=>relative(PROJECT,path).split(sep).join('/')||'.';
const hash=value=>createHash('sha256').update(typeof value==='string'?value:stableJSON(value)).digest('hex');
async function readJSON(file,fallback=null){try{return JSON.parse(await readFile(file,'utf8'));}catch(e){if(e.code==='ENOENT')return fallback;throw e;}}
async function atomicJSON(file,value){
  await mkdir(dirname(file),{recursive:true});
  const tmp=file+'.'+randomUUID()+'.tmp';
  try{
    await writeFile(tmp,JSON.stringify(value,null,2));
    await rename(tmp,file);
  }catch(error){
    await unlink(tmp).catch(()=>{});
    throw error;
  }
}
function sourceBase(master, head) {
  return {base_revision:head?.id??null,base_source_hash:master?hash(master):null};
}
async function readSourceBase() {
  const [master,head]=await Promise.all([readJSON(MASTER),readJSON(join(DATA,'head.json'))]);
  return sourceBase(master,head);
}
async function readWorkingDraft() {
  const draft=await readJSON(WORKING_DRAFT);
  if(draft!==null){
    validateWorkingDraft(draft);
    if(draft.schema_version!==WORKING_DRAFT_SCHEMA||!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(draft.version??'')
      ||typeof draft.saved_at!=='string'||!Number.isFinite(Date.parse(draft.saved_at))){
      throw new Error('保存済み作業データの形式が不正です');
    }
  }
  return draft;
}
function draftConflict(message, code='DRAFT_CONFLICT') {
  return Object.assign(new Error(message),{statusCode:409,code});
}
function triggerTestFault(stage) {
  if (process.env.MGF_ALLOW_TEST_FAULTS === '1' && process.env.MGF_TEST_FAULT_STAGE === stage) {
    process.exit(99);
  }
}
async function checkWorkingDraft(input, expectedVersion) {
  const existing=await readWorkingDraft();
  const base=await readSourceBase();
  if(!sameDraftBase(input,base)||(existing&&!sameDraftBase(existing,base))){
    throw draftConflict('正本が更新されました。作業データを保持しています。');
  }
  if(expectedVersion!==(existing?.version??null)){
    throw draftConflict('別の画面で作業保存が更新されました。');
  }
  return existing;
}
// Serialize checks and writes with all Studio operations that can advance HEAD.
const sourceWriteRoutes=new Set(['/api/draft','/api/draft/archive','/api/commit','/api/restore','/api/poses/commit','/api/build','/api/approval/approve','/api/approval/reject','/api/approval/sync']);
let sourceQueue=Promise.resolve();
async function scheduleRoute(req,res){
  const path=decodeURIComponent(new URL(req.url,'http://localhost').pathname);
  if(!((req.method==='POST'&&sourceWriteRoutes.has(path))
    ||(req.method==='GET'&&['/api/state','/api/draft','/api/approval/sync'].includes(path))))return route(req,res);
  const pending=sourceQueue.then(()=>route(req,res));
  sourceQueue=pending.catch(()=>{});
  return pending;
}
const PYTHON=resolvePythonExecutable();
function getSecretEnvValues(){return Object.entries(process.env).filter(([key,value])=>value&&value.length>=6&&/(KEY|TOKEN|SECRET|PASSWORD|AUTH|CREDENTIAL)/i.test(key)).map(([,value])=>value).sort((a,b)=>b.length-a.length);}
function sanitizeText(value,limit=4000){
  let text=String(value??'');
  for(const secret of getSecretEnvValues())text=text.split(secret).join('[REDACTED]');
  text=text.replace(/\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/gi,'$1 [REDACTED]');
  text=text.replace(/((?:api[_-]?key|access[_-]?token|token|secret|password|authorization|auth)[\"']?\s*[=:]\s*)[^\s&,;\"'}]+/gi,'$1[REDACTED]');
  text=text.replace(/([?&](?:api[_-]?key|key|token|access_token|auth|signature|sig)=)[^&\s]+/gi,'$1[REDACTED]');
  text=text.replace(/\b(?:sk-[A-Za-z0-9_-]{8,}|hf_[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|AKIA[0-9A-Z]{16})\b/g,'[REDACTED]');
  text=text.trim();
  return text.length>limit?text.slice(0,limit)+'…':text;
}
function sanitizeValue(value,depth=0){
  if(depth>8)return '[truncated]';
  if(typeof value==='string')return sanitizeText(value,2000);
  if(Array.isArray(value))return value.slice(-100).map(item=>sanitizeValue(item,depth+1));
  if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).slice(0,80).map(([key,item])=>[key,sanitizeValue(item,depth+1)]));
  return value;
}
function runPython(args,{output=BUILD,config=CONFIG,master=MASTER,onStdout}={}){return new Promise(resolveResult=>{
  const child=spawn(PYTHON,[join(ROOT,'build.py'),master,'--output',output,'--config',config,...args],{cwd:ROOT,windowsHide:true,env:{...process.env,MANGA_PROJECT_DIR:PROJECT,PYTHONIOENCODING:'utf-8'}});
  let outputText='',errorText='';child.stdout.on('data',chunk=>{const text=chunk.toString();outputText+=text;onStdout?.(text);});child.stderr.on('data',chunk=>{errorText+=chunk.toString();});
  child.on('error',error=>resolveResult({code:null,stdout:outputText,stderr:errorText+'\n'+error.message,spawnError:true}));
  child.on('close',code=>resolveResult({code,stdout:outputText,stderr:errorText}));
});}
function builderError(result,fallback='Builder failed'){
  const message=sanitizeText(result.stderr||result.stdout||`${fallback} (${result.code??'spawn error'})`);
  const error=new Error(message);error.exitCode=result.code??null;return error;
}
async function python(args,options){const result=await runPython(args,options);if(result.code!==0)throw builderError(result);return result.stdout;}
let busy=false,job={running:false,error:null},cachedPlan=null;
let writingSettings=false;
async function refreshPlan(){cachedPlan=JSON.parse(await python(['--plan']));return cachedPlan;}
function parseJSONOutput(text){
  const trimmed=String(text??'').trim();if(!trimmed)throw new Error('Builder returned empty output');
  try{return JSON.parse(trimmed);}catch{}
  const lines=trimmed.split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
  for(let index=lines.length-1;index>=0;index--){try{return JSON.parse(lines[index]);}catch{}}
  const start=trimmed.indexOf('{'),end=trimmed.lastIndexOf('}');
  if(start>=0&&end>start)return JSON.parse(trimmed.slice(start,end+1));
  throw new Error('Builder output was not JSON');
}
function lastOutputLine(text){return String(text??'').trim().split(/\r?\n/).map(line=>line.trim()).filter(Boolean).at(-1)??'';}
function panelRecord(master,id){for(const page of master?.pages??[])for(const panel of page.panels??[])if(panel.id===id)return {page,panel};return null;}
function collectAssetPaths(value,result=new Set()){
  if(typeof value==='string'){
    if(value.startsWith('/assets/')){
      const name=value.slice(8);
      if(!/^[A-Za-z0-9_.-]+$/.test(name)||name==='.'||name==='..')throw new Error('不正な素材パスです: '+sanitizeText(value,200));
      result.add(name);
    }
  }else if(Array.isArray(value)){
    for(const item of value)collectAssetPaths(item,result);
  }else if(value&&typeof value==='object'){
    for(const item of Object.values(value))collectAssetPaths(item,result);
  }
  return result;
}
async function copyAssetInputs(value,outputDir){
  const names=collectAssetPaths(value);
  if(!names.size)return [];
  const sourceDir=join(BUILD,'assets'),targetDir=join(outputDir,'assets'),missing=[];
  for(const name of [...names].sort()){
    const source=join(sourceDir,name);
    if(!existsSync(source)){missing.push('/assets/'+name);continue;}
    await mkdir(targetDir,{recursive:true});
    await copyFile(source,join(targetDir,name));
  }
  if(missing.length){
    const error=new Error(`必要な素材が build/assets にありません: ${missing.slice(0,8).join(', ')}${missing.length>8?` ほか${missing.length-8}件`:''}。正本とrevisionは変更していません。素材を配置してから再実行してください。`);
    error.code='MISSING_ASSETS';throw error;
  }
  return [...names];
}
function assertLocalUrl(value,label){
  let url;try{url=new URL(value);}catch{throw new Error(label+'が不正です');}
  if(!['http:','https:'].includes(url.protocol))throw new Error(label+'はHTTP/HTTPSで指定してください');
  const host=url.hostname.replace(/^\[|\]$/g,'').toLowerCase();
  if(!['127.0.0.1','localhost','::1'].includes(host))throw new Error(label+'はローカル（127.0.0.1 / localhost / ::1）を指定してください');
}
function workflowSpecFor(settings,stage,panel){
  if(stage==='raw'&&settings.characters?.[panel?.visual?.character])return settings.characters[panel.visual.character];
  return settings.workflows?.[stage];
}
function workflowFileFor(spec,label){
  if(!spec||typeof spec.bindings!=='object'||(!spec.outputs&&!spec.output_node))throw new Error(label+': workflow / bindings / outputs が必要です');
  if(typeof spec.workflow!=='string')return null;
  const file=resolve(ROOT,spec.workflow);
  if(!file.startsWith(ROOT+sep))throw new Error(label+': workflowはプロジェクト内のファイルを指定してください');
  if(!existsSync(file))throw new Error(label+': workflowファイルがありません: '+spec.workflow);
  return file;
}
function assertNoPaidNodes(workflow,label){
  const forbidden=new Set(['api_key','api_key_comfy_org','auth_token_comfy_org','comfy_org_api_key','openai_api_key','anthropic_api_key','api_node','is_api_node']);
  const visit=(node,path)=>{
    if(!node||typeof node!=='object')return;
    if(Array.isArray(node)){node.forEach((item,index)=>visit(item,`${path}[${index}]`));return;}
    for(const [key,value] of Object.entries(node)){
      const lower=key.toLowerCase();
      if(forbidden.has(lower)&&value!==false&&value!==null&&value!==undefined&&value!==''&&value!==0)throw new Error(`${label}: 外部APIノードの可能性がある設定があります (${path}.${key})`);
      if(lower==='class_type'&&typeof value==='string'&&/(^|[_\s.-])(api|cloud)([_\s.-]|$)|comfy[._-]?org/i.test(value))throw new Error(`${label}: 外部API/クラウドノードは使用できません: ${value}`);
      visit(value,path?path+'.'+key:key);
    }
  };
  visit(workflow,'workflow');
}
async function validateComfyConfig(settings,master,panel){
  if(!settings||typeof settings!=='object')throw new Error('config/local.json がありません。ローカルComfyUI用の設定を用意してください');
  if(settings.mode!=='comfy')throw new Error('Comfy QAには config/local.json の mode: "comfy" が必要です（mockへの自動フォールバックはしません）');
  assertLocalUrl(settings.comfy_url,'ComfyUI URL');
  if(settings.planner?.enabled)throw new Error('Comfy QAでは planner.enabled を false にしてください（外部課金サービスの誤接続を防ぎます）');
  const configured=[...Object.entries(settings.workflows??{}).map(([stage,spec])=>[`workflow ${stage}`,spec]),...Object.entries(settings.characters??{}).map(([id,spec])=>[`character ${id}`,spec])];
  for(const [label,spec] of configured){
    const inline=spec&&typeof spec.workflow==='object'&&spec.workflow!==null?spec.workflow:null;
    if(inline){if(Array.isArray(inline)||'nodes' in inline)throw new Error(`${label}: ComfyUIの「Export (API)」形式のworkflowを指定してください`);assertNoPaidNodes(inline,label);}
    const file=workflowFileFor(spec,label);
    if(file){let workflow;try{workflow=JSON.parse(await readFile(file,'utf8'));}catch(error){throw new Error(`${label}: workflow JSONを読み込めません: ${error.message}`);}if(!workflow||typeof workflow!=='object'||Array.isArray(workflow)||'nodes' in workflow)throw new Error(`${label}: ComfyUIの「Export (API)」形式のworkflowを指定してください`);assertNoPaidNodes(workflow,label);}
  }
  const required=new Set();
  if(!panel.asset?.locked){required.add('raw');required.add('line');required.add('segment');}
  if(!panel.background?.file&&panel.background?.prompt)required.add('background');
  for(const stage of required){const spec=workflowSpecFor(settings,stage,panel);if(!spec)throw new Error(`選択コマに必要な ${stage} workflow がありません`);}
  return settings;
}
async function readLogs(targetName){
  const target=LOG_TARGETS[targetName];if(!target)throw new Error('Invalid log target');
  const [status,manifest,head]=await Promise.all([readJSON(join(target.dir,'status.json'),{}),readJSON(join(target.dir,'build_manifest.json')),readJSON(join(DATA,'head.json'))]);
  let raw=null;try{raw=await readFile(join(target.dir,'events.jsonl'),'utf8');}catch(error){if(error.code!=='ENOENT')throw error;}
  const fileEvents=[];
  if(raw)for(const line of raw.split(/\r?\n/)){const trimmed=line.trim();if(!trimmed)continue;try{const item=JSON.parse(trimmed);if(item&&typeof item==='object')fileEvents.push(item);}catch{}}
  const statusEvents=Array.isArray(status.events)?status.events:[],active=job.running&&job.outputDir===target.dir&&['rebuild','mock','comfy'].includes(job.operation);
  const events=(statusEvents.length?statusEvents:fileEvents.slice(-100)).slice(-100).map(item=>sanitizeValue(item));
  let logState='current',staleReason=null;
  if(active)logState='live';
  else if(!raw&&!Object.keys(status).length&&!manifest){logState='missing';staleReason='events.jsonl / status.json / build_manifest.json がありません';}
  else if(!manifest){logState='stale';staleReason='build_manifest.json がありません';}
  else if(head?.id&&manifest.source_revision!==head.id){logState='stale';staleReason=`出力の source_revision ${manifest.source_revision??'不明'} が現在の head ${head.id} と一致しません`;}
  else if(!raw&&!statusEvents.length){logState='stale';staleReason='events.jsonl がありません';}
  let age=null;try{const info=await stat(join(target.dir,'events.jsonl'));age=Math.max(0,Date.now()/1000-info.mtimeMs/1000);}catch{if(typeof status.finished_at==='number')age=Math.max(0,Date.now()/1000-status.finished_at);}
  const error=(active?job.error:null)??status.error??null;
  return {target:targetName,label:target.label,output:rel(target.dir),state:logState,stale_reason:staleReason,log_exists:raw!==null,status_exists:Object.keys(status).length>0,manifest_exists:Boolean(manifest),source_revision:manifest?.source_revision??null,head_revision:head?.id??null,event_count:fileEvents.length,events_source:statusEvents.length?'status.json':'events.jsonl',events,running:active,stage:active?job.stage??null:status.stage??null,panel:active?job.panel??null:status.panel_id??null,error:error?sanitizeText(error):null,started_at:active?job.started_at??null:status.started_at??null,finished_at:status.finished_at??null,age_seconds:age};
}
function sanitizeEvents(events){return (Array.isArray(events)?events:[]).slice(-100).map(item=>sanitizeValue(item));}
async function jobView(modeFallback){
  const outputDir=job.outputDir??BUILD,status=await readJSON(join(outputDir,'status.json'),{});
  const statusFresh=typeof status.started_at==='number'&&(!job.started_at||status.started_at>=job.started_at-1);
  const running=busy,events=statusFresh&&Array.isArray(status.events)?status.events:job.events??[];
  const stage=running?(statusFresh?status.stage??job.stage:job.stage):(job.stage??(statusFresh?status.stage:null));
  const panel=job.operation!==undefined?job.panel??null:(statusFresh?status.panel_id:null)??null;
  const error=job.error??(statusFresh?status.error:null)??null;
  const inferredOutcome=!running&&statusFresh&&status.started_at&&status.running===false?(status.error?'failed':'success'):null;
  return {running,operation:job.operation??'rebuild',panel,progress_panel:job.progress_panel??(statusFresh?status.panel_id:null)??null,mode:job.mode??modeFallback??null,stage:stage??null,outcome:job.outcome??inferredOutcome,exit_code:job.exit_code??null,error:error?sanitizeText(error):null,output:job.output??rel(outputDir),events:sanitizeEvents(events),plan:job.plan?sanitizeValue(job.plan):null,result:job.result?sanitizeText(job.result,1000):null,started_at:job.started_at??(statusFresh?status.started_at??null:null),finished_at:job.finished_at??(statusFresh?status.finished_at??null:null)};
}
const LORA_EXCLUDED_MOBS = new Set([
  'shopkeeper', 'old_woman', 'old-woman', 'receptionist', 'system', 'unknown',
  'student_a', 'student_b', 'student_c', 'friend_a', 'friend_b',
  'newscaster', 'victim_office', 'victim_student', 'victim_couple_girl',
  'narrator', 'telop', 'caption', 'sfx', 'bg', 'background'
]);

async function checkLoraReadiness(master) {
  const characters = master?.characters ?? [];
  const lorasDir = resolve('C:/works/comfy/models/loras');
  const buildCharDir = join(BUILD, 'characters');
  const targetChars = characters.filter(c => c.id && !LORA_EXCLUDED_MOBS.has(c.id));
  const charStatus = [];

  for (const c of targetChars) {
    const cid = c.id;
    let hasLora = false;
    let loraFile = null;
    const candidates = [
      join(lorasDir, `${cid}_sdxl_v1.safetensors`),
      join(lorasDir, `${cid}.safetensors`),
      join(buildCharDir, cid, `${cid}_sdxl_v1.safetensors`),
      join(buildCharDir, cid, `${cid}.safetensors`),
    ];
    for (const cand of candidates) {
      if (existsSync(cand)) {
        hasLora = true;
        loraFile = basename(cand);
        break;
      }
    }
    charStatus.push({
      id: cid,
      name: c.name || cid,
      ready: hasLora,
      lora_file: loraFile,
    });
  }

  const missing = charStatus.filter(c => !c.ready).map(c => c.name);
  const allReady = charStatus.length > 0 && missing.length === 0;

  return {
    all_ready: allReady,
    characters: charStatus,
    missing,
    summary: allReady
      ? `全主要キャラクター（${charStatus.map(c => c.name).join('・')}）のLoRA準備完了`
      : `LoRA未完了: ${missing.join('・')}`
  };
}

async function listSheetsSyncRequests(){
  if(!existsSync(SHEETS_SYNC_REQUESTS_DIR))return [];
  const entries=await readdir(SHEETS_SYNC_REQUESTS_DIR).catch(()=>[]);
  const items=[];
  for(const name of entries){
    if(!name.endsWith('.json'))continue;
    const rec=await readJSON(join(SHEETS_SYNC_REQUESTS_DIR,name));
    if(rec&&typeof rec==='object'&&rec.request_id)items.push(rec);
  }
  items.sort((a,b)=>String(a.created_at||'').localeCompare(String(b.created_at||'')));
  return items;
}
function summarizeSheetsSync(records){
  const pending=records.filter(r=>r.status==='PENDING'||r.status==='PROCESSING');
  const failed=records.filter(r=>r.status==='FAILED');
  const done=records.filter(r=>r.status==='DONE');
  const latestDone=done.length?done[done.length-1]:null;
  return {
    pending_count:pending.length,
    failed_count:failed.length,
    pending_actions:pending.map(r=>r.action),
    last_synced_at:latestDone?.completed_at??null,
    last_summary:latestDone?.summary??null,
    items:[...pending,...failed].slice(-10).map(r=>({
      request_id:r.request_id,
      action:r.action,
      status:r.status,
      last_error:r.last_error??null,
      created_at:r.created_at??null,
    })),
  };
}
async function enqueueSheetsSyncRequest(action,options={}){
  await mkdir(SHEETS_SYNC_REQUESTS_DIR,{recursive:true});
  const head=await readJSON(join(DATA,'head.json'));
  const requestId=`studio_${action.toLowerCase()}_${randomUUID().replace(/-/g,'').slice(0,12)}`;
  const nowIso=new Date().toISOString();
  const record={
    schema_version:1,
    request_id:requestId,
    action,
    actor:'studio',
    status:'PENDING',
    head_id:head?.id??null,
    head_number:head?.number??0,
    options,
    attempts:0,
    summary:null,
    last_error:null,
    created_at:nowIso,
    updated_at:nowIso,
    completed_at:null,
  };
  await atomicJSON(join(SHEETS_SYNC_REQUESTS_DIR,`${requestId}.json`),record);
  return record;
}

async function state(){
  const [master,manifest,settings,history,head,generation_history,workingDraft,pendingRaw,syncRecords,sheetsRequests]=await Promise.all([
    readJSON(MASTER),
    readJSON(join(BUILD,'build_manifest.json'),{panels:{}}),
    readJSON(CONFIG),
    readJSON(join(DATA,'history.json'),[]),
    readJSON(join(DATA,'head.json')),
    readGenerationHistory(BUILD),
    readWorkingDraft().catch(()=>null),
    readPendingApproval(DATA,readJSON),
    listApprovalSyncRecords(DATA,readJSON),
    listSheetsSyncRequests(),
  ]);
  const lora_readiness = await checkLoraReadiness(master);
  const whisper = resolveWhisperConfig();
  return {
    master,
    manifest,
    settings,
    history,
    head,
    source_base:sourceBase(master,head),
    plan:cachedPlan,
    job:await jobView(settings?.mode),
    lora_readiness,
    generation_history,
    pending_approval:buildPendingApprovalView(pendingRaw,workingDraft),
    approval_sync:summarizeApprovalSync(syncRecords),
    sheets_sync:summarizeSheetsSync(sheetsRequests),
    transcription:{configured:whisper.configured,provider:whisper.provider,model:whisper.model}
  };
}
async function recordEdits(revision, edits=[], master=null, oldHead=null){
  if(!Array.isArray(edits)||edits.length===0)return;
  await mkdir(HISTORY_DIR,{recursive:true});
  await mkdir(LEARNING_DIR,{recursive:true});
  await mkdir(join(DATA,'revisions',revision.id),{recursive:true});
  const timestamp=new Date().toISOString();
  const masterNotes=extractExplicitDirectionNotes(master);
  const revisionBefore=oldHead?.number??0;
  const revisionAfter=revision.number;
  const normalizeExplicitNotes=(list)=>list.map(n=>({
    scope:n.scope??(n.dialogue_id||n.dialogueId?'dialogue':'panel'),
    dialogue_id:n.dialogue_id??n.dialogueId??null,
    speaker:n.speaker??n.speakerName??null,
    note:String(n.note??n.directionNote??''),
    origin:'human_explicit',
    inferred:false
  })).filter(n=>n.note.trim()!=='');
  const formatted=edits.map((item,idx)=>{
    const panelExplicit=Array.isArray(item.explicit_direction_notes)
      ? normalizeExplicitNotes(item.explicit_direction_notes)
      : (item.panel_id ? normalizeExplicitNotes(masterNotes.filter(n=>n.panelId===item.panel_id)) : []);
    const diffs=Array.isArray(item.diffs)?item.diffs:[];
    const changedPaths=Array.isArray(item.changed_paths)
      ? item.changed_paths.filter(p=>typeof p==='string'&&p.trim()!=='')
      : Array.from(new Set(diffs.map(d=>d?.path).filter(Boolean)));
    const reasonText=String(item.reason??item.intent??'').trim();
    const intentText=String(item.intent??item.reason??'').trim();
    const reasonSource=['voice_transcription','manual','mixed','none'].includes(item.reason_source)
      ? item.reason_source
      : (reasonText?'manual':'none');
    const panelEntry=item.panel_id?panelRecord(master,item.panel_id):null;
    const directionIntent=item.direction_intent!==undefined
      ? String(item.direction_intent??'').trim()
      : String(panelEntry?.panel?.direction_note??'').trim();
    return {
      id:`edit_${revision.id}_${idx+1}`,
      timestamp,
      revision_id:revision.id,
      revision_number:revision.number,
      revision_before:typeof item.revision_before==='number'?item.revision_before:revisionBefore,
      revision_after:typeof item.revision_after==='number'?item.revision_after:revisionAfter,
      commit_message:revision.message,
      target_skill:item.target_skill||'name_layout',
      page_index:item.page_index??0,
      page_id:item.page_id??(master?.pages?.[item.page_index??0]?.id??null),
      panel_id:item.panel_id??null,
      character:item.character??null,
      category:item.category??'編集',
      intent:intentText,
      reason:reasonText,
      reason_source:reasonSource,
      direction_intent:directionIntent||null,
      changed_paths:changedPaths,
      tags:Array.isArray(item.tags)?item.tags:[],
      include_in_learning:item.include_in_learning!==false,
      diffs,
      explicit_direction_notes:panelExplicit,
      inferred_classification:item.inferred_classification??null,
      backend:item.backend??null
    };
  });
  await atomicJSON(join(DATA,'revisions',revision.id,'edits.json'),formatted);
  const jsonl=formatted.map(e=>JSON.stringify(e)).join('\n')+'\n';
  await appendFile(EDITS_LOG,jsonl,'utf8');

  try {
    await rebuildLearningReports({
      historyDir:HISTORY_DIR,
      learningDir:LEARNING_DIR,
      master,
      latestRevision:revision,
      timestamp
    });
  }catch(e){console.error('Learning reports error:',e);}
}
async function createRevision(master,message,restoreManifest=null,edits=[],options={}){
  validateMaster(master);
  const current=await readJSON(MASTER),oldHead=await readJSON(join(DATA,'head.json'));
  if(current&&oldHead&&hash(master)===hash(current)&&!restoreManifest)throw new Error('正本に変更がありません');
  // Guarantee oldHead snapshot exists on disk before mutating MASTER so crash recovery can always roll back cleanly.
  if(oldHead){
    if(current&&!existsSync(join(DATA,'revisions',oldHead.id,'master.json'))){
      await atomicJSON(join(DATA,'revisions',oldHead.id,'master.json'),current);
    }
    const oldManifest=await readJSON(join(BUILD,'build_manifest.json'),{panels:{}});
    await atomicJSON(join(DATA,'revisions',oldHead.id,'manifest.json'),oldManifest);
  }
  const history=await readJSON(join(DATA,'history.json'),[]);
  const revision={
    id:options.revisionId??hash({master,parent:oldHead?.id,time:Date.now(),salt:randomUUID()}).slice(0,12),
    number:history.length+1,
    parent:oldHead?.id??null,
    message:message.trim()||'正本を更新',
    created_at:new Date().toISOString(),
    source_hash:hash(master),
    edits_count:Array.isArray(edits)?edits.length:0,
    edits_summary:Array.isArray(edits)&&edits.length>0?edits.map(e=>e.reason||e.intent||e.tags?.[0]||e.category).filter(Boolean).slice(0,3).join(' / '):null
  };
  const fault=options.faultHook;
  await atomicJSON(join(DATA,'revisions',revision.id,'master.json'),master);
  fault?.('after_revision_master');
  await atomicJSON(join(DATA,'revisions',revision.id,'manifest.json'),restoreManifest??await readJSON(join(BUILD,'build_manifest.json'),{panels:{}}));
  fault?.('after_revision_manifest');
  await atomicJSON(MASTER,master);
  fault?.('after_master');
  if(restoreManifest)await atomicJSON(join(BUILD,'build_manifest.json'),restoreManifest);
  await atomicJSON(join(DATA,'history.json'),[revision,...history]);
  fault?.('after_history');
  await atomicJSON(join(DATA,'head.json'),revision);
  fault?.('after_head');
  if(Array.isArray(edits)&&edits.length>0){
    const editsMarker=join(DATA,'revisions',revision.id,'edits_recorded.json');
    if(!existsSync(editsMarker)){
      await recordEdits(revision,edits,master,oldHead);
      await atomicJSON(editsMarker,{recorded_at:new Date().toISOString(),revision_id:revision.id});
    }
  }
  fault?.('after_record_edits');
  await refreshPlan();return revision;
}
function startOperation(operation,{args=[],panel=null,mode='mock',output=BUILD,config=CONFIG,preflight=null}={}){
  if(busy)throw new Error('ビルド中です。完了してから操作してください');
  busy=true;
  job={running:true,operation,panel,mode,stage:preflight?'preflight':operation,outcome:null,exit_code:null,error:null,started_at:Date.now()/1000,events:[],plan:null,result:null,output:rel(output),outputDir:output};
  const stdoutEvents=text=>{
    for(const line of String(text).split(/\r?\n/)){
      const trimmed=line.trim();if(!trimmed.startsWith('{'))continue;
      try{const item=JSON.parse(trimmed);if(item&&typeof item==='object'&&('action' in item||'stage' in item)){job.events=[...(job.events??[]),sanitizeValue(item)].slice(-100);if(item.stage)job.stage=item.stage;if(item.panel_id)job.progress_panel=item.panel_id;}}catch{}
    }
  };
  (async()=>{
    let phase=preflight?'preflight':'build';
    try {
      if(preflight)await preflight();
      phase='build';job.stage=operation==='validate'?'validate':operation==='plan'?'plan':'starting';
      const result=await runPython(args,{output,config,onStdout:stdoutEvents});
      job.exit_code=result.code;
      if(result.code!==0)throw builderError(result,`${operation} failed`);
      if(operation==='plan'){job.plan=parseJSONOutput(result.stdout);job.result=`${job.plan.dirty_count??0} dirty`;}
      else if(operation==='validate')job.result=lastOutputLine(result.stdout)||'Valid master pack';
      else job.result='complete';
      if(operation==='rebuild'){const head=await readJSON(join(DATA,'head.json'));await atomicJSON(join(DATA,'revisions',head.id,'manifest.json'),await readJSON(join(BUILD,'build_manifest.json')));}
      job.running=false;job.outcome='success';job.stage='complete';job.finished_at=Date.now()/1000;
    }catch(error){
      const blocked=/HTTP\s*402/i.test(String(error.message??''));
      job.running=false;job.outcome=blocked?'blocked':phase==='preflight'?'rejected':'failed';job.error=sanitizeText(error.message||'Operation failed');job.exit_code=error.exitCode??job.exit_code??null;job.finished_at=Date.now()/1000;
    }finally{
      try{await refreshPlan();}catch(error){job.plan_error=sanitizeText(error.message);}
      job.output=rel(output);busy=false;
    }
  })();
}
function startBuild(args,mode='mock',panel=null){startOperation('rebuild',{args,mode,panel,output:BUILD,config:CONFIG});}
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
const WORKFLOW_STAGES=['raw','line','segment','background'];
const isRecord=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);
async function studioWorkflowGraph(spec){
  const file=workflowFileFor(spec,'ワークフロー');
  const graph=file?await readJSON(file):spec.workflow;
  if(!isRecord(graph)||!Object.keys(graph).length||Object.values(graph).some(node=>!isRecord(node)||typeof node.class_type!=='string'||!isRecord(node.inputs))){
    throw new Error('ComfyUIの「Export (API)」形式のワークフローを指定してください');
  }
  assertNoPaidNodes(graph,'ワークフロー');
  if(!isRecord(spec.bindings))throw new Error('bindingsはJSONオブジェクトで指定してください');
  for(const [key,targets] of Object.entries(spec.bindings)){
    const addresses=Array.isArray(targets)?targets:[targets];
    if(!addresses.length)throw new Error(`bindings の接続先がありません (${key})`);
    for(const address of addresses){
      const match=typeof address==='string'&&address.match(/^([^.]+)\.(.+)$/);
      if(!match||!Object.hasOwn(graph,match[1])||!Object.hasOwn(graph[match[1]].inputs,match[2]))throw new Error(`bindings の接続先が見つかりません (${key} → ${address})`);
    }
  }
  const outputs=spec.outputs??{image:spec.output_node};
  if(!isRecord(outputs)||!Object.hasOwn(outputs,'image')||Object.values(outputs).some(id=>!['string','number'].includes(typeof id)||!Object.hasOwn(graph,id))){
    throw new Error('outputs.image と出力先のノードIDを確認してください');
  }
  return graph;
}
async function comfyLoras(settings){
  const address=settings.comfy_url;
  assertLocalUrl(address,'ComfyUI URL');
  const endpoint=new URL(address);
  endpoint.pathname=endpoint.pathname.replace(/\/+$/,'')+'/models/loras';
  endpoint.search='';endpoint.hash='';
  const response=await fetch(endpoint,{signal:AbortSignal.timeout(5000),redirect:'error'}).catch(()=>{
    throw new Error('ComfyUIに接続できません。起動状態と接続先を確認してください');
  });
  if(!response.ok)throw new Error('ComfyUI HTTP '+response.status);
  const models=await response.json();
  if(!Array.isArray(models))throw new Error('ComfyUIからLoRA一覧を取得できませんでした');
  return [...new Set(models.filter(name=>typeof name==='string'&&/\.safetensors$/i.test(name)))].sort();
}
async function localWorkflowPreset(){return await readJSON(LOCAL_CONFIG)??await readJSON(join(ROOT,'config/local.json'));}
async function saveSettings(settings){
  await atomicJSON(CONFIG,validateSettings(settings));
  await refreshPlan();
  return state();
}
async function mergePresetCharacters(settings,localPreset){const master=await readJSON(MASTER),cids=new Set((master?.characters??[]).map(item=>item?.id).filter(Boolean));settings.characters??={};for(const [cid,spec] of Object.entries(localPreset?.characters??{})){if(!cids.has(cid)||Object.hasOwn(settings.characters,cid))continue;await studioWorkflowGraph(spec);settings.characters[cid]=spec;}}
async function updateStudioWorkflow(data){
  const settings=await readJSON(CONFIG);
  if(data.mode==='mock'||data.mode==='comfy'){
    if(data.mode==='comfy'){
      const localPreset=await localWorkflowPreset();
      await mergePresetCharacters(settings,localPreset);
      settings.workflows??={};
      for(const [stage,spec] of Object.entries(localPreset?.workflows??{})){
        if(Object.hasOwn(settings.workflows,stage))continue;
        await studioWorkflowGraph(spec);
        settings.workflows[stage]=spec;
      }
    }
    settings.mode=data.mode;
    return saveSettings(settings);
  }
  const character=data.scope==='characters';
  const scope=character?'characters':'workflows';
  const target=settings[scope]??={};
  const key=data.key;
  const allowed=character?(await readJSON(MASTER)).characters.some(item=>item.id===key):data.scope==='workflows'&&WORKFLOW_STAGES.includes(key);
  if(!allowed||typeof key!=='string'||['__proto__','constructor','prototype'].includes(key))throw new Error('工程または保存済みのキャラクターを選択してください');
  if(data.lora!==undefined){
    if(!character)throw new Error('LoRAの割り当て先にはキャラクターを選択してください');
    const spec=Object.hasOwn(target,key)?target[key]:settings.workflows?.raw;
    if(!spec)throw new Error('先に人物生成ワークフローを設定してください');
    const graph=await studioWorkflowGraph(spec);
    if(!(await comfyLoras(settings)).includes(data.lora))throw new Error('LoRAがComfyUIに見つかりません');
    target[key]=setWorkflowLora(spec,graph,data.lora,data.strength);
  }else if(data.spec===null){
    if(!character)throw new Error('人物以外の工程は別のワークフローに差し替えてください');
    delete target[key];
  }else{
    await studioWorkflowGraph(data.spec);
    target[key]=data.spec;
  }
  return saveSettings(settings);
}
async function body(req,limit=24*1024*1024){let length=0;const chunks=[];for await(const chunk of req){length+=chunk.length;if(length>limit){const err=new Error(`ファイルは${Math.round(limit/(1024*1024))}MB以内にしてください`);err.statusCode=413;throw err;}chunks.push(chunk);}return Buffer.concat(chunks);}
function send(res,data,code=200){res.writeHead(code,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify(data));}
function safePath(base,path){const file=resolve(base,'.'+path);if(file!==base&&!file.startsWith(base+sep))throw new Error('Invalid path');return file;}
const TYPES={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8','.json':'application/json; charset=utf-8','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp','.svg':'image/svg+xml'};
async function serveFile(res,file){const content=await readFile(file);res.writeHead(200,{'Content-Type':TYPES[extname(file)]??'application/octet-stream','Cache-Control':'no-cache','X-Content-Type-Options':'nosniff'});res.end(content);}
async function collectFiles(dir,prefix=''){const files={};for(const entry of await readdir(dir,{withFileTypes:true})){const name=prefix+entry.name;if(entry.isDirectory())Object.assign(files,await collectFiles(join(dir,entry.name),name+'/'));else files[name]=await readFile(join(dir,entry.name));}return files;}
let localTrainingState = { running: false, character: null, started_at: null, error: null, result: null };

function startLocalLoraTraining(charId, steps = 600) {
  if (localTrainingState.running) throw new Error('別のキャラクターLoRAが学習中です');
  localTrainingState = { running: true, character: charId, steps, started_at: Date.now(), error: null, result: null };
  const child = spawn('python', ['scripts/train_character_lora.py', '--character', charId, '--steps', String(steps)], {
    cwd: ROOT,
    stdio: ['ignore', 'pipe', 'pipe']
  });
  child.on('close', code => {
    localTrainingState.running = false;
    localTrainingState.finished_at = Date.now();
    if (code === 0) {
      localTrainingState.result = `${charId}_sdxl_v1.safetensors の学習が完了しました`;
    } else {
      localTrainingState.error = `学習エラー (終了コード ${code})`;
    }
  });
}

function computeBundleSha256(filesDict) {
  const hasher = createHash('sha256');
  for (const filename of Object.keys(filesDict).sort()) {
    const fileSha = createHash('sha256').update(filesDict[filename]).digest('hex');
    hasher.update(`${filename}:${fileSha}\n`);
  }
  return hasher.digest('hex');
}

async function handlePoseCommit(req, res) {
  let bodyData;
  try {
    bodyData = JSON.parse((await body(req)).toString());
  } catch {
    return send(res, { error: 'Invalid JSON body' }, 400);
  }

  const {
    commit_id,
    expected_pose_commit_id,
    panel_id,
    source_revision,
    shot_id,
    characters,
    scene_asset,
    composite_previs,
    id_matte_asset,
    bundle_sha256
  } = bodyData;

  // 1. 基本パラメータ検証
  if (!commit_id || typeof commit_id !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(commit_id)) {
    return send(res, { error: 'Invalid or missing commit_id' }, 400);
  }
  if (!panel_id || typeof panel_id !== 'string' || !/^[a-zA-Z0-9_-]+$/.test(panel_id)) {
    return send(res, { error: 'Invalid or missing panel_id' }, 400);
  }
  if (typeof source_revision !== 'number') {
    return send(res, { error: 'Invalid or missing source_revision' }, 400);
  }
  if (!Array.isArray(characters) || characters.length === 0) {
    return send(res, { error: 'Missing or empty characters array' }, 400);
  }
  if (!bundle_sha256 || typeof bundle_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(bundle_sha256)) {
    return send(res, { error: 'Invalid or missing bundle_sha256' }, 400);
  }

  // ★ 2. commit_id 登録済みチェック（再送判定を最優先・staging不要）
  const poseCommits = await readJSON(POSE_COMMITS_FILE, {});
  const existingCommit = poseCommits[commit_id];
  if (existingCommit) {
    if (existingCommit.bundle_sha256 === bundle_sha256 && existingCommit.panel_id === panel_id) {
      // 同一内容・同一commit_idの再送 -> 200 OK
      return send(res, {
        status: 'ok',
        message: 'Already committed (idempotent)',
        commit_id,
        panel_id,
        bundle_sha256,
        revision: existingCommit.revision ?? source_revision
      }, 200);
    } else {
      // 同一commit_idだが内容が異なる -> 409 Conflict
      return send(res, {
        error: 'Conflict: commit_id already exists with different content',
        commit_id
      }, 409);
    }
  }

  // 新規コミット時の busy チェック
  if (busy) {
    return send(res, { error: 'ビルド中です。完了してから操作してください' }, 409);
  }

  // 承認待ち Working Draft がある間の競合更新を禁止
  const activeWorkingDraft = await readWorkingDraft();
  if (activeWorkingDraft) {
    return send(res, {
      error: `未確定の Working Draft (version=${activeWorkingDraft.version}) が存在するため 3D ポーズを確定できません。先に承認または退避してください。`,
      code: 'DRAFT_CONFLICT',
      draft_version: activeWorkingDraft.version
    }, 409);
  }

  // 3. 正本ロード & Revision 照合 (無効なリビジョンなら staging チェック前に 409)
  const [master, head] = await Promise.all([
    readJSON(MASTER),
    readJSON(join(DATA, 'head.json'))
  ]);
  if (!master) {
    return send(res, { error: 'Master script not found' }, 500);
  }
  const currentRevision = head?.number ?? 0;

  if (source_revision !== currentRevision) {
    return send(res, {
      error: 'Conflict: source_revision does not match current head',
      current_revision: currentRevision,
      source_revision
    }, 409);
  }

  // 4. 対象コマの存在確認 & 再編集照合 (expected_pose_commit_id)
  let targetPanel = null;
  for (const page of master.pages ?? []) {
    for (const p of page.panels ?? []) {
      if (p.id === panel_id) {
        targetPanel = p;
        break;
      }
    }
    if (targetPanel) break;
  }
  if (!targetPanel) {
    return send(res, { error: `Panel ${panel_id} not found in master script` }, 404);
  }

  const existingPoseControl = targetPanel.pose_control;
  if (existingPoseControl && existingPoseControl.commit_id) {
    // 既存ポーズがある場合：再編集の正当性照合
    if (!expected_pose_commit_id || expected_pose_commit_id !== existingPoseControl.commit_id) {
      return send(res, {
        error: 'Conflict: panel already has a pose commit. Provide matching expected_pose_commit_id to edit.',
        current_pose_commit_id: existingPoseControl.commit_id,
        provided_expected: expected_pose_commit_id ?? null
      }, 409);
    }
  } else if (expected_pose_commit_id) {
    return send(res, {
      error: 'Conflict: expected_pose_commit_id provided but panel has no existing pose commit',
      provided_expected: expected_pose_commit_id
    }, 409);
  }

  // 5. 素材ファイル名の安全性検証（パス・ディレクトリトラバーサル禁止）
  const assetFiles = new Set();
  const knownCharIds = new Set((master.characters ?? []).map(c => c.id));
  for (const char of characters) {
    if (!char.character_id || typeof char.character_id !== 'string') {
      return send(res, { error: 'Invalid character_id' }, 400);
    }
    if (!knownCharIds.has(char.character_id)) {
      return send(res, { error: `Character ${char.character_id} not found in master characters` }, 400);
    }
    const assets = char.assets;
    if (!assets || !assets.pose || !assets.keypoints || !assets.mask) {
      return send(res, { error: `Missing assets for character ${char.character_id}` }, 400);
    }
    for (const type of ['pose', 'keypoints', 'mask']) {
      const filename = assets[type];
      if (typeof filename !== 'string' || filename !== basename(filename) || filename.includes('..')) {
        return send(res, { error: `Illegal file path in assets.${type}` }, 400);
      }
      assetFiles.add(filename);
    }
  }

  for (const [fieldName, optionalFile] of [['scene_asset', scene_asset], ['composite_previs', composite_previs], ['id_matte_asset', id_matte_asset]]) {
    if (optionalFile) {
      if (typeof optionalFile !== 'string' || optionalFile !== basename(optionalFile) || optionalFile.includes('..')) {
        return send(res, { error: `Illegal file path in ${fieldName}` }, 400);
      }
      assetFiles.add(optionalFile);
    }
  }

  // 6. Staging 内の素材存在チェック＆内容ハッシュ検証
  const stagingFiles = {};
  for (const filename of assetFiles) {
    const filePath = join(POSES_STAGING_DIR, filename);
    if (!existsSync(filePath)) {
      return send(res, { error: `Asset file missing in staging: ${filename}` }, 400);
    }
    try {
      stagingFiles[filename] = await readFile(filePath);
    } catch (err) {
      return send(res, { error: `Failed to read asset ${filename}: ${err.message}` }, 400);
    }
  }

  const calculatedHash = computeBundleSha256(stagingFiles);
  if (calculatedHash !== bundle_sha256) {
    return send(res, {
      error: 'Bundle hash mismatch',
      expected: bundle_sha256,
      actual: calculatedHash
    }, 400);
  }

  // 7. アトミック素材確定（Staging -> Permanent）
  const permDir = join(POSES_DIR, panel_id);
  await mkdir(permDir, { recursive: true });
  for (const filename of assetFiles) {
    const src = join(POSES_STAGING_DIR, filename);
    const dest = join(permDir, filename);
    await copyFile(src, dest);
    try { await unlink(src); } catch (_) {}
  }

  // 7. 正本更新 & 素材参照コミット
  const updatedMaster = structuredClone(master);
  let panelToUpdate = null;
  for (const page of updatedMaster.pages ?? []) {
    for (const p of page.panels ?? []) {
      if (p.id === panel_id) {
        panelToUpdate = p;
        break;
      }
    }
    if (panelToUpdate) break;
  }

  panelToUpdate.pose_control = {
    mode: 'blender',
    shot_id: shot_id || null,
    commit_id,
    bundle_sha256,
    scene_file: scene_asset ? `master/poses/${panel_id}/${basename(scene_asset)}` : null,
    composite_previs: composite_previs ? `master/poses/${panel_id}/${basename(composite_previs)}` : null,
    id_matte: id_matte_asset ? `master/poses/${panel_id}/${basename(id_matte_asset)}` : null,
    updated_at: new Date().toISOString()
  };

  if (!Array.isArray(panelToUpdate.layers)) {
    panelToUpdate.layers = [];
  }

  for (const char of characters) {
    const cid = char.character_id;
    let charLayer = panelToUpdate.layers.find(l => l.type === 'character' && l.character_id === cid);
    if (!charLayer) {
      charLayer = {
        id: `char_${cid}`,
        type: 'character',
        character_id: cid,
        source: 'manual',
        transform: { x: 0.5, y: 0.0, scale: 1.0, flip: false, z: typeof char.z_order === 'number' ? char.z_order : panelToUpdate.layers.length + 1 }
      };
      panelToUpdate.layers.push(charLayer);
    } else if (typeof char.z_order === 'number') {
      charLayer.transform ??= { x: 0.5, y: 0.0, scale: 1.0, flip: false, z: char.z_order };
      charLayer.transform.z = char.z_order;
    }
    if (composite_previs) {
      charLayer.frame_aligned = true;
    }
    if (typeof char.has_occlusion === 'boolean') {
      charLayer.has_occlusion = char.has_occlusion;
      if (char.has_occlusion) {
        charLayer.group_id = `pose_${commit_id}`;
      }
    }
    charLayer.pose_assets = {
      ...(composite_previs ? { composite: `master/poses/${panel_id}/${basename(composite_previs)}` } : {}),
      ...(id_matte_asset ? { id_matte: `master/poses/${panel_id}/${basename(id_matte_asset)}` } : {}),
      pose: `master/poses/${panel_id}/${basename(char.assets.pose)}`,
      keypoints: `master/poses/${panel_id}/${basename(char.assets.keypoints)}`,
      mask: `master/poses/${panel_id}/${basename(char.assets.mask)}`,
      ...(Array.isArray(char.id_color) ? { id_color: char.id_color } : {}),
      ...(typeof char.camera_distance === 'number' ? { camera_distance: char.camera_distance } : {})
    };
  }
  syncBlenderPoseReferences(panelToUpdate, characters, panel_id, commit_id, stagingFiles, {
    compositePrevis: composite_previs
  });

  const commitMsg = `3Dポーズ登録: ${panel_id} [${commit_id}] (${characters.map(c=>c.character_id).join(', ')})`;
  await createRevision(updatedMaster, commitMsg);

  const newHead = await readJSON(join(DATA, 'head.json'));
  const newRevNumber = newHead?.number ?? currentRevision + 1;

  // 8. コミット履歴の永続化 (build/ 削除耐性)
  poseCommits[commit_id] = {
    commit_id,
    panel_id,
    bundle_sha256,
    source_revision,
    revision: newRevNumber,
    revision_id: newHead?.id,
    created_at: new Date().toISOString()
  };
  await atomicJSON(POSE_COMMITS_FILE, poseCommits);

  // 9. Mock ジョブ登録（リトライ可能、失敗しても正本は健全）
  try {
    if (!busy) {
      startOperation('mock', {
        args: ['--mock', '--panel', panel_id],
        mode: 'mock',
        panel: panel_id,
        output: QA_MOCK,
        config: CONFIG
      });
    }
  } catch (jobErr) {
    console.error('Job scheduling error (recoverable):', jobErr);
  }

  return send(res, {
    status: 'created',
    commit_id,
    revision: newRevNumber,
    revision_id: newHead?.id,
    panel_id,
    bundle_sha256
  }, 201);
}

async function handleGetPosePanels(req, res) {
  const url = new URL(req.url, 'http://localhost');
  const targetPanelId = url.searchParams.get('panel_id');

  const [master, head] = await Promise.all([
    readJSON(MASTER),
    readJSON(join(DATA, 'head.json'))
  ]);
  if (!master) return send(res, { error: 'Master script not found' }, 500);

  const allPanels = [];
  for (let pageIdx = 0; pageIdx < (master.pages ?? []).length; pageIdx++) {
    const page = master.pages[pageIdx];
    for (let panelIdx = 0; panelIdx < (page.panels ?? []).length; panelIdx++) {
      const p = page.panels[panelIdx];
      const characters = new Set();
      if (p.visual?.character) characters.add(p.visual.character);
      if (Array.isArray(p.layers)) {
        for (const l of p.layers) {
          if (l.type === 'character' && l.character_id) characters.add(l.character_id);
        }
      }
      if (Array.isArray(p.dialogue)) {
        for (const d of p.dialogue) {
          if (d.speaker) characters.add(d.speaker);
        }
      }

      allPanels.push({
        panel_id: p.id,
        page_number: pageIdx + 1,
        panel_index: panelIdx + 1,
        direction: p.direction || p.visual?.pose || p.visual?.prompt || '',
        characters: Array.from(characters),
        dialogues: (p.dialogue ?? []).map(d => ({ speaker: d.speaker, text: d.text })),
        pose_control: p.pose_control ?? null,
        is_registered: !!(p.pose_control && p.pose_control.commit_id)
      });
    }
  }

  for (let i = 0; i < allPanels.length; i++) {
    allPanels[i].previous_direction = i > 0 ? allPanels[i - 1].direction : null;
    allPanels[i].next_direction = i < allPanels.length - 1 ? allPanels[i + 1].direction : null;
  }

  if (targetPanelId) {
    const found = allPanels.find(p => p.panel_id === targetPanelId);
    if (!found) return send(res, { error: `Panel ${targetPanelId} not found` }, 404);
    return send(res, { revision: head?.number ?? 0, panel: found });
  }

  return send(res, {
    revision: head?.number ?? 0,
    total_panels: allPanels.length,
    registered_panels: allPanels.filter(p => p.is_registered).length,
    panels: allPanels
  });
}

async function route(req,res){
  const url=new URL(req.url,'http://localhost');const path=decodeURIComponent(url.pathname);
  if(req.method==='POST') {
    const origin=req.headers.origin;
    if(origin&&new URL(origin).host!==req.headers.host)return send(res,{error:'Origin mismatch'},403);
    const draftOnly=path==='/api/draft'||path==='/api/draft/archive';
    if(busy&&path!=='/api/poses/commit'&&path!=='/api/transcribe'&&!draftOnly)return send(res,{error:'ビルド中です。完了してから操作してください'},409);
    if(writingSettings&&path!=='/api/transcribe'&&!draftOnly)return send(res,{error:'接続設定を保存中です。完了してから操作してください'},409);
  }
  if(path==='/api/state'&&req.method==='GET')return send(res,await state());
  if(path==='/api/draft'&&req.method==='GET'){
    return send(res,{working_draft:await readWorkingDraft()});
  }
  if(path==='/api/draft'&&req.method==='POST'){
    const input=JSON.parse((await body(req)).toString());
    validateWorkingDraft(input);
    await checkWorkingDraft(input,input.expected_version);
    const {base_revision,base_source_hash,master,panel_reasons,overall_reason}=input;
    const version=randomUUID(),saved_at=new Date().toISOString();
    await atomicJSON(WORKING_DRAFT,{schema_version:WORKING_DRAFT_SCHEMA,version,saved_at,
      base_revision,base_source_hash,master,panel_reasons,overall_reason});
    return send(res,{version,saved_at});
  }
  if(path==='/api/draft/archive'&&req.method==='POST'){
    const {version,allow_active=false}=JSON.parse((await body(req)).toString());
    const [saved,pendingRaw]=await Promise.all([readWorkingDraft(),readPendingApproval(DATA,readJSON)]);
    if(saved&&pendingRaw){
      throw draftConflict('AI提案の承認待ち中のため、通常の退避は使えません。却下操作（/api/approval/reject）から実行してください。','APPROVAL_REQUIRED');
    }
    if(!saved||saved.version!==version||(!allow_active&&sameDraftBase(saved,await readSourceBase()))){
      throw draftConflict('退避対象の作業保存が変わりました。');
    }
    const directory=join(DATA,'working-drafts');
    const file=join(directory,`${saved.version}-${randomUUID()}.json`);
    await mkdir(directory,{recursive:true});
    await rename(WORKING_DRAFT,file);
    return send(res,{archive:rel(file)});
  }
  if(path==='/api/approval/sync'&&req.method==='GET'){
    const statusFilter=url.searchParams.get('status')??'';
    const records=await listApprovalSyncRecords(DATA,readJSON);
    const committed=records.filter(r=>r.phase==='COMMITTED');
    const filtered=statusFilter==='pending'
      ? committed.filter(r=>r.sync_status==='PENDING'||r.sync_status==='FAILED')
      : (statusFilter ? committed.filter(r=>r.sync_status===statusFilter) : committed);
    return send(res,{items:filtered,summary:summarizeApprovalSync(records)});
  }
  if(path==='/api/approval/sync'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString());
    const id=sanitizeApprovalId(data.approval_id);
    const existing=await readApprovalSyncRecord(DATA,id,readJSON);
    if(!existing)return send(res,{error:'同期レコードが見つかりません: '+id},404);
    const nextStatus=data.sync_status??existing.sync_status;
    if(!['PENDING','DONE','FAILED'].includes(nextStatus))throw new Error('sync_status が不正です: '+nextStatus);
    const merged={
      ...existing,
      sync_status:nextStatus,
      completed_steps:Array.isArray(data.completed_steps)?Array.from(new Set(data.completed_steps.map(String))):existing.completed_steps??[],
      sync_attempts:data.sync_attempts!==undefined?Number(data.sync_attempts):Number(existing.sync_attempts??0),
      last_error:data.last_error!==undefined?data.last_error:existing.last_error??null,
      gemma4_state_result:data.gemma4_state_result!==undefined?data.gemma4_state_result:existing.gemma4_state_result??null,
      synced_at:nextStatus==='DONE'?(data.synced_at??new Date().toISOString()):existing.synced_at??null,
      updated_at:new Date().toISOString(),
    };
    await writeApprovalSyncRecord(DATA,merged,atomicJSON);
    return send(res,{record:merged,summary:summarizeApprovalSync(await listApprovalSyncRecords(DATA,readJSON))});
  }
  if(path==='/api/approval/approve'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString()||'{}');
    const actor=data.actor==='appsheet'?'appsheet':'studio';
    const reqApprovalId=data.approval_id?String(data.approval_id).trim():null;
    const reqExpectedVersion=data.expected_version?String(data.expected_version).trim():null;
    const allowEdited=Boolean(data.allow_edited_draft);
    const [savedDraft,pendingRaw,records,currentHead,currentMaster]=await Promise.all([
      readWorkingDraft(),
      readPendingApproval(DATA,readJSON),
      listApprovalSyncRecords(DATA,readJSON),
      readJSON(join(DATA,'head.json')),
      readJSON(MASTER),
    ]);
    if(!savedDraft){
      const match=findMatchingCommittedSync(records,{approvalId:reqApprovalId,expectedVersion:reqExpectedVersion,headId:currentHead?.id});
      if(match){
        if(match.decision==='APPROVED'){
          await clearPendingApprovalFiles(DATA);
          const next=await state();
          return send(res,{
            ...next,
            approved:true,
            idempotent:true,
            already_approved:true,
            approval_id:match.approval_id,
            revision_id:match.revision_id,
            draft_version:match.approved_draft_version,
            staged_draft_version:match.staged_draft_version,
            edited_after_stage:Boolean(match.edited_after_stage),
            sync_status:match.sync_status,
            draft_cleared:true,
          });
        }
        throw draftConflict(`Working Draft (approval_id=${match.approval_id}) は既に却下済みのため承認できません。`,'DRAFT_ALREADY_REJECTED');
      }
      throw draftConflict('承認待ちの Working Draft が見つかりません。');
    }
    if(!pendingRaw){
      throw draftConflict('承認待ちメタデータが存在しない通常Draftです。通常のコミットを使用してください。');
    }
    if(reqApprovalId&&pendingRaw.approval_id&&reqApprovalId!==pendingRaw.approval_id){
      throw draftConflict(`承認対象IDが一致しません (expected=${reqApprovalId}, actual=${pendingRaw.approval_id})`);
    }
    const base=sourceBase(currentMaster,currentHead);
    if(!sameDraftBase(savedDraft,base)){
      throw draftConflict('正本が先に更新されたため Working Draft を確定できません。');
    }
    const effectiveExpected=reqExpectedVersion??(allowEdited?savedDraft.version:pendingRaw.staged_draft_version);
    if(effectiveExpected&&effectiveExpected!==savedDraft.version){
      throw draftConflict(`承認対象の Working Draft バージョンが一致しません (expected=${effectiveExpected}, actual=${savedDraft.version})。最新版を確認してから承認してください。`);
    }
    const editedAfterStage=Boolean(pendingRaw.staged_draft_version&&savedDraft.version!==pendingRaw.staged_draft_version);
    if(editedAfterStage&&!allowEdited){
      throw draftConflict('PC Studio で承認前 Draft が修正されています。修正後の最新版を確認してから承認してください。');
    }
    validateMaster(savedDraft.master);
    for(const page of savedDraft.master.pages)for(const p of page.panels)for(const file of [p.asset?.file,p.background?.file,...(p.layers??[]).map(layer=>layer.asset),...(p.sfx??[]).map(item=>item.image)].filter(Boolean))if(!existsSync(join(BUILD,'assets',basename(file))))throw new Error('素材が見つかりません: '+file);
    await validateMasterReferenceFiles(savedDraft.master,PROJECT);
    if(currentMaster&&hash(savedDraft.master)===hash(currentMaster)){
      throw new Error('正本に変更がありません');
    }

    const approvalId=sanitizeApprovalId(pendingRaw.approval_id||pendingRaw.request_id||savedDraft.version);
    const expectedRevisionId=hash({master:savedDraft.master,parent:currentHead?.id,approvalId,salt:randomUUID()}).slice(0,12);
    const commitMessage=String(data.message||pendingRaw.commit_message||`Working Draft 承認コミット (${actor})`);
    const mergedEdits=Array.isArray(data.edits)&&data.edits.length>0?data.edits:(Array.isArray(pendingRaw.edits)?pendingRaw.edits:[]);
    const nowIso=new Date().toISOString();
    const walRecord={
      schema_version:APPROVAL_SYNC_SCHEMA,
      approval_id:approvalId,
      decision:'APPROVED',
      phase:'COMMITTING',
      sync_status:'PENDING',
      actor,
      request_id:pendingRaw.request_id||null,
      action_request_id:data.action_request_id||null,
      trigger:pendingRaw.trigger||'RUN_GEMMA4',
      old_head_id:currentHead?.id??null,
      old_source_hash:currentMaster?hash(currentMaster):null,
      expected_revision_id:expectedRevisionId,
      revision_id:null,
      expected_archive_path:null,
      archive:null,
      staged_draft_version:pendingRaw.staged_draft_version||null,
      approved_draft_version:savedDraft.version,
      edited_after_stage:editedAfterStage,
      commit_message:commitMessage,
      edits:mergedEdits,
      pending_payload:pendingRaw,
      completed_steps:[],
      sync_attempts:0,
      last_error:null,
      created_at:nowIso,
      committed_at:null,
      updated_at:nowIso,
    };
    await writeApprovalSyncRecord(DATA,walRecord,atomicJSON);
    triggerTestFault('after_wal_committing');

    const revision=await createRevision(savedDraft.master,commitMessage,null,mergedEdits,{revisionId:expectedRevisionId,faultHook:triggerTestFault});
    const committedRecord={
      ...walRecord,
      phase:'COMMITTED',
      sync_status:'PENDING',
      revision_id:revision.id,
      committed_at:revision.created_at,
      updated_at:new Date().toISOString(),
    };
    await writeApprovalSyncRecord(DATA,committedRecord,atomicJSON);
    triggerTestFault('after_wal_committed');

    await unlink(WORKING_DRAFT).catch(()=>{});
    triggerTestFault('after_draft_deleted');
    await clearPendingApprovalFiles(DATA);
    triggerTestFault('after_pending_deleted');

    const next=await state();
    return send(res,{
      ...next,
      approved:true,
      idempotent:false,
      already_approved:false,
      approval_id:approvalId,
      revision_id:revision.id,
      draft_version:savedDraft.version,
      staged_draft_version:pendingRaw.staged_draft_version||null,
      edited_after_stage:editedAfterStage,
      sync_status:'PENDING',
      draft_cleared:true,
    });
  }
  if(path==='/api/approval/reject'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString()||'{}');
    const actor=data.actor==='appsheet'?'appsheet':'studio';
    const reqApprovalId=data.approval_id?String(data.approval_id).trim():null;
    const reqExpectedVersion=data.expected_version?String(data.expected_version).trim():null;
    const [savedDraft,pendingRaw,records,currentHead]=await Promise.all([
      readWorkingDraft(),
      readPendingApproval(DATA,readJSON),
      listApprovalSyncRecords(DATA,readJSON),
      readJSON(join(DATA,'head.json')),
    ]);
    if(!savedDraft){
      const match=findMatchingCommittedSync(records,{approvalId:reqApprovalId,expectedVersion:reqExpectedVersion,headId:currentHead?.id});
      if(match){
        if(match.decision==='REJECTED'){
          await clearPendingApprovalFiles(DATA);
          const next=await state();
          return send(res,{
            ...next,
            rejected:true,
            idempotent:true,
            already_rejected:true,
            archived:false,
            archive:match.archive||null,
            approval_id:match.approval_id,
            draft_version:match.approved_draft_version,
            sync_status:match.sync_status,
          });
        }
        throw draftConflict(`Working Draft (approval_id=${match.approval_id}) は既に承認済みのため却下できません。`,'DRAFT_ALREADY_APPROVED');
      }
      await clearPendingApprovalFiles(DATA);
      const next=await state();
      return send(res,{...next,rejected:true,idempotent:true,archived:false,archive:null,approval_id:reqApprovalId,draft_version:null,sync_status:'DONE'});
    }
    if(!pendingRaw){
      throw draftConflict('承認待ちメタデータが存在しない通常Draftです。通常の退避を使用してください。');
    }
    if(reqApprovalId&&pendingRaw.approval_id&&reqApprovalId!==pendingRaw.approval_id){
      throw draftConflict(`却下対象IDが一致しません (expected=${reqApprovalId}, actual=${pendingRaw.approval_id})`);
    }
    if(reqExpectedVersion&&reqExpectedVersion!==savedDraft.version){
      throw draftConflict(`却下対象の Working Draft バージョンが一致しません (expected=${reqExpectedVersion}, actual=${savedDraft.version})`);
    }
    const approvalId=sanitizeApprovalId(pendingRaw.approval_id||pendingRaw.request_id||savedDraft.version);
    const archiveDir=join(DATA,'working-drafts');
    const archiveFile=join(archiveDir,`${savedDraft.version}-${approvalId}.json`);
    const archiveRel=rel(archiveFile);
    const nowIso=new Date().toISOString();
    const walRecord={
      schema_version:APPROVAL_SYNC_SCHEMA,
      approval_id:approvalId,
      decision:'REJECTED',
      phase:'COMMITTING',
      sync_status:'PENDING',
      actor,
      request_id:pendingRaw.request_id||null,
      action_request_id:data.action_request_id||null,
      trigger:pendingRaw.trigger||'RUN_GEMMA4',
      old_head_id:currentHead?.id??null,
      old_source_hash:null,
      expected_revision_id:null,
      revision_id:null,
      expected_archive_path:archiveRel,
      archive:null,
      staged_draft_version:pendingRaw.staged_draft_version||null,
      approved_draft_version:savedDraft.version,
      edited_after_stage:Boolean(pendingRaw.staged_draft_version&&savedDraft.version!==pendingRaw.staged_draft_version),
      commit_message:null,
      edits:[],
      pending_payload:pendingRaw,
      completed_steps:[],
      sync_attempts:0,
      last_error:null,
      created_at:nowIso,
      committed_at:null,
      updated_at:nowIso,
    };
    await writeApprovalSyncRecord(DATA,walRecord,atomicJSON);
    triggerTestFault('after_reject_wal_committing');

    await mkdir(archiveDir,{recursive:true});
    await rename(WORKING_DRAFT,archiveFile);
    triggerTestFault('after_reject_archive');

    const committedRecord={
      ...walRecord,
      phase:'COMMITTED',
      sync_status:'PENDING',
      archive:archiveRel,
      committed_at:new Date().toISOString(),
      updated_at:new Date().toISOString(),
    };
    await writeApprovalSyncRecord(DATA,committedRecord,atomicJSON);
    triggerTestFault('after_reject_wal_committed');

    await clearPendingApprovalFiles(DATA);
    triggerTestFault('after_reject_pending_deleted');

    const next=await state();
    return send(res,{
      ...next,
      rejected:true,
      idempotent:false,
      already_rejected:false,
      archived:true,
      archive:archiveRel,
      approval_id:approvalId,
      draft_version:savedDraft.version,
      sync_status:'PENDING',
    });
  }
  if(path==='/api/transcribe'&&req.method==='POST'){
    const rawType=String(req.headers['content-type']||'');
    const reqBuf=await body(req,MAX_AUDIO_BYTES+1024*1024);
    let audioBytes=reqBuf,mimeType=rawType,filename=url.searchParams.get('filename')||'',language=url.searchParams.get('language')||'ja',panelId=url.searchParams.get('panel_id')||null;
    if(rawType.toLowerCase().includes('multipart/form-data')){
      let form;
      try{form=await new Response(reqBuf,{headers:{'content-type':rawType}}).formData();}
      catch{return send(res,{error:'multipart/form-data の解析に失敗しました'},400);}
      const file=form.get('audio')??form.get('file');
      if(!file||typeof file==='string')return send(res,{error:'音声ファイル (audio) が見つかりません'},400);
      audioBytes=Buffer.from(await file.arrayBuffer());
      mimeType=file.type||'audio/webm';
      filename=file.name||filename;
      const formLang=form.get('language');if(typeof formLang==='string'&&formLang.trim())language=formLang;
      const formPanel=form.get('panel_id');if(typeof formPanel==='string'&&formPanel.trim())panelId=formPanel.trim();
    }
    const result=await transcribeAudio({
      audioBytes,
      mimeType,
      filename,
      language,
      panelId,
      sanitize:sanitizeText
    });
    return send(res,result);
  }
  if(path==='/api/poses/panels'&&req.method==='GET')return handleGetPosePanels(req,res);
  if(path==='/api/poses/commit'&&req.method==='POST')return handlePoseCommit(req,res);
  if(path==='/api/commit'&&req.method==='POST'){
    const [existingDraft,pendingRaw]=await Promise.all([readWorkingDraft().catch(()=>null),readPendingApproval(DATA,readJSON)]);
    if(existingDraft&&pendingRaw){
      throw draftConflict('AI提案の承認待ち中のため、通常のコミットは使えません。承認操作（/api/approval/approve）から確定してください。','APPROVAL_REQUIRED');
    }
    const data=JSON.parse((await body(req)).toString());validateMaster(data.master);
    for(const page of data.master.pages)for(const p of page.panels)for(const file of [p.asset?.file,p.background?.file,...(p.layers??[]).map(layer=>layer.asset),...(p.sfx??[]).map(item=>item.image)].filter(Boolean))if(!existsSync(join(BUILD,'assets',basename(file))))throw new Error('素材が見つかりません: '+file);
    await validateMasterReferenceFiles(data.master,PROJECT);
    const expected=data.working_draft;
    if(expected!==undefined){
      if(!expected?.version)throw new Error('作業保存のバージョンが必要です');
      const saved=await checkWorkingDraft(expected,expected.version);
      if(!saved||hash(saved.master)!==hash(data.master)){
        throw draftConflict('確定する作品データと作業保存が一致しません。');
      }
    }
    const revision=await createRevision(data.master,data.message??'正本を更新',null,data.edits??data.intent_records??[]);
    const next=await state();
    if(expected===undefined)return send(res,next);
    const committedBase={base_revision:revision.id,base_source_hash:revision.source_hash};
    next.draft_cleared=false;
    if(sameDraftBase(next.source_base,committedBase)&&next.head.source_hash===revision.source_hash){
      try {
        const saved=await readWorkingDraft();
        if(saved?.version===expected.version&&sameDraftBase(saved,expected)
          &&sameDraftBase(await readSourceBase(),committedBase)){
          await unlink(WORKING_DRAFT);
          next.draft_cleared=true;
        }
      }catch(error){
        console.error('Working Draft cleanup failed:',error.message);
      }
    }
    return send(res,next);
  }
  if(path==='/api/reference-asset'&&req.method==='GET'){
    const relPath=url.searchParams.get('path')??'';
    const file=await resolveProjectAssetPath(relPath,PROJECT);
    return serveFile(res,file);
  }
  if(path==='/api/reference-asset'&&req.method==='POST'){
    const panelId=url.searchParams.get('panel')??'';
    const refId=url.searchParams.get('ref_id')??undefined;
    const bytes=await body(req);
    const saved=await saveUploadedReferenceAsset(PROJECT,panelId,bytes,{refId});
    return send(res,saved);
  }
  if(path==='/api/generation-history'&&req.method==='GET'){
    const panelId=url.searchParams.get('panel')??null;
    return send(res,{history:await readGenerationHistory(BUILD,panelId)});
  }
  if(path==='/api/visual-plan'&&req.method==='GET'){
    const panelId=url.searchParams.get('panel');
    if(!panelId)return send(res,{error:'panel クエリが必要です'},400);
    const [master,settings]=await Promise.all([readJSON(MASTER),readJSON(CONFIG,{mode:'mock'})]);
    if(!master)return send(res,{error:'正本JSONが見つかりません: master/script.json'},404);
    const selected=panelRecord(master,panelId);
    if(!selected)return send(res,{error:'選択したコマが正本にありません: '+panelId},404);
    return send(res,await readPanelVisualPlanState({buildDir:BUILD,master,page:selected.page,panel:selected.panel,settings}));
  }
  if(path==='/api/visual-plan'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString()||'{}');
    const panelId=String(data.panel_id??'').trim();
    if(!panelId)return send(res,{error:'panel_id が必要です'},400);
    const [master,settings,head]=await Promise.all([readJSON(MASTER),readJSON(CONFIG,{mode:'mock'}),readJSON(join(DATA,'head.json'))]);
    if(!master)return send(res,{error:'正本JSONが見つかりません: master/script.json'},404);
    const selected=panelRecord(master,panelId);
    if(!selected)return send(res,{error:'選択したコマが正本にありません: '+panelId},404);
    const saved=await saveManualVisualPlan({
      buildDir:BUILD,
      historyDir:HISTORY_DIR,
      learningDir:LEARNING_DIR,
      master,
      page:selected.page,
      panel:selected.panel,
      settings,
      input:data,
      latestRevision:head
    });
    return send(res,saved);
  }
  const panelGenerateMatch=path.match(/^\/api\/panels\/([a-zA-Z0-9_-]{1,80})\/generate$/);
  if(panelGenerateMatch&&req.method==='POST'){
    const panelId=panelGenerateMatch[1];
    const data=JSON.parse((await body(req)).toString()||'{}');
    const [master,settings,head]=await Promise.all([readJSON(MASTER),readJSON(CONFIG,{mode:'mock'}),readJSON(join(DATA,'head.json'))]);
    if(!master)throw new Error('正本JSONが見つかりません: master/script.json');
    const selected=panelRecord(master,panelId);
    if(!selected)return send(res,{error:'選択したコマが正本にありません: '+panelId},404);
    const params={
      ...(data.parameters??{}),
      ...(data.target_scope?{target_scope:data.target_scope}:{}),
      ...(data.target_character_id?{target_character_id:data.target_character_id}:{}),
      ...(data.target_layer_id?{target_layer_id:data.target_layer_id}:{})
    };
    const candidate=await generatePanelWithAdapter({
      adapter:data.adapter??'auto',
      master,
      page:selected.page,
      panel:selected.panel,
      settings,
      buildDir:BUILD,
      projectRoot:PROJECT,
      masterPath:MASTER,
      parameters:params,
      runPythonCandidate:async({adapter:pyAdapter,targetScope,characterId,layerId})=>{
        let cfgPath=CONFIG;
        if(pyAdapter==='comfy'){
          const localExists=existsSync(LOCAL_CONFIG);
          cfgPath=localExists?LOCAL_CONFIG:CONFIG;
          const comfySettings=await readJSON(cfgPath);
          if(!comfySettings||comfySettings.mode!=='comfy')throw new Error('ComfyUI生成には mode: "comfy" の設定（config/local.json または設定保存）が必要です');
          assertLocalUrl(comfySettings.comfy_url,'ComfyUI URL');
          if(comfySettings.planner?.enabled)throw new Error('ComfyUI生成では planner.enabled を false にしてください');
        }
        const args=[
          '--candidate','--panel',panelId,
          ...(targetScope==='character'?['--target-scope','character']:[]),
          ...(characterId?['--character-id',String(characterId)]:[]),
          ...(layerId?['--layer-id',String(layerId)]:[]),
          ...(pyAdapter==='mock'?['--mock']:[]),
          ...(head?.id?['--revision',head.id]:[])
        ];
        const stdout=await python(args,{output:BUILD,config:cfgPath,master:MASTER});
        return parseJSONOutput(stdout);
      }
    });
    return send(res,{candidate,history:await readGenerationHistory(BUILD,panelId)});
  }
  const panelMaskCutMatch=path.match(/^\/api\/panels\/([a-zA-Z0-9_-]{1,80})\/mask-candidate$/);
  if(panelMaskCutMatch&&req.method==='POST'){
    const panelId=panelMaskCutMatch[1];
    const data=JSON.parse((await body(req)).toString()||'{}');
    const master=await readJSON(MASTER);
    const selected=panelRecord(master,panelId);
    if(!selected)return send(res,{error:'選択したコマが正本にありません: '+panelId},404);
    const candFile=String(data.candidate_file??'');
    if(!candFile.startsWith('/candidates/'))throw new Error('候補画像パスが不正です');
    const fullCand=safePath(join(BUILD,'candidates'),candFile.slice(11));
    if(!existsSync(fullCand))throw new Error('候補画像が見つかりません: '+candFile);
    const layer=(selected.panel.layers??[]).find(l=>l.id===data.layer_id);
    const maskRel=layer?.pose_assets?.mask??data.mask_path;
    if(!maskRel)throw new Error('対象レイヤーの人物マスク (pose_assets.mask) がありません');
    const fullMask=await resolveProjectAssetPath(maskRel,PROJECT);
    const maskedName=`masked_${panelId}_${basename(fullCand).replace(/\.[^.]+$/,'')}.png`.replace(/[^a-zA-Z0-9_.-]/g,'_');
    await mkdir(join(BUILD,'assets'),{recursive:true});
    const outAssetPath=join(BUILD,'assets',maskedName);
    await applyMaskCutoutWithPython({candidatePath:fullCand,maskPath:fullMask,outPath:outAssetPath,feather:Number(data.feather??0)});
    const bytes=await readFile(outAssetPath);
    const info=inspectPNG(bytes,true);
    return send(res,{file:'/assets/'+maskedName,...info});
  }
  if(path==='/api/edits'&&req.method==='GET'){
    const revId=url.searchParams.get('revision');
    if(revId){
      if(!/^[a-f0-9]{12}$/.test(revId))throw new Error('Invalid revision');
      return send(res,await readJSON(join(DATA,'revisions',revId,'edits.json'),[]));
    }
    const panelId=url.searchParams.get('panel');
    if(panelId!==null&&!/^[a-zA-Z0-9_-]{1,80}$/.test(panelId))throw new Error('Invalid panel id');
    if(!existsSync(EDITS_LOG))return send(res,[]);
    const content=await readFile(EDITS_LOG,'utf8');
    const list=content.split('\n').filter(Boolean).map(l=>{try{return JSON.parse(l);}catch{return null;}}).filter(Boolean);
    const filtered=panelId?list.filter(item=>item.panel_id===panelId):list;
    return send(res,filtered.slice(-100).reverse());
  }
  if(path==='/api/learning-candidates'&&req.method==='GET'){
    return send(res,await readJSON(SKILL_CANDIDATES,{generated_at:null,total_candidates:0,rules:{name_layout:[],visual_direction:[],prompt_generation:[]}}));
  }
  if(path==='/api/diff-report'&&req.method==='GET'){
    return send(res,await readJSON(DIFF_REPORT,{generated_at:null,total_edits:0,by_skill:{},panel_frequencies:{}}));
  }
  if(path==='/api/sheets/requests'&&req.method==='GET'){
    const requests=await listSheetsSyncRequests();
    return send(res,{requests,summary:summarizeSheetsSync(requests)});
  }
  if(path==='/api/sheets/sync-master'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString()||'{}');
    const master=await readJSON(MASTER);
    if(!master)return send(res,{error:'確定済みの正本 (master/script.json) が見つかりません'},404);
    const request=await enqueueSheetsSyncRequest('SYNC_MASTER',{
      force_archive_switch:Boolean(data.force_archive_switch),
    });
    const next=await state();
    return send(res,{queued:true,request,sheets_sync:next.sheets_sync,has_uncommitted_draft:Boolean(await readWorkingDraft().catch(()=>null))},202);
  }
  if(path==='/api/sheets/extract-skills'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString()||'{}');
    const request=await enqueueSheetsSyncRequest('EXTRACT_SKILLS',{
      include_studio_edits:data.include_studio_edits!==false,
      include_ok_reflections:data.include_ok_reflections!==false,
    });
    const next=await state();
    return send(res,{queued:true,request,sheets_sync:next.sheets_sync},202);
  }
  if(path==='/api/restore'&&req.method==='POST'){
    const [existingDraft,pendingRaw]=await Promise.all([readWorkingDraft().catch(()=>null),readPendingApproval(DATA,readJSON)]);
    if(existingDraft&&pendingRaw){
      throw draftConflict('AI提案の承認待ち中は履歴を復元できません。先に承認または却下してください。','APPROVAL_REQUIRED');
    }
    const {id}=JSON.parse((await body(req)).toString());if(!/^[a-f0-9]{12}$/.test(id))throw new Error('Revision ID invalid');
    const master=await readJSON(join(DATA,'revisions',id,'master.json'));if(!master)throw new Error('リビジョンがありません');
    await createRevision(master,`復元: ${id}`,await readJSON(join(DATA,'revisions',id,'manifest.json'),{panels:{}}));return send(res,await state());
  }
  if(path==='/api/revision'&&req.method==='GET'){
    const id=url.searchParams.get('id');if(!/^[a-f0-9]{12}$/.test(id??''))throw new Error('Invalid revision');return send(res,await readJSON(join(DATA,'revisions',id,'master.json')));
  }
  if(path==='/api/build'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString()),operation=data.operation??'rebuild';
    if(!['rebuild','validate','plan','mock','comfy'].includes(operation))throw new Error('operationは rebuild / validate / plan / mock / comfy のいずれかです');
    const settings=await readJSON(CONFIG,{mode:'mock'}),master=await readJSON(MASTER),head=await readJSON(join(DATA,'head.json'));
    if(operation==='rebuild'){
      const args=[];
      if(head?.id)args.push('--revision',head.id);
      if(data.panel)args.push('--panel',String(data.panel));if(data.from)args.push('--from',String(data.from));if(data.force)args.push('--force');if(data.planner_only)args.push('--planner-only');
      const panel=data.panel?String(data.panel):null;startBuild(args,settings.mode??'mock',panel);return send(res,{started:true,operation,panel,mode:settings.mode??'mock',output:rel(BUILD)},202);
    }
    if(!master)throw new Error('正本JSONが見つかりません: master/script.json');
    if(operation==='validate'){
      startOperation('validate',{args:['--validate'],mode:'validate',output:QA_MOCK,config:CONFIG});
      return send(res,{started:true,operation,panel:null,mode:'validate',output:rel(QA_MOCK)},202);
    }
    if(operation==='plan'){
      startOperation('plan',{args:['--plan'],mode:settings.mode??'mock',output:BUILD,config:CONFIG});
      return send(res,{started:true,operation,panel:null,mode:settings.mode??'mock',output:rel(BUILD)},202);
    }
    if(operation==='mock'){
      startOperation('mock',{args:['--mock',...(head?.id?['--revision',head.id]:[])],mode:'mock',output:QA_MOCK,config:CONFIG,preflight:()=>copyAssetInputs(master,QA_MOCK)});
      return send(res,{started:true,operation,panel:null,mode:'mock',output:rel(QA_MOCK)},202);
    }
    const panelId=data.panel?String(data.panel):'';
    if(!/^[A-Za-z0-9_.-]{1,100}$/.test(panelId))throw new Error('Comfy QAには有効な選択コマIDが必要です');
    const selected=panelRecord(master,panelId);if(!selected)throw new Error('選択したコマが正本にありません: '+panelId);
    startOperation('comfy',{args:['--panel',panelId,...(head?.id?['--revision',head.id]:[])],mode:'comfy',output:QA_COMFY,config:LOCAL_CONFIG,panel:panelId,preflight:async()=>{const local=await readJSON(LOCAL_CONFIG);await validateComfyConfig(local,master,selected.panel);await copyAssetInputs(selected.panel,QA_COMFY);}});
    return send(res,{started:true,operation,panel:panelId,mode:'comfy',output:rel(QA_COMFY)},202);
  }
  if(path==='/api/logs'&&req.method==='GET')return send(res,await readLogs(url.searchParams.get('target')??'build'));
  if(['/api/settings','/api/comfy/workflows'].includes(path)&&req.method==='POST'){
    writingSettings=true;
    try{
      const data=JSON.parse((await body(req)).toString());
      return send(res,await (path==='/api/settings'?saveSettings(data):updateStudioWorkflow(data)));
    }finally{writingSettings=false;}
  }
  if(path==='/api/comfy/workflows'&&req.method==='GET')return send(res,{
    local:(await readJSON(join(ROOT,'config/local.json'))).workflows,
    klein:(await readJSON(join(ROOT,'config/klein4.json'))).workflows,
    animagine_i2i:{
      raw:{
        workflow:'workflows/character_animagine_i2i.api.json',
        bindings:{
          visual_prompt:'2.text',
          negative_prompt:'3.text',
          reference_image:'9.image',
          seed:'5.seed',
          width:'10.width',
          height:'10.height',
          denoise:'5.denoise',
          filename_prefix:'7.filename_prefix'
        },
        outputs:{image:'7'}
      }
    }
  });
  if(path==='/api/comfy/loras'&&req.method==='GET')return send(res,{models:await comfyLoras(await readJSON(CONFIG))});
  if(path==='/api/lora/readiness'&&req.method==='GET')return send(res,await checkLoraReadiness(await readJSON(MASTER)));
  if(path==='/api/lora/train-local'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString());
    const charId=data.character;
    if(!charId)throw new Error('キャラクターIDが必要です');
    startLocalLoraTraining(charId,data.steps??600);
    return send(res,{started:true,character:charId});
  }
  if(path==='/api/lora/train-local/status'&&req.method==='GET'){
    return send(res,localTrainingState);
  }
  if(path==='/api/lora/datasets'&&req.method==='GET')return send(res,await listTrainingDatasets(BUILD));
  if(path==='/api/lora/dataset'&&req.method==='GET'){
    const id=url.searchParams.get('id'),archive=await trainingZip(BUILD,id);
    res.writeHead(200,{'Content-Type':'application/zip','Content-Disposition':`attachment; filename="${id}-dataset.zip"`,'Cache-Control':'no-store'});
    return res.end(archive);
  }
  if(path==='/api/lora/notebook'&&req.method==='GET'){
    const notebook=await readFile(join(ROOT,'training/sdxl-lora.ipynb'));
    res.writeHead(200,{'Content-Type':'application/x-ipynb+json','Content-Disposition':'attachment; filename="manga-sdxl-lora.ipynb"','Cache-Control':'no-store'});
    return res.end(notebook);
  }
  if(path==='/api/local-config'&&req.method==='GET')return send(res,await readJSON(join(ROOT,'config/local.json'),{}));
  if(path==='/api/connection'&&req.method==='POST'){
    const {comfy_url}=JSON.parse((await body(req)).toString());const base=new URL(comfy_url);if(!['http:','https:'].includes(base.protocol))throw new Error('HTTP/HTTPS required');
    const response=await fetch(new URL('/object_info',base),{signal:AbortSignal.timeout(8000)});if(!response.ok)throw new Error('ComfyUI HTTP '+response.status);
    const catalog=await response.json(),names=Object.keys(catalog);return send(res,{connected:true,node_count:names.length,sam:names.filter(n=>/SAM3_Detect|Sam2Segmentation/.test(n)),line:names.filter(n=>/AnyLine/.test(n))});
  }
  if(path==='/api/asset'&&req.method==='POST'){
    const bytes=await body(req),info=inspectPNG(bytes,url.searchParams.get('role')!=='background');
    const requestedName=url.searchParams.get('name');
    const name=(requestedName&&/^[A-Za-z0-9_.-]+\.png$/.test(requestedName)&&!requestedName.includes('..'))?requestedName:'manual_'+hash(bytes.toString('base64')).slice(0,20)+'.png';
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
  if(path.startsWith('/candidates/'))return serveFile(res,safePath(join(BUILD,'candidates'),path.slice(11)));
  if(path==='/live'||path.startsWith('/live/'))return serveFile(res,safePath(join(BUILD,'live/viewer'),path==='/live'||path==='/live/'?'/index.html':path.slice(5)));
  if(path==='/viewer'||path.startsWith('/viewer/'))return serveFile(res,safePath(join(BUILD,'viewer'),(path==='/viewer'||path==='/viewer/')?'/index.html':path.slice(7)));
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
await recoverApprovalJournal({
  projectDir:PROJECT,
  dataDir:DATA,
  masterPath:MASTER,
  workingDraftPath:WORKING_DRAFT,
  readJSON,
  atomicJSON,
  hash,
  recordEdits,
});
await refreshPlan();
if(!existsSync(join(BUILD,'build_manifest.json'))) {
  console.log('Building first demo…');const head=await readJSON(join(DATA,'head.json'));const result=await runPython(['--mock','--revision',head.id]);
  if(result.code===0){await atomicJSON(join(DATA,'revisions',head.id,'manifest.json'),await readJSON(join(BUILD,'build_manifest.json')));await refreshPlan();}
  else {
    const message=sanitizeText(result.stderr||result.stdout||`Initial demo build failed (${result.code??'spawn error'})`);console.error('Initial demo build failed: '+message);
    await atomicJSON(join(BUILD,'status.json'),{running:false,started_at:Date.now()/1000,finished_at:Date.now()/1000,error:message,events:[{time:Date.now()/1000,panel_id:null,stage:'startup',action:'failed',error:message}]});
  }
}
const port=Number(process.env.PORT??4173),host=process.env.HOST??'127.0.0.1';
const PASSTHROUGH_ERROR_CODES=new Set(['DRAFT_CONFLICT','APPROVAL_REQUIRED','DRAFT_ALREADY_APPROVED','DRAFT_ALREADY_REJECTED','SYNC_PENDING']);
const server=http.createServer((req,res)=>{scheduleRoute(req,res).catch(error=>{if(error.code==='ENOENT')send(res,{error:'Not found'},404);else send(res,{error:sanitizeText(error.message||'Request failed'),...(PASSTHROUGH_ERROR_CODES.has(error.code)?{code:error.code}:{})},error.statusCode??400);});});
server.listen(port,host,()=>console.log(`Manga Gitflow Studio: http://${host}:${server.address().port}\nPython: ${PYTHON}`));
server.on('error',error=>{console.error(error.message);process.exitCode=1;});
