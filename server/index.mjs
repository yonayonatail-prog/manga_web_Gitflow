import http from 'node:http';
import { spawn } from 'node:child_process';
import { existsSync, readdirSync } from 'node:fs';
import { readFile, writeFile, mkdir, rename, readdir, copyFile, stat, appendFile } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import { resolve, dirname, join, basename, extname, sep, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { validateMaster, stableJSON } from '../shared/model.mjs';
import { extractExplicitDirectionNotes } from '../shared/semantic-diff.mjs';
import { inspectPNG } from './png.mjs';
import { zip } from './zip.mjs';
import { listTrainingDatasets, trainingZip, setWorkflowLora } from './comfy-studio.mjs';
import { exportViewer } from '../scripts/export.mjs';

const ROOT=resolve(dirname(fileURLToPath(import.meta.url)),'..');
const PROJECT=process.env.MANGA_PROJECT_DIR?resolve(process.env.MANGA_PROJECT_DIR):ROOT;
const DATA=join(PROJECT,'.manga'),MASTER=join(PROJECT,'master/script.json'),BUILD=join(PROJECT,'build'),CONFIG=join(PROJECT,'config/builder.json'),LOCAL_CONFIG=join(PROJECT,'config/local.json');
const HISTORY_DIR=join(PROJECT,'history'),EDITS_LOG=join(HISTORY_DIR,'edits.jsonl'),LEARNING_DIR=join(PROJECT,'learning'),DIFF_REPORT=join(LEARNING_DIR,'diff_report.json'),SKILL_CANDIDATES=join(LEARNING_DIR,'skill_candidates.json');
const QA_MOCK=join(BUILD,'qa-mock'),QA_COMFY=join(BUILD,'qa-comfy');
const LOG_TARGETS={build:{label:'Studio Build',dir:BUILD},mock:{label:'QA Mock',dir:QA_MOCK},comfy:{label:'QA Comfy',dir:QA_COMFY}};
const rel=path=>relative(PROJECT,path).split(sep).join('/')||'.';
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
const SECRET_ENV_VALUES=Object.entries(process.env).filter(([key,value])=>value&&value.length>=6&&/(KEY|TOKEN|SECRET|PASSWORD|AUTH|CREDENTIAL)/i.test(key)).map(([,value])=>value).sort((a,b)=>b.length-a.length);
function sanitizeText(value,limit=4000){
  let text=String(value??'');
  for(const secret of SECRET_ENV_VALUES)text=text.split(secret).join('[REDACTED]');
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
  const child=spawn(PYTHON,[join(ROOT,'build.py'),master,'--output',output,'--config',config,...args],{cwd:ROOT,windowsHide:true,env:{...process.env,PYTHONIOENCODING:'utf-8'}});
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

async function state(){
  const [master,manifest,settings,history,head]=await Promise.all([readJSON(MASTER),readJSON(join(BUILD,'build_manifest.json'),{panels:{}}),readJSON(CONFIG),readJSON(join(DATA,'history.json'),[]),readJSON(join(DATA,'head.json'))]);
  const lora_readiness = await checkLoraReadiness(master);
  return {master,manifest,settings,history,head,plan:cachedPlan,job:await jobView(settings?.mode),lora_readiness};
}
async function recordEdits(revision, edits=[], master=null){
  if(!Array.isArray(edits)||edits.length===0)return;
  await mkdir(HISTORY_DIR,{recursive:true});
  await mkdir(LEARNING_DIR,{recursive:true});
  await mkdir(join(DATA,'revisions',revision.id),{recursive:true});
  const timestamp=new Date().toISOString();
  const masterNotes=extractExplicitDirectionNotes(master);
  const normalizeExplicitNotes=(list)=>list.map(n=>({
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
    return {
      id:`edit_${revision.id}_${idx+1}`,
      timestamp,
      revision_id:revision.id,
      revision_number:revision.number,
      commit_message:revision.message,
      target_skill:item.target_skill||'name_layout',
      page_index:item.page_index??0,
      panel_id:item.panel_id??null,
      character:item.character??null,
      category:item.category??'編集',
      intent:String(item.intent||'').trim(),
      tags:Array.isArray(item.tags)?item.tags:[],
      include_in_learning:item.include_in_learning!==false,
      diffs:Array.isArray(item.diffs)?item.diffs:[],
      explicit_direction_notes:panelExplicit,
      inferred_classification:item.inferred_classification??null,
      backend:item.backend??null
    };
  });
  await atomicJSON(join(DATA,'revisions',revision.id,'edits.json'),formatted);
  const jsonl=formatted.map(e=>JSON.stringify(e)).join('\n')+'\n';
  await appendFile(EDITS_LOG,jsonl,'utf8');

  try {
    let allEdits=[];
    if(existsSync(EDITS_LOG)){
      const text=await readFile(EDITS_LOG,'utf8');
      allEdits=text.split('\n').filter(Boolean).map(l=>{try{return JSON.parse(l);}catch{return null;}}).filter(Boolean);
    }
    const report={
      generated_at:timestamp,
      latest_revision:{id:revision.id,number:revision.number,message:revision.message},
      total_edits:allEdits.length,
      by_skill:{
        name_layout:allEdits.filter(e=>e.target_skill==='name_layout').length,
        visual_direction:allEdits.filter(e=>e.target_skill==='visual_direction').length,
        prompt_generation:allEdits.filter(e=>e.target_skill==='prompt_generation').length,
        none:allEdits.filter(e=>e.target_skill==='none').length
      },
      panel_frequencies:allEdits.reduce((acc,e)=>{if(e.panel_id)acc[e.panel_id]=(acc[e.panel_id]||0)+1;return acc;},{})
    };
    await atomicJSON(DIFF_REPORT,report);

    const candidates={
      generated_at:timestamp,
      total_candidates:allEdits.filter(e=>e.include_in_learning&&(e.intent||e.tags?.length)).length,
      explicit_direction_notes:masterNotes.map(n=>({
        panel_id:n.panelId,
        dialogue_id:n.dialogueId,
        speaker:n.speakerName,
        note:n.directionNote,
        origin:'human_explicit',
        inferred:false
      })),
      rules:{
        name_layout:allEdits.filter(e=>e.target_skill==='name_layout'&&e.include_in_learning&&(e.intent||e.tags?.length)).map(e=>({panel_id:e.panel_id,intent:e.intent,tags:e.tags,diff_summary:e.diffs?.map(d=>d.summary||d.label).join(', ')||'',explicit_direction_notes:e.explicit_direction_notes??[],inferred_classification:e.inferred_classification??null,recorded_at:e.timestamp})),
        visual_direction:allEdits.filter(e=>e.target_skill==='visual_direction'&&e.include_in_learning&&(e.intent||e.tags?.length)).map(e=>({panel_id:e.panel_id,character:e.character,intent:e.intent,tags:e.tags,diff_summary:e.diffs?.map(d=>d.summary||d.label).join(', ')||'',explicit_direction_notes:e.explicit_direction_notes??[],inferred_classification:e.inferred_classification??null,recorded_at:e.timestamp})),
        prompt_generation:allEdits.filter(e=>e.target_skill==='prompt_generation'&&e.include_in_learning&&(e.intent||e.tags?.length)).map(e=>({panel_id:e.panel_id,backend:e.backend,intent:e.intent,tags:e.tags,diff_summary:e.diffs?.map(d=>d.summary||d.label).join(', ')||'',explicit_direction_notes:e.explicit_direction_notes??[],inferred_classification:e.inferred_classification??null,recorded_at:e.timestamp}))
      }
    };
    await atomicJSON(SKILL_CANDIDATES,candidates);
  }catch(e){console.error('Learning reports error:',e);}
}
async function createRevision(master,message,restoreManifest=null,edits=[]){
  validateMaster(master);
  const current=await readJSON(MASTER),oldHead=await readJSON(join(DATA,'head.json'));
  if(current&&oldHead&&hash(master)===hash(current)&&!restoreManifest)throw new Error('正本に変更がありません');
  // The current source revision keeps its completed artifact snapshot.
  if(oldHead){const oldManifest=await readJSON(join(BUILD,'build_manifest.json'),{panels:{}});await atomicJSON(join(DATA,'revisions',oldHead.id,'manifest.json'),oldManifest);}
  const history=await readJSON(join(DATA,'history.json'),[]);
  const revision={
    id:hash({master,parent:oldHead?.id,time:Date.now(),salt:randomUUID()}).slice(0,12),
    number:history.length+1,
    parent:oldHead?.id??null,
    message:message.trim()||'正本を更新',
    created_at:new Date().toISOString(),
    source_hash:hash(master),
    edits_count:Array.isArray(edits)?edits.length:0,
    edits_summary:Array.isArray(edits)&&edits.length>0?edits.map(e=>e.intent||e.tags?.[0]||e.category).filter(Boolean).slice(0,3).join(' / '):null
  };
  await atomicJSON(join(DATA,'revisions',revision.id,'master.json'),master);
  await atomicJSON(join(DATA,'revisions',revision.id,'manifest.json'),restoreManifest??await readJSON(join(BUILD,'build_manifest.json'),{panels:{}}));
  await recordEdits(revision,edits,master);
  await atomicJSON(MASTER,master);
  if(restoreManifest)await atomicJSON(join(BUILD,'build_manifest.json'),restoreManifest);
  await atomicJSON(join(DATA,'history.json'),[revision,...history]);await atomicJSON(join(DATA,'head.json'),revision);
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
async function updateStudioWorkflow(data){
  const settings=await readJSON(CONFIG);
  if(data.mode==='mock'||data.mode==='comfy'){
    if(data.mode==='comfy'){
      settings.workflows??={};
      for(const [stage,spec] of Object.entries((await localWorkflowPreset()).workflows)){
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
async function body(req){let length=0;const chunks=[];for await(const chunk of req){length+=chunk.length;if(length>24*1024*1024)throw new Error('ファイルは24MB以内にしてください');chunks.push(chunk);}return Buffer.concat(chunks);}
function send(res,data,code=200){res.writeHead(code,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify(data));}
function safePath(base,path){const file=resolve(base,'.'+path);if(file!==base&&!file.startsWith(base+sep))throw new Error('Invalid path');return file;}
const TYPES={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8','.json':'application/json; charset=utf-8','.png':'image/png','.svg':'image/svg+xml'};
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

async function route(req,res){
  const url=new URL(req.url,'http://localhost');const path=decodeURIComponent(url.pathname);
  if(req.method==='POST') {
    const origin=req.headers.origin;
    if(origin&&new URL(origin).host!==req.headers.host)return send(res,{error:'Origin mismatch'},403);
    if(busy)return send(res,{error:'ビルド中です。完了してから操作してください'},409);
    if(writingSettings)return send(res,{error:'接続設定を保存中です。完了してから操作してください'},409);
  }
  if(path==='/api/state'&&req.method==='GET')return send(res,await state());
  if(path==='/api/commit'&&req.method==='POST'){
    const data=JSON.parse((await body(req)).toString());validateMaster(data.master);
    for(const page of data.master.pages)for(const p of page.panels)for(const file of [p.asset?.file,p.background?.file,...(p.layers??[]).map(layer=>layer.asset),...(p.sfx??[]).map(item=>item.image)].filter(Boolean))if(!existsSync(join(BUILD,'assets',basename(file))))throw new Error('素材が見つかりません: '+file);
    await createRevision(data.master,data.message??'正本を更新',null,data.edits??data.intent_records??[]);return send(res,await state());
  }
  if(path==='/api/edits'&&req.method==='GET'){
    const revId=url.searchParams.get('revision');
    if(revId){
      if(!/^[a-f0-9]{12}$/.test(revId))throw new Error('Invalid revision');
      return send(res,await readJSON(join(DATA,'revisions',revId,'edits.json'),[]));
    }
    if(!existsSync(EDITS_LOG))return send(res,[]);
    const content=await readFile(EDITS_LOG,'utf8');
    const list=content.split('\n').filter(Boolean).map(l=>{try{return JSON.parse(l);}catch{return null;}}).filter(Boolean);
    return send(res,list.slice(-100).reverse());
  }
  if(path==='/api/learning-candidates'&&req.method==='GET'){
    return send(res,await readJSON(SKILL_CANDIDATES,{generated_at:null,total_candidates:0,rules:{name_layout:[],visual_direction:[],prompt_generation:[]}}));
  }
  if(path==='/api/diff-report'&&req.method==='GET'){
    return send(res,await readJSON(DIFF_REPORT,{generated_at:null,total_edits:0,by_skill:{},panel_frequencies:{}}));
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
const server=http.createServer((req,res)=>{route(req,res).catch(error=>{if(error.code==='ENOENT')send(res,{error:'Not found'},404);else send(res,{error:sanitizeText(error.message||'Request failed')},400);});});
server.listen(port,host,()=>console.log(`Manga Gitflow Studio: http://${host}:${port}\nPython: ${PYTHON}`));
server.on('error',error=>{console.error(error.message);process.exitCode=1;});