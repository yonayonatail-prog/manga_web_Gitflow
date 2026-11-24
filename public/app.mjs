import { isReferenceURL } from '/shared/reference-url.mjs';
import { COMPOSITION_PRESETS, applyCompositionPreset, detectCompositionPreset, expandCompositionPresets } from '/shared/composition-presets.mjs';
import { planBatchAssetMatches } from '/shared/batch-match.mjs';
import { mountBoundaryEditor } from './boundary-editor.mjs';
import { openComfyStudio } from './comfy-studio.mjs';
import { STAGES, LABELS, LAYOUTS, downstream, stageInput, stableJSON, validateMaster, allPanels, panelLayers, staticEffect, isLayerAssetLocked } from '/shared/model.mjs';
import { analyzeSemanticDiff, SKILL_CATEGORIES, PRESET_TAGS } from '/shared/semantic-diff.mjs';
import { draftSignature, sameDraftBase } from '/shared/working-draft.mjs';
import { renderPage, renderReader, renderPageToCanvas, renderVerticalStripToCanvas, canvasToBlob, buildStoredZip } from '/shared/renderer.mjs';
import { BALLOON_SHAPE_META, TAIL_STYLE_META, balloonIconHTML, normalizeBalloonShape, resolveTailStyle, suggestSpeakerTail } from '/shared/balloon-svg.mjs';
import {
  BACKGROUND_CATEGORIES,
  BACKGROUND_PALETTES,
  BACKGROUND_PRESET_META,
  CUTOUT_MODES,
  getBackgroundPresetMeta,
  getPresetThumbnailDataURL,
  isPresetBackgroundType,
  presetUsesCenterHandle,
  resolveBackgroundOptions
} from '/shared/background-presets.mjs';
import { TUTORIAL_STEPS, BEGINNER_GUIDES, TECH_GUIDES, createBrainstormPrompt, createPanelPrompt } from '/guides.mjs';
import { createReferenceAssetsController } from './reference-assets-panel.mjs';
import { openSketchLayerEditor } from './sketch-layer-editor.mjs';
import { createDraftHistory } from './draft-history.mjs';
import { createVisualPlanController } from './visual-plan-panel.mjs';
import { appendTranscriptText, createVoiceInputController, reasonSourceLabel, resolveReasonSource, voiceDockHTML, voiceMicButtonHTML } from './voice-input.mjs';

const $=selector=>document.querySelector(selector),esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths={grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',book:'M12 5v15 M3 4c4-1 6 0 9 2 3-2 5-3 9-2v15c-4-1-6 0-9 2-3-2-5-3-9-2z',code:'m8 5-6 7 6 7 m8-14 6 7-6 7 m-3-16-2 18',history:'M3 11a9 9 0 1 1 3 8 M3 4v7h7 M12 7v5l4 2',settings:'m9 3-.8 3-2.7 1.5-3-.8-2 3.5 2.2 2.2v3.1L.5 17.7l2 3.5 3-.8 2.7 1.5.8 3h4l.8-3 2.7-1.5 3 .8 2-3.5-2.2-2.2v-3.1L21.5 10l-2-3.5-3 .8-2.7-1.5L13 3z M15 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0',play:'m8 4 12 8-12 8z',commit:'M9 12H2 M22 12h-7 M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',download:'M12 3v12 m-5-5 5 5 5-5 M4 16v5h16v-5',plus:'M12 5v14 M5 12h14',arrow:'M4 12h16 m-6-6 6 6-6 6',check:'m5 12 4 4 10-10',layers:'m12 3 10 6-10 6L2 9z m-10 12 10 6 10-6 M2 15l10 6 10-6',upload:'M12 16V3 m-5 5 5-5 5 5 M3 16v5h18v-5',close:'m6 6 12 12 M6 18 18 6',lock:'M6 10h12v11H6z M8 10V6a4 4 0 0 1 8 0v4',eye:'M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',file:'M5 3h9l5 5v13H5z M14 3v5h5 M8 12h8 M8 16h8',trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',phone:'M6 2h12v20H6z M10 18h4',help:'M9.5 9a3 3 0 1 1 4.8 2.4c-1.5 1-2.3 1.6-2.3 3.1 M12 19h.01 M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20',spark:'m12 2 1.8 6.2L20 10l-6.2 1.8L12 18l-1.8-6.2L4 10l6.2-1.8z'};
const icon=name=>`<svg class="icon" viewBox="0 0 24 26" aria-hidden="true"><path d="${paths[name]??paths.file}"/></svg>`;
const UI_MODE_KEY='manga-gitflow-ui-mode',TOUR_KEY='manga-gitflow-tutorial-step';
const readLocal=(key,fallback=null)=>{try{return localStorage.getItem(key)??fallback;}catch{return fallback;}},writeLocal=(key,value)=>{try{localStorage.setItem(key,String(value));}catch{}};
let state,draft,view='name',pageId,selected,tab='direction',locale='ja',cleanup=[],toastTimer,pollTimer,pollBusy=false,sourceText='',zoom=100,transcript=false,scrollReader=false,motionPreview=false,assetRole='character',assetTarget=null,motionTarget=null,uiMode=readLocal(UI_MODE_KEY),tutorialStep=Number(readLocal(TOUR_KEY,'0')),docsAudience='beginner',promptFormat='detailed';
let activeItem=null,quickInspectorVisible=false,quickInspectorPos=null,clipboardDialogue=null,quickNameTextTab='bg_prompt',bgPickerCategory='all';
let panelReasons={},overallReason='',panelEditsHistory=new Map(),applyingHistory=false;
let workingBase,workingVersion=null,savedSignature,workingError=null,workingOperation=null,workingConflict=false;
const draftHistory=createDraftHistory({maxEntries:80});
const layers=new Set(['background','character','effects','balloon','text']);
const OPERATION_LABELS={validate:'Validate',plan:'Plan',mock:'Mock',comfy:'Comfy',rebuild:'Rebuild'};
let buildLogTarget='build',buildLogRequest=0;
const advanced=()=>uiMode==='advanced';
async function api(path,data,raw=false){const response=await fetch(path,{method:data===undefined?'GET':'POST',headers:data===undefined?{}:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});const result=await response.json();if(!response.ok)throw Object.assign(new Error(result.error??'通信に失敗しました'),{code:result.code,status:response.status});return result;}
function toast(message,error=false){const el=$('#toast');el.textContent=message;el.className='visible'+(error?' error':'');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.className='',5500);}
function imageType(file){const name=file.name.toLowerCase(),declared=file.type.toLowerCase();if(['image/png','image/webp','image/gif','image/jpeg','image/jpg'].includes(declared))return declared;if(name.endsWith('.png'))return'image/png';if(name.endsWith('.webp'))return'image/webp';if(name.endsWith('.gif'))return'image/gif';if(name.endsWith('.jpg')||name.endsWith('.jpeg'))return'image/jpeg';return declared;}
async function imageAsPNG(file,allowOpaque=false){
  const type=imageType(file);if(['image/jpeg','image/jpg'].includes(type)&&!allowOpaque)throw new Error('JPEG／JPGは透明情報を持てないため人物素材には使えません。「かんたん貼り付け」または透過PNGを使ってください。');
  if(!['image/png','image/webp','image/gif','image/jpeg','image/jpg'].includes(type))throw new Error('PNG、WebP、GIF、JPEGのいずれかを選んでください。');
  if(type==='image/png')return {body:file,converted:false,source:type};
  const url=URL.createObjectURL(file);
  try {
    const image=await new Promise((resolve,reject)=>{const element=new Image();element.onload=()=>resolve(element);element.onerror=()=>reject(new Error('画像を読み込めませんでした'));element.src=url;});
    if(!image.naturalWidth||!image.naturalHeight||image.naturalWidth>12000||image.naturalHeight>12000)throw new Error('画像サイズは1〜12000pxにしてください');
    const canvas=document.createElement('canvas');canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;canvas.getContext('2d').drawImage(image,0,0);
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));if(!blob)throw new Error('PNGへ変換できませんでした');
    return {body:blob,converted:true,source:type};
  } finally {URL.revokeObjectURL(url);}
}
function openAssetPicker(role,target=null){assetRole=role;assetTarget=target;const input=$('#import-asset');input.accept=['character','character-layer','sfx'].includes(role)?'image/png,image/webp,image/gif,.png,.webp,.gif':'image/png,image/webp,image/gif,image/jpeg,.png,.webp,.gif,.jpg,.jpeg';input.click();}
const changed=()=>stableJSON(draft)!==stableJSON(state.master);
const workingSnapshot=()=>({master:draft,panel_reasons:panelReasons,overall_reason:overallReason});
const hasUnsavedWork=()=>Boolean(draft)&&draftSignature(workingSnapshot())!==savedSignature;
const staleWorkingBase=()=>!sameDraftBase(workingBase,state.source_base);
const hasWorkingConflict=()=>workingConflict||staleWorkingBase();

const pendingApproval=()=>state?.pending_approval??null;
const isApprovalEdited=()=>Boolean(pendingApproval()&&(pendingApproval().edited_after_stage||hasUnsavedWork()||(workingVersion&&pendingApproval().staged_draft_version&&workingVersion!==pendingApproval().staged_draft_version)));
function approvalSyncBadgeHTML(){
  const badges=[];
  const sync=state?.approval_sync;
  if(sync){
    if(sync.failed_count>0){
      const err=(sync.items?.[0]?.last_error??'同期に失敗しました').slice(0,200);
      badges.push(`<span class="badge" style="margin-left:6px;background:#b91c1c;color:#fff;font-size:10px;padding:2px 6px;border-radius:4px;" title="${esc('正本は確定済みです。Sheets同期は再試行待ち: '+err)}">Sheets再同期待ち(${sync.failed_count})</span>`);
    }else if(sync.pending_count>0){
      badges.push(`<span class="badge" style="margin-left:6px;background:#0369a1;color:#fff;font-size:10px;padding:2px 6px;border-radius:4px;" title="正本は確定済みです。WorkerがSheets等へ反映中です。">Sheets同期中(${sync.pending_count})</span>`);
    }
  }
  const sSync=state?.sheets_sync;
  if(sSync){
    if(sSync.failed_count>0){
      const err=(sSync.items?.find(i=>i.status==='FAILED')?.last_error??'同期に失敗しました').slice(0,200);
      badges.push(`<span class="badge" style="margin-left:6px;background:#b91c1c;color:#fff;font-size:10px;padding:2px 6px;border-radius:4px;" title="${esc('Sheets連携エラー: '+err)}">Sheets連携エラー(${sSync.failed_count})</span>`);
    }else if(sSync.pending_count>0){
      const label=(sSync.pending_actions??[]).includes('EXTRACT_SKILLS')&&!(sSync.pending_actions??[]).includes('SYNC_MASTER')?'Skill抽出待ち':'正本同期中';
      badges.push(`<span class="badge" style="margin-left:6px;background:#0f766e;color:#fff;font-size:10px;padding:2px 6px;border-radius:4px;" title="Workerの次回ポーリングでSheetsへ反映されます。">${label}(${sSync.pending_count})</span>`);
    }
  }
  return badges.join('');
}
function workingStatusHTML(){
  const conflict=hasWorkingConflict();
  const pending=pendingApproval();
  const label=conflict?'作業保存が競合':workingError?'作業保存・確定に失敗':workingOperation==='save'?'作業保存中…'
    :workingOperation==='commit'?'確定中…':workingOperation==='reject'?'却下中…'
    :pending?(isApprovalEdited()?'承認待ち（PC修正あり）':'承認待ち')
    :hasUnsavedWork()?'未保存':workingVersion?'作業保存済み・未コミット':'コミット済み';
  const canArchive=!pending&&conflict&&staleWorkingBase()&&workingVersion&&!hasUnsavedWork()&&!workingOperation;
  return `<span class="dot ${conflict||workingError||hasUnsavedWork()||pending?'dirty':''}"></span><span title="${esc(workingError??'')}">${label}</span>${approvalSyncBadgeHTML()}${conflict?'<button class="quiet small" data-action="download-draft">作業データを保存</button>':''}${canArchive?'<button class="quiet small" data-action="archive-draft">退避して正本を開く</button>':''}`;
}
function updateWorkingStatus(){
  document.querySelectorAll('[data-working-status]').forEach(status=>{status.innerHTML=workingStatusHTML();});
  const save=$('[data-action="save-draft"]');
  if(save)save.disabled=Boolean(workingOperation)||!hasUnsavedWork();
  const commit=$('[data-action="commit"]');
  if(commit)commit.disabled=Boolean(workingOperation)||hasWorkingConflict()||!changed()||state.job.running;
  const reject=$('[data-action="reject-approval"]');
  if(reject)reject.disabled=Boolean(workingOperation)||state.job.running||!pendingApproval();
}
async function persistWorkingDraft(snapshot){
  const signature=draftSignature(snapshot);
  if(workingVersion&&signature===savedSignature)return;
  const saved=await api('/api/draft',{...workingBase,...snapshot,expected_version:workingVersion});
  workingVersion=saved.version;
  savedSignature=signature;
  workingError=null;
}
async function reportWorkingFailure(error){
  workingError=error.message;
  if(error.code==='DRAFT_CONFLICT')workingConflict=true;
  try{setState(await api('/api/state'),true);}catch{}
  toast(error.message,true);
}
async function saveWorkingDraft(){
  if(!draft||workingOperation||!hasUnsavedWork())return;
  workingOperation='save';
  updateWorkingStatus();
  try{
    await persistWorkingDraft(structuredClone(workingSnapshot()));
    toast('作業を保存しました');
  }catch(error){
    await reportWorkingFailure(error);
  }finally{
    workingOperation=null;
    updateWorkingStatus();
    const strip=$('.build-strip');if(strip)strip.outerHTML=buildStrip();
  }
}
function downloadWorkingDraft(){
  const file=new Blob([JSON.stringify({...workingBase,...workingSnapshot()},null,2)],{type:'application/json'});
  const url=URL.createObjectURL(file),link=document.createElement('a');
  link.href=url;
  link.download='working-draft-recovery.json';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function archiveWorkingDraft(){
  if(!workingVersion||!staleWorkingBase()||hasUnsavedWork()||workingOperation)return;
  const dialog=modal(`${modalHeading('作業保存を退避')}`
    +'<p class="help-text">現在の作業保存を別ファイルに移し、更新された正本を開きます。</p>'
    +'<div class="modal-actions"><button data-close>キャンセル</button><button class="primary" id="confirm-draft-archive">退避して正本を開く</button></div>');
  $('#confirm-draft-archive').onclick=async event=>{
    event.currentTarget.disabled=true;
    workingOperation='archive';
    try{
      const next=await api('/api/state');
      const {archive}=await api('/api/draft/archive',{version:workingVersion});
      if(hasUnsavedWork()){
        workingVersion=null;
        setState(next,true);
      }else setState(next);
      dialog.close();
      render();
      toast('作業保存を退避しました: '+archive);
    }catch(error){
      await reportWorkingFailure(error);
      const button=$('#confirm-draft-archive');if(button)button.disabled=false;
    }finally{
      workingOperation=null;
      updateWorkingStatus();
    }
  };
}
function rejectApprovalModal(){
  const pending=pendingApproval();
  if(!pending||workingOperation||state.job.running)return;
  const dialog=modal(`${modalHeading('AI提案を却下して戻す')}`
    +`<p class="help-text">承認待ちの作業データ（${esc(pending.trigger??'Worker提案')}）を退避し、正本を変更せず元に戻します。AppSheet / Sheets 側も同期ジョブで元へ戻されます。</p>`
    +'<div class="modal-actions"><button data-close>キャンセル</button><button class="primary" id="confirm-approval-reject">却下して戻す</button></div>');
  $('#confirm-approval-reject').onclick=async event=>{
    event.currentTarget.disabled=true;
    workingOperation='reject';
    updateWorkingStatus();
    try{
      const next=await api('/api/approval/reject',{
        approval_id:pending.approval_id,
        expected_version:workingVersion??pending.current_draft_version,
        actor:'studio',
      });
      setState(next);
      dialog.close();
      render();
      toast('AI提案を却下し退避しました（正本は変更していません）');
    }catch(error){
      await reportWorkingFailure(error);
      const button=$('#confirm-approval-reject');if(button)button.disabled=false;
    }finally{
      workingOperation=null;
      updateWorkingStatus();
    }
  };
}
const currentPage=()=>draft.pages.find(p=>p.id===pageId)??draft.pages[0];
const currentPanel=()=>currentPage().panels.find(p=>p.id===selected)??currentPage().panels[0];
function editableLayers(panel=currentPanel()) {
  if(!Array.isArray(panel.layers)||!panel.layers.length)panel.layers=panelLayers(panel).map(layer=>structuredClone(layer));
  return panel.layers;
}
const characterLayers=(panel=currentPanel())=>panelLayers(panel).filter(layer=>layer.type==='character');
function effectList(panel=currentPanel()) {
  if(Array.isArray(panel.effects))return panel.effects;
  const legacy=panel.effects;panel.effects=legacy&&legacy!=='none'?[{id:'effect_'+crypto.randomUUID().slice(0,8),preset:legacy,intensity:.5,center:{x:.5,y:.5}}]:[];return panel.effects;
}
function setPath(object,path,value){const parts=path.split('.');let target=object;for(const part of parts.slice(0,-1))target=target[part];target[parts.at(-1)]=value;}
function valuePath(object,path){return path.split('.').reduce((value,key)=>value?.[key],object);}
function findPanelEntryInDraft(panelId,sourceMaster=draft){
  for(let pageIndex=0;pageIndex<(sourceMaster?.pages??[]).length;pageIndex++){
    const page=sourceMaster.pages[pageIndex];
    const panels=page?.panels??[];
    for(let panelIndex=0;panelIndex<panels.length;panelIndex++){
      if(panels[panelIndex].id===panelId)return {page,panel:panels[panelIndex],pageIndex,panelIndex};
    }
  }
  return null;
}
function getPanelReasonEntry(panelId){
  return panelReasons[panelId]??{text:'',source:'none'};
}
function setPanelReasonEntry(panelId,text,mode='manual'){
  const prev=getPanelReasonEntry(panelId);
  const nextText=String(text??'');
  const nextSource=resolveReasonSource(prev.source,mode,nextText);
  if(!nextText.trim()&&nextText===''){
    delete panelReasons[panelId];
    return {text:'',source:'none'};
  }
  panelReasons[panelId]={text:nextText,source:nextSource};
  return panelReasons[panelId];
}
function updateUndoRedoButtonsDOM(){
  const st=draftHistory.status();
  document.querySelectorAll('[data-action="undo"]').forEach(btn=>{btn.disabled=!st.canUndo;});
  document.querySelectorAll('[data-action="redo"]').forEach(btn=>{btn.disabled=!st.canRedo;});
}
function recordUndoCheckpoint(opts={}){
  if(applyingHistory||!draft)return;
  draftHistory.push({draft,panelReasons,overallReason,pageId,selected},opts);
  updateUndoRedoButtonsDOM();
}
function performUndo(){
  const snap=draftHistory.undo();
  if(!snap)return false;
  applyingHistory=true;
  try{
    draft=snap.draft;
    panelReasons=snap.panelReasons??{};
    overallReason=snap.overallReason??'';
    pageId=draft.pages.some(p=>p.id===snap.pageId)?snap.pageId:draft.pages[0].id;
    selected=currentPage().panels.some(p=>p.id===snap.selected)?snap.selected:currentPage().panels[0].id;
    if(activeItem&&!currentPage().panels.some(p=>p.id===activeItem.panelId)){
      activeItem=null;
      quickInspectorVisible=false;
    }
    render();
    if(quickInspectorVisible)renderQuickInspector(true);
    toast('操作を元に戻しました (Undo)');
    return true;
  }finally{
    applyingHistory=false;
    updateUndoRedoButtonsDOM();
  }
}
function performRedo(){
  const snap=draftHistory.redo();
  if(!snap)return false;
  applyingHistory=true;
  try{
    draft=snap.draft;
    panelReasons=snap.panelReasons??{};
    overallReason=snap.overallReason??'';
    pageId=draft.pages.some(p=>p.id===snap.pageId)?snap.pageId:draft.pages[0].id;
    selected=currentPage().panels.some(p=>p.id===snap.selected)?snap.selected:currentPage().panels[0].id;
    if(activeItem&&!currentPage().panels.some(p=>p.id===activeItem.panelId)){
      activeItem=null;
      quickInspectorVisible=false;
    }
    render();
    if(quickInspectorVisible)renderQuickInspector(true);
    toast('操作をやり直しました (Redo)');
    return true;
  }finally{
    applyingHistory=false;
    updateUndoRedoButtonsDOM();
  }
}
async function refreshEditsCache(){
  try{
    const list=await api('/api/edits');
    const nextMap=new Map();
    for(const item of Array.isArray(list)?list:[]){
      if(!item?.panel_id)continue;
      if(!nextMap.has(item.panel_id))nextMap.set(item.panel_id,[]);
      nextMap.get(item.panel_id).push(item);
    }
    panelEditsHistory=nextMap;
    renderPanelHistoryAreaDOM();
  }catch{
    // 履歴取得失敗で編集作業を止めない
  }
}
function panelHistoryItemsHTML(panelId){
  const items=(panelEditsHistory.get(panelId)??[]).filter(item=>(item.reason||item.intent||item.direction_intent||(item.changed_paths?.length))).slice(0,4);
  if(!items.length)return '<p class="help-text" style="margin:4px 0 0">このコマの保存済み修正理由履歴はまだありません。</p>';
  return `<div class="panel-reason-history-list">${items.map(item=>`
    <div class="panel-reason-history-item">
      <div class="panel-reason-history-meta">
        <span class="mono">rev ${esc(item.revision_before??Math.max(0,(item.revision_number??1)-1))} → ${esc(item.revision_after??item.revision_number??'?')}</span>
        ${item.reason_source&&item.reason_source!=='none'?`<span class="voice-source-badge">${esc(reasonSourceLabel(item.reason_source))}</span>`:''}
        ${item.changed_paths?.length?`<span class="mono muted">${esc(item.changed_paths.map(p=>p.replace(/^pages\.\d+\.(panels\.\d+\.)?/,'')).slice(0,3).join(', '))}</span>`:''}
      </div>
      ${(item.reason||item.intent)?`<div class="panel-reason-history-text"><strong>理由:</strong> ${esc(item.reason||item.intent)}</div>`:''}
      ${item.direction_intent?`<div class="panel-reason-history-intent"><strong>演出意図:</strong> ${esc(item.direction_intent)}</div>`:''}
    </div>
  `).join('')}</div>`;
}
function renderPanelHistoryAreaDOM(){
  const host=document.querySelector('[data-panel-history-host]');
  if(!host)return;
  const pid=host.dataset.panelHistoryHost;
  host.innerHTML=panelHistoryItemsHTML(pid);
}
function ensureVoiceDockRoot(){
  let root=$('#voice-dock-root');
  if(!root){
    root=document.createElement('div');
    root.id='voice-dock-root';
    document.body.append(root);
    root.addEventListener('click',async event=>{
      const stopBtn=event.target.closest('[data-voice-dock="stop"]');
      if(stopBtn){await voiceController.stopRecording();return;}
      const cancelBtn=event.target.closest('[data-voice-dock="cancel"]');
      if(cancelBtn){voiceController.cancelRecording();toast('録音を破棄しました');return;}
      const retryBtn=event.target.closest('[data-voice-retry]');
      if(retryBtn){await voiceController.retryFailure(retryBtn.dataset.voiceRetry);return;}
      const dismissBtn=event.target.closest('[data-voice-dismiss]');
      if(dismissBtn){voiceController.dismissFailure(dismissBtn.dataset.voiceDismiss);return;}
    });
  }
  return root;
}
function syncVoiceButtonsDOM(voiceState){
  const session=voiceState?.activeSession;
  document.querySelectorAll('[data-voice-action]').forEach(btn=>{
    const panelId=btn.dataset.voicePanelId||'';
    const targetType=btn.dataset.voiceTargetType||'';
    const targetId=btn.dataset.voiceTargetId||'';
    const fieldLabel=btn.dataset.voiceFieldLabel||'メモ';
    const isRec=voiceState?.status==='recording'&&session&&session.panelId===panelId&&session.targetType===targetType&&(session.targetId??'')===targetId;
    const isTrans=voiceState?.status==='transcribing'&&session&&session.panelId===panelId&&session.targetType===targetType&&(session.targetId??'')===targetId;
    const isBusyOther=(voiceState?.status==='recording'||voiceState?.status==='transcribing')&&!isRec&&!isTrans;
    const compact=btn.classList.contains('compact');
    btn.dataset.voiceAction=isRec?'stop':'start';
    btn.classList.toggle('is-recording',isRec);
    btn.classList.toggle('is-transcribing',isTrans);
    btn.disabled=Boolean(isTrans||isBusyOther);
    btn.setAttribute('aria-pressed',isRec?'true':'false');
    btn.textContent=isRec?`⏹ 停止 (${Math.floor((session.elapsedMs||0)/1000)}s)`:isTrans?'変換中…':isBusyOther?'🔒 他録音中':(compact?'🎤':`🎤 ${fieldLabel}`);
  });
}
function renderVoiceDock(voiceState){
  const root=ensureVoiceDockRoot();
  root.innerHTML=voiceDockHTML(voiceState,{
    currentSelectedPanelId:selected??null,
    getPanelCaption:id=>panelCaption(id)
  });
  syncVoiceButtonsDOM(voiceState);
}
function syncPanelMemoFieldsDOM(panelId,targetType,targetId){
  const entry=findPanelEntryInDraft(panelId);
  if(!entry)return;
  const panel=entry.panel;
  if(targetType==='panel_direction_note'){
    const el=document.querySelector(`[data-panel-direction-note="${CSS.escape(panelId)}"]`);
    if(el&&el.value!==(panel.direction_note??''))el.value=panel.direction_note??'';
  }else if(targetType==='panel_reason'){
    const reasonEntry=getPanelReasonEntry(panelId);
    const el=document.querySelector(`[data-panel-reason="${CSS.escape(panelId)}"]`);
    if(el&&el.value!==reasonEntry.text)el.value=reasonEntry.text;
    const badge=document.querySelector(`[data-reason-source-badge="${CSS.escape(panelId)}"]`);
    if(badge){
      badge.textContent=reasonSourceLabel(reasonEntry.source);
      badge.dataset.source=reasonEntry.source;
    }
    const modalInput=document.querySelector(`#modal [data-intent-input="${CSS.escape(panelId)}"]`);
    if(modalInput&&modalInput.value!==reasonEntry.text)modalInput.value=reasonEntry.text;
    const modalBadge=document.querySelector(`#modal [data-modal-reason-source="${CSS.escape(panelId)}"]`);
    if(modalBadge){
      modalBadge.textContent=reasonSourceLabel(reasonEntry.source);
      modalBadge.dataset.source=reasonEntry.source;
    }
  }else if(targetType==='panel_direction'){
    const qEl=document.querySelector(`[data-quick-panel-direction="${CSS.escape(panelId)}"]`);
    if(qEl&&qEl.value!==(panel.direction??''))qEl.value=panel.direction??'';
    if(currentPanel()?.id===panelId){
      const el=document.querySelector('.inspector [data-field="direction"]');
      if(el&&el.value!==(panel.direction??''))el.value=panel.direction??'';
    }
  }else if(targetType==='background_prompt'){
    const val=panel.background?.prompt??'';
    const qEl=document.querySelector(`[data-quick-bg-prompt="${CSS.escape(panelId)}"]`);
    if(qEl&&qEl.value!==val)qEl.value=val;
    if(currentPanel()?.id===panelId){
      const rEl=document.querySelector('.inspector [data-field="background.prompt"]');
      if(rEl&&rEl.value!==val)rEl.value=val;
    }
  }else if(targetType==='dialogue_direction_note'){
    const idx=(panel.dialogue??[]).findIndex(d=>d.id===targetId);
    const d=idx>=0?panel.dialogue[idx]:null;
    if(d){
      const qEl=document.querySelector(`[data-quick-dialogue-note="${CSS.escape(targetId)}"]`);
      if(qEl&&qEl.value!==(d.direction_note??''))qEl.value=d.direction_note??'';
      if(currentPanel()?.id===panelId){
        const rEl=document.querySelector(`.inspector [data-field="dialogue.${idx}.direction_note"]`);
        if(rEl&&rEl.value!==(d.direction_note??''))rEl.value=d.direction_note??'';
      }
    }
  }else if(targetType==='dialogue_text'){
    const idx=(panel.dialogue??[]).findIndex(d=>d.id===targetId);
    const d=idx>=0?panel.dialogue[idx]:null;
    if(d){
      const qEl=document.querySelector(`[data-quick-dialogue-text="${CSS.escape(targetId)}"]`);
      if(qEl&&qEl.value!==(d.text??''))qEl.value=d.text??'';
      if(currentPanel()?.id===panelId){
        const rEl=document.querySelector(`.inspector [data-field="dialogue.${idx}.text"]`);
        if(rEl&&rEl.value!==(d.text??''))rEl.value=d.text??'';
      }
    }
  }
}
const voiceController=createVoiceInputController({
  onStateChange:voiceState=>renderVoiceDock(voiceState),
  onError:msg=>toast(msg,true),
  onApplyTranscript:(session,transcript)=>{
    const entry=findPanelEntryInDraft(session.panelId);
    if(!entry){
      toast(`対象コマ ${session.panelId} が見つからないため文字起こしを適用できませんでした`,true);
      return;
    }
    const panel=entry.panel;
    if(session.targetType==='panel_direction_note'){
      panel.direction_note=appendTranscriptText(panel.direction_note??'',transcript);
    }else if(session.targetType==='panel_reason'){
      const prev=getPanelReasonEntry(session.panelId);
      const nextText=appendTranscriptText(prev.text,transcript);
      setPanelReasonEntry(session.panelId,nextText,'voice');
    }else if(session.targetType==='panel_direction'){
      panel.direction=appendTranscriptText(panel.direction??'',transcript);
    }else if(session.targetType==='background_prompt'){
      panel.background??={type:'white'};
      panel.background.prompt=appendTranscriptText(panel.background.prompt??'',transcript);
    }else if(session.targetType==='dialogue_direction_note'){
      const d=(panel.dialogue??[]).find(item=>item.id===session.targetId);
      if(!d){toast('対象セリフが見つかりませんでした',true);return;}
      d.direction_note=appendTranscriptText(d.direction_note??'',transcript);
    }else if(session.targetType==='dialogue_text'){
      const d=(panel.dialogue??[]).find(item=>item.id===session.targetId);
      if(!d){toast('対象セリフが見つかりませんでした',true);return;}
      d.text=appendTranscriptText(d.text??'',transcript);
    }
    syncPanelMemoFieldsDOM(session.panelId,session.targetType,session.targetId);
    updateDraft({renderPreview:session.targetType==='dialogue_text'||session.targetType==='panel_direction'});
    toast(`コマ ${panel.id} の「${session.fieldLabel}」に追記しました（未コミット）`);
  }
});
function handleVoiceButtonClick(button){
  const action=button?.dataset?.voiceAction;
  if(!action)return false;
  if(action==='stop'){
    voiceController.stopRecording();
    return true;
  }
  const panelId=button.dataset.voicePanelId||currentPanel()?.id;
  const panelSlot=button.dataset.voicePanelSlot?Number(button.dataset.voicePanelSlot):currentPanel()?.layout?.slot;
  const targetType=button.dataset.voiceTargetType||'panel_direction_note';
  const targetId=button.dataset.voiceTargetId||'';
  const fieldLabel=button.dataset.voiceFieldLabel||'メモ';
  voiceController.startRecording({panelId,panelSlot,targetType,targetId,fieldLabel});
  return true;
}
function setState(next,preserveDraft=false,savedDraft=null){
  state=next;
  refAssetsUI.syncFromState(next);
  visualPlanUI.syncFromState(next);
  if(!preserveDraft){
    draft=structuredClone(savedDraft?.master??state.master);
    panelReasons=structuredClone(savedDraft?.panel_reasons??{});
    overallReason=savedDraft?.overall_reason??'';
    workingBase=savedDraft??next.source_base;
    workingBase={base_revision:workingBase.base_revision,base_source_hash:workingBase.base_source_hash};
    workingVersion=savedDraft?.version??null;
    savedSignature=draftSignature(workingSnapshot());
    workingConflict=false;
    workingError=null;
  }
  pageId=draft.pages.some(p=>p.id===pageId)?pageId:draft.pages[0].id;
  selected=currentPage().panels.some(p=>p.id===selected)?selected:currentPage().panels[0].id;
  if(!preserveDraft){
    draftHistory.reset({draft,panelReasons,overallReason,pageId,selected});
    refreshEditsCache();
  }
  updateWorkingStatus();
}
function applyMasterPack(rawText,toastMessage){
  const master=expandCompositionPresets(JSON.parse(String(rawText).replace(/^\uFEFF/,'')),draft);
  draft=master;
  panelReasons={};
  overallReason='';
  sourceText='';
  pageId=draft.pages[0].id;
  selected=currentPage().panels[0].id;
  activeItem=null;
  quickInspectorVisible=false;
  motionTarget=null;
  if(locale!=='ja'&&!Object.hasOwn(draft.locales??{},locale))locale='ja';
  render();
  toast(toastMessage);
}
function statuses(panel=currentPanel()) {
  const server=state.plan?.panels?.[panel.id]??{},result={};
  STAGES.forEach(s=>result[s]=server[s]?.status??'dirty');
  if(changed()) {
    const old=allPanels(state.master).find(p=>p.panel.id===panel.id);
    if(!old)STAGES.forEach(s=>result[s]='dirty');
    else for(const stage of STAGES)if(stableJSON(stageInput(draft,currentPage(),panel,stage,state.settings))!==stableJSON(stageInput(state.master,old.page,old.panel,stage,state.settings)))downstream(stage).forEach(s=>result[s]='dirty');
  }
  if(panel.asset?.locked){['script','visual','raw','line'].forEach(s=>result[s]='skipped');}
  return result;
}
function options(list,current){return list.map(([value,label])=>`<option value="${esc(value)}" ${value===current?'selected':''}>${esc(label)}</option>`).join('');}
function field(label,path,{type='text',values,suggestions,rows,step,min,max,scope='panel',help,placeholder,defaultValue,valueType,voice=null}={}) {
  const object=scope==='master'?draft:scope==='page'?currentPage():currentPanel(),rawValue=valuePath(object,path),value=rawValue!==undefined?rawValue:defaultValue,attrs=`data-field="${esc(path)}" data-scope="${scope}"${valueType?` data-value-type="${esc(valueType)}"`:''}`;
  const placeholderAttr=placeholder!==undefined?` placeholder="${esc(placeholder)}"`:'';
  const listId=!values&&!rows&&Array.isArray(suggestions)&&suggestions.length?`datalist-${path.replace(/[^a-zA-Z0-9_-]/g,'-')}-${scope}`:'';
  let input;
  if(values&&value!==undefined&&!values.some(([option])=>option===value))values=[[value,value],...values];
  if(values)input=`<select ${attrs}>${options(values,value)}</select>`;
  else if(rows)input=`<textarea ${attrs} rows="${rows}"${placeholderAttr}>${esc(value)}</textarea>`;
  else input=`<input ${attrs} type="${type}" value="${esc(value)}"${placeholderAttr}${listId?` list="${esc(listId)}"`:''} ${step!==undefined?`step="${step}"`:''} ${min!==undefined?`min="${min}"`:''} ${max!==undefined?`max="${max}"`:''}>${listId?`<datalist id="${esc(listId)}">${suggestions.map(([v,lbl])=>`<option value="${esc(v)}"${lbl&&lbl!==v?` label="${esc(lbl)}"`:''}>`).join('')}</datalist>`:''}`;
  if(voice){
    const mic=voiceMicButtonHTML({...voice,compact:true,voiceState:voiceController.getState()});
    return `<div class="field"><div class="field-title"><span>${esc(label)}${type==='range'?`<span class="range-value">${Number(value).toFixed(2)}</span>`:''}</span>${mic}</div>${input}${help?`<span class="help-text">${esc(help)}</span>`:''}</div>`;
  }
  return `<label class="field"><span class="field-title">${esc(label)}${type==='range'?`<span class="range-value">${Number(value).toFixed(2)}</span>`:''}</span>${input}${help?`<span class="help-text">${esc(help)}</span>`:''}</label>`;
}
function panelMemoSectionHTML(panel,{compact=false}={}){
  const vState=voiceController.getState();
  const reasonEntry=getPanelReasonEntry(panel.id);
  const noteVal=panel.direction_note??'';
  return `<section class="dialogue-card panel-voice-memo-card">
    <div class="section-label">演出意図と修正理由 <span class="eyebrow">PANEL MEMO</span></div>
    <div class="field">
      <div class="field-title">
        <span>演出意図（読者に何を感じさせたいか）</span>
        ${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'panel_direction_note',fieldLabel:'演出意図',compact:true,voiceState:vState})}
      </div>
      <textarea data-panel-direction-note="${esc(panel.id)}" rows="${compact?2:2}" placeholder="読者に何を感じさせたいか、視線や感情の狙い（画像再生成には影響しません）">${esc(noteVal)}</textarea>
    </div>
    <div class="field" style="margin-bottom:4px">
      <div class="field-title">
        <span>修正理由（以前の構図・配置の何が問題だったか）</span>
        <span style="display:inline-flex;align-items:center;gap:6px">
          <span class="voice-source-badge" data-reason-source-badge="${esc(panel.id)}" data-source="${esc(reasonEntry.source)}">${esc(reasonSourceLabel(reasonEntry.source))}</span>
          ${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'panel_reason',fieldLabel:'修正理由',compact:true,voiceState:vState})}
        </span>
      </div>
      <textarea data-panel-reason="${esc(panel.id)}" rows="${compact?2:2}" placeholder="例：エミの動作を先に認識させるため、凪を背面構図に変更">${esc(reasonEntry.text)}</textarea>
    </div>
    ${compact?'':`<details class="panel-history-details"><summary>保存済みの修正理由履歴 (${(panelEditsHistory.get(panel.id)??[]).length}件)</summary><div data-panel-history-host="${esc(panel.id)}">${panelHistoryItemsHTML(panel.id)}</div></details>`}
  </section>`;
}
function sidebar(){
  const nav=[['name','file','ネーム'],['editor','grid','素材配置'],['reader','book','漫画を読む'],['docs','help','使い方ガイド'],...(advanced()?[['source','code','作品データ'],['history','history','保存履歴']]:[])];
  return `<aside class="sidebar"><div class="workspace-label">${icon('layers')} ${advanced()?'WORKSPACE':'MY STUDIO'}</div><nav class="navigation" aria-label="作業表示">${nav.map(([id,i,label])=>`<button class="nav-item ${view===id?'active':''}" data-view="${id}">${icon(i)}${label}${id==='history'?`<span class="badge">${state.history.length}</span>`:''}</button>${id==='reader'?`<button class="nav-item" data-action="open-viewer-window" title="別窓のシングルページで開く（全体スクロールキャプチャ用）">${icon('book')}漫画を読む（別窓）<span class="badge">↗</span></button>`:''}`).join('')}</nav><div class="sidebar-heading"><span>PAGES · ${String(draft.pages.length).padStart(2,'0')}</span><button class="quiet small" data-action="add-page" title="ページを追加" aria-label="ページを追加">${icon('plus')}</button><button class="quiet small" data-action="delete-page" ${draft.pages.length<=1?'disabled':''} title="選択ページを削除" aria-label="選択ページを削除">${icon('trash')}</button></div><div class="page-list">${draft.pages.map((page,index)=>`<button class="page-item ${page.id===pageId?'active':''}" data-page="${page.id}"><div class="page-item-head"><span>Page ${String(index+1).padStart(2,'0')}</span><span class="muted">${page.panels.length}コマ</span></div><div class="page-layout-name">${esc(view==='name'?(draft.scenes.find(scene=>scene.id===page.scene_id)?.name??page.scene_id):pageLayoutLabel(page))}</div></button>`).join('')}</div><div class="sidebar-footer"><div class="project-card"><div class="mono">${icon('commit')} ${advanced()?`revision ${state.head.number} <span style="margin-left:auto">${state.head.id.slice(0,7)}</span>`:`保存ポイント ${state.head.number}`}</div><p>${advanced()?'作品データを編集して保存。<br>必要な工程だけ、もう一度。':'編集内容は保存履歴から<br>いつでも戻せます。'}</p></div><button class="quiet small" data-action="import-json" style="margin-top:10px">${icon('upload')} ${advanced()?'台本パック':'作品データ'}を読み込む</button><button class="quiet small" data-action="batch-import-assets" style="margin-top:6px">${icon('layers')} 画像を一括取り込み</button><button class="quiet small" data-action="sheets-sync-master" style="margin-top:6px" title="確定済みの正本 (master/script.json) を Sheets / AppSheet へ片方向同期します">${icon('phone')} Sheetsへ正本を同期</button><button class="quiet small" data-action="sheets-extract-skills" style="margin-top:6px" title="蓄積された承認済み修正理由・PC手動修正理由・公開前メモから Skill 候補を一括抽出します">${icon('spark')} 1話分のSkillを抽出</button></div></aside>`;
}
let showNameDirections=false,showNameComposite=true;
function isPageEditor(){return view==='name'||view==='editor';}
function toolbar(){
  const title={name:'ネーム',editor:'素材配置',reader:'漫画を読む',source:'作品データ',history:'保存履歴',docs:'使い方ガイド'}[view];
  const mobile=[['name','ネーム'],['editor','素材配置'],['reader','読む'],['docs','ガイド'],...(advanced()?[['source','データ'],['history','履歴']]:[])];
  return `<div class="workspace-toolbar"><div><h2>${title}</h2><div class="sub">${isPageEditor()?`Page ${String(draft.pages.indexOf(currentPage())+1).padStart(2,'0')} ／ 漫画の組版`:view==='docs'?'はじめての1ページから技術仕様まで':advanced()?'MASTER → BUILD → WEB MANGA':'作品を読者の目で確認'}</div></div><div class="toolbar-tools">${isPageEditor()?`<div class="layer-toolbar">${[['background','背景'],['character','人物'],['effects','効果'],['balloon','吹出'],['text','文字']].map(([id,label])=>`<button class="layer-toggle ${layers.has(id)?'active':''}" data-layer-toggle="${id}" title="${label}の表示を切り替え">${label}</button>`).join('')}</div><button class="quiet small" data-action="zoom-out" aria-label="縮小">−</button><span class="pill">${zoom}%</span><button class="quiet small" data-action="zoom-in" aria-label="拡大">＋</button>`:''}${view==='reader'?`<select id="reader-locale" class="pill" aria-label="言語">${options([['ja','日本語'],...Object.keys(draft.locales??{}).map(id=>[id,id==='en'?'English':id])],locale)}</select><button class="quiet small" data-action="reader-scroll" title="縦スクロール">${icon('phone')}</button><button class="quiet small" data-action="transcript" title="台詞を表示">${icon('file')}</button><button class="small" data-action="open-viewer-window" title="別窓のシングルページで開く（全体スクロールキャプチャ用）">別窓で開く ↗</button><button class="small primary" data-action="export-images" title="Web表示のまま縦長PNGやKindle用連番PNGとして保存">${icon('download')} 画像で保存</button>`:''}${view==='name'?`<button class="small ${showNameComposite?'primary':''}" data-action="name-composite" aria-pressed="${showNameComposite}" title="3Dプリビズ・手描きラフ・採用画像の重なりプレビュー表示">合成プレビュー</button><button class="small" data-action="name-directions" aria-pressed="${showNameDirections}">ト書き</button>`:''}${['editor','reader'].includes(view)?`<button class="small ${motionPreview?'primary':''}" data-action="motion-preview">${icon('play')} ${motionPreview?'動きを停止':'動きをプレビュー'}</button>`:''}<button class="quiet small mobile-inspector-toggle" data-action="toggle-inspector" title="コマの編集">${icon('layers')}</button><select class="pill mobile-inspector-toggle" id="mobile-view" aria-label="表示">${options(mobile,view)}</select></div></div>`;
}
function buildStrip(){
  if(!advanced())return `<section class="build-strip friendly-status" aria-label="反映状況"><div class="friendly-status-copy"><span class="eyebrow">反映状況</span><strong>${changed()?'確定していない変更があります':state.job.running?'変更を反映しています…':state.plan?.dirty_count?'反映待ちの変更があります':'作品は最新です'}</strong><small>${changed()?'変更を確定すると作品に反映できます。':state.job.running?'このまま画面を開いてお待ちください。':state.plan?.dirty_count?'「変更を反映」を押すと、必要な部分だけ更新します。':'台詞・画像・配置が読み画面に反映されています。'}</small></div><button class="primary small" data-action="build" ${state.job.running?'disabled':''}>${icon('play')} ${state.job.running?'反映中…':'変更を反映'}</button></section>`;
  const statusesNow=statuses(),job=state.job??{},events=job.events??[],last=events.at(-1),operation=job.operation??'rebuild',panelId=job.panel??'all',mode=job.mode??state.settings?.mode??'—',stage=job.running?job.stage??'starting':job.stage??'—',outcome=job.running?'running':job.outcome??(job.error?'failed':'—'),exitCode=job.exit_code===null||job.exit_code===undefined?'—':job.exit_code,output=job.output??'build',badge=changed()?'<span class="dirty-badge">未コミットの変更</span>':job.running?`<span class="dirty-badge">${esc(OPERATION_LABELS[operation]??operation)} 実行中</span>`:state.plan?.dirty_count?`<span class="dirty-badge">${state.plan.dirty_count}工程に変更</span>`:'<span class="clean-badge">すべて同期済み</span>';
  const buildLineText=job.error?`ERROR · ${job.error}`:`${OPERATION_LABELS[operation]??operation} · ${panelId} · ${mode} · ${stage} · ${outcome} · exit ${exitCode} · ${output}${last?` · last: ${last.action??''}`:''}`;
  return `<section class="build-strip" aria-label="ビルドパイプライン"><div class="build-strip-head"><span class="build-strip-title">${icon('layers')} BUILD PIPELINE <span class="mono">${esc(currentPanel().id)}</span></span><span class="build-line" title="${esc(buildLineText)}">${esc(buildLineText)}</span><span class="build-head-actions"><button class="small quiet" data-action="build-menu">${icon('layers')} ビルドメニュー</button>${badge}</span></div><div class="pipeline">${STAGES.map(stage=>`<button class="stage-node ${statusesNow[stage]} ${job.running&&job.stage===stage?'running':''}" data-rebuild="${stage}" ${job.running?'disabled':''} title="${LABELS[stage]}から再ビルド">${LABELS[stage]}<small>${statusesNow[stage]==='clean'?'✓ CACHED':statusesNow[stage]==='skipped'?'LOCKED':'● DIRTY'}</small></button>`).join('')}</div></section>`;
}
function panelCaption(id){
  if(!id)return '—';
  const found=(draft?.pages??[]).flatMap(page=>page.panels??[]).find(panel=>panel.id===id);
  if(!found)return id;
  const character=draft.characters?.find(item=>item.id===found.visual?.character)?.name;
  return character?`${id} · ${character}`:id;
}
function defaultLogTarget(job=state.job){
  if(job?.output==='build/qa-comfy')return 'comfy';
  if(job?.output==='build/qa-mock')return 'mock';
  return 'build';
}
function buildMenuButtonsHTML(){
  const running=state.job.running,unsaved=changed(),panel=currentPanel()?.id??'',disabled=running?'disabled':'';
  const lora=state.lora_readiness;
  const loraBadge=lora?`<div class="lora-readiness-banner ${lora.all_ready?'clean':'warning'}" style="margin-bottom:12px;padding:8px 12px;border-radius:6px;font-size:12px;background:${lora.all_ready?'#1a3a2a':'#3a2a1a'};border:1px solid ${lora.all_ready?'#2e7d32':'#e65100'};color:${lora.all_ready?'#a5d6a7':'#ffcc80'}">${lora.all_ready?'✨ '+esc(lora.summary)+'（ComfyUI生成が可能です）':'⚠️ '+esc(lora.summary)+'（LoRA学習を完了するとComfyUI生成が可能になります）'}</div>`:'';
  const comfyTitle=unsaved?'未保存の変更があります。先に保存してください':(lora&&!lora.all_ready?`LoRAが未完成です: ${lora.missing.join('・')}`:'選択中のコマをローカルComfyUIで生成');
  return `${loraBadge}<div class="build-menu-grid"><button data-build-op="validate" ${disabled}><strong>Validate</strong><small>--validate · 正本を検証</small></button><button data-build-op="plan" ${disabled}><strong>Plan</strong><small>--plan · 実行計画を取得</small></button><button data-build-op="mock" ${disabled||unsaved?'disabled':''} title="${unsaved?'未保存の変更があります。先に保存してください':''}"><strong>Mock</strong><small>--mock · build/qa-mock</small></button><button data-build-op="comfy" ${disabled||unsaved?'disabled':''} title="${esc(comfyTitle)}"><strong>Comfy</strong><small>--panel ${esc(panel||'未選択')} · build/qa-comfy</small></button></div><div class="build-log-controls"><label for="build-log-target">ログ</label><select id="build-log-target">${options([['build','Studio Build'],['mock','QA Mock'],['comfy','QA Comfy']],buildLogTarget)}</select><button class="small" data-build-logs="1">${icon('file')} 表示</button><span class="help-text">Validate / Plan は読み取り専用。Mock / Comfy は正本とrevisionを変更しません。</span></div>`;
}
function planSummaryHTML(plan,label){
  const panels=Object.entries(plan?.panels??{});
  const rows=panels.map(([id,stages])=>{
    const dirty=STAGES.filter(stage=>stages?.[stage]?.status==='dirty');
    const skipped=STAGES.filter(stage=>stages?.[stage]?.status==='skipped');
    return `<div class="plan-row"><span class="mono">${esc(id)}</span><span>${dirty.length?dirty.map(stage=>esc(LABELS[stage])).join(' / '):'<span class="clean-badge">変更なし</span>'}</span><span class="plan-skip">${skipped.length?`${skipped.length} locked`:''}</span></div>`;
  }).join('');
  return `<details class="plan-panel" ${plan?.dirty_count?'open':''}><summary><strong>PLAN</strong><span>${esc(label)}</span><span class="dirty-badge">${plan?.dirty_count??0} 工程</span></summary><div class="plan-rows">${rows||'<p class="help-text">計画結果がありません。</p>'}</div></details>`;
}
function buildMenuStatusHTML(){
  const job=state.job??{},operation=job.operation??'rebuild',outcome=job.running?'running':job.outcome??(job.error?'failed':'—'),exitCode=job.exit_code===null||job.exit_code===undefined?'—':job.exit_code,output=job.output??'build',stage=job.running?job.stage??'preflight':job.stage??'—',mode=job.mode??state.settings?.mode??'—',panel=job.panel??(operation==='comfy'?currentPanel()?.id:null)??null;
  const plan=job.plan??(job.operation==='plan'&&job.running?null:state.plan),planLabel=job.plan?`${OPERATION_LABELS[operation]??operation} · ${output}`:'現在の Studio Build 計画 · build/';
  return `<div class="build-menu-status"><div class="build-summary-grid"><div><span>OPERATION</span><strong>${esc(OPERATION_LABELS[operation]??operation)}</strong></div><div><span>PANEL</span><strong>${esc(panelCaption(panel))}</strong></div><div><span>MODE</span><strong>${esc(mode)}</strong></div><div><span>STAGE</span><strong>${esc(stage)}</strong></div><div><span>OUTCOME</span><strong class="outcome ${esc(outcome)}">${esc(outcome)}</strong></div><div><span>EXIT</span><strong>${esc(exitCode)}</strong></div><div><span>OUTPUT</span><strong class="mono">${esc(output)}</strong></div></div>${job.error?`<p class="inline-error">${esc(job.error)}</p>`:''}${job.result?`<p class="help-text">結果: ${esc(job.result)}</p>`:''}${job.plan_error?`<p class="help-text">計画更新: ${esc(job.plan_error)}</p>`:''}${plan?planSummaryHTML(plan,planLabel):'<p class="help-text">Planを実行すると実際のCLI計画を表示します。</p>'}</div>`;
}
function refreshBuildMenu(){
  const controls=$('#build-menu-controls');if(controls)controls.innerHTML=buildMenuButtonsHTML();
  const status=$('#build-menu-status');if(status)status.innerHTML=buildMenuStatusHTML();
}
function logStateLabel(state){
  return {current:'最新',stale:'古いログ',missing:'ログなし',live:'実行中'}[state]??state;
}
function buildLogsHTML(log){
  const badgeClass=log.state==='current'?'clean-badge':log.state==='live'?'dirty-badge':'dirty-badge';
  const events=(log.events??[]).slice(-25).reverse();
  const revision=log.source_revision?`${log.source_revision} / head ${log.head_revision??'—'}`:'出力revisionなし';
  return `<div class="build-log-head"><strong>${esc(log.label)}</strong><span class="${badgeClass}">${esc(logStateLabel(log.state))}</span><span class="mono">${esc(log.output)}</span></div><p class="help-text">${log.log_exists?`events.jsonl · ${log.event_count}件（${esc(log.events_source)}）`:'events.jsonl はまだありません。'} · ${esc(revision)}${log.age_seconds!==null&&log.age_seconds!==undefined?` · ${Math.round(log.age_seconds)}秒前`:''}${log.stale_reason?` · ${esc(log.stale_reason)}`:''}</p>${log.error?`<p class="inline-error">${esc(log.error)}</p>`:''}<div class="log-list">${events.length?events.map(event=>`<div class="log-event"><span class="mono">${event.time?new Date(event.time*1000).toLocaleTimeString('ja-JP'):'—'}</span><span>${esc(event.panel_id??'—')}</span><strong>${esc(event.stage??'—')}</strong><span>${esc(event.action??'—')}</span>${event.hash?`<span class="mono">${esc(event.hash)}</span>`:''}${event.error?`<span class="log-error">${esc(event.error)}</span>`:''}</div>`).join(''):'<p class="help-text">表示できるイベントがありません。ビルドを実行するか、ログ対象を確認してください。</p>'}</div>`;
}
async function loadBuildLogs(target=buildLogTarget){
  buildLogTarget=target;const panel=$('#build-log-panel');if(!panel)return;const request=++buildLogRequest;
  panel.innerHTML='<p class="help-text">ログを読み込んでいます…</p>';
  try{const log=await api('/api/logs?target='+encodeURIComponent(target));if(request===buildLogRequest)panel.innerHTML=buildLogsHTML(log);}
  catch(error){if(request===buildLogRequest)panel.innerHTML=`<p class="inline-error">${esc(error.message)}</p>`;}
}
async function runBuildMenuOperation(operation){
  if(state.job.running)return toast('ビルド中です。完了してから操作してください',true);
  if(['mock','comfy'].includes(operation)&&changed())return toast('未保存の変更があります。先に保存してください',true);
  const data={operation};
  if(operation==='comfy'){const panel=currentPanel();if(!panel)return toast('コマを選択してください',true);data.panel=panel.id;}
  try{
    const started=await api('/api/build',data);
    if(started.output==='build/qa-mock')buildLogTarget='mock';
    if(started.output==='build/qa-comfy')buildLogTarget='comfy';
    state.job={...state.job,running:true,operation:started.operation??operation,panel:started.panel??data.panel??null,mode:started.mode??operation,stage:'preflight',outcome:null,exit_code:null,error:null,output:started.output??null,events:[],plan:null,result:null};
    render();refreshBuildMenu();loadBuildLogs(buildLogTarget);startPolling();
    toast({validate:'正本を検証しています',plan:'実行計画を取得しています',mock:'QAモックビルドを開始しました',comfy:`${data.panel} のComfy QAビルドを開始しました`}[operation]??'ビルドを開始しました');
  }catch(error){toast(error.message,true);}
}
function openBuildMenu(){
  const dialog=modal(`${modalHeading('ビルドメニュー')}<div class="build-menu"><p class="help-text">正本 <span class="mono">master/script.json</span> を固定引数でCLIへ渡します。Validate / Plan は読み取り専用、Mock は <span class="mono">build/qa-mock</span>、Comfy は <span class="mono">build/qa-comfy</span> に隔離して出力します。正本とrevisionは変更しません。ComfyはローカルComfyUI設定と選択コマが揃う場合だけ実行し、自動起動・mockフォールバックはしません。</p><div id="build-menu-controls"></div><div id="build-menu-status"></div><div id="build-log-panel" class="build-log-panel"></div></div>`);
  buildLogTarget=defaultLogTarget(state.job);
  dialog.onclick=async event=>{const button=event.target.closest('button');if(!button||button.disabled)return;if(button.dataset.buildOp)return runBuildMenuOperation(button.dataset.buildOp);if(button.dataset.buildLogs!==undefined){buildLogTarget=$('#build-log-target')?.value??buildLogTarget;return loadBuildLogs(buildLogTarget);}};
  dialog.onchange=event=>{if(event.target.id==='build-log-target'){buildLogTarget=event.target.value;loadBuildLogs(buildLogTarget);}};
  refreshBuildMenu();loadBuildLogs(buildLogTarget);
}
const referenceTargets=[['background','背景'],['character','人物'],['prop','小物']];

const visualPlanUI=createVisualPlanController({
  currentPanel,
  currentPage,
  getDraft:()=>draft,
  api,
  toast,
  esc,
  icon
});

const refAssetsUI=createReferenceAssetsController({
  currentPanel,
  changed,
  api,
  toast,
  esc,
  options,
  icon,
  updateDraft,
  render,
  openCommitModal:after=>commitModal(after),
  refreshQuickInspector:()=>{if(quickInspectorVisible)renderQuickInspector(true);},
  getFileInput:()=>$('#import-reference-asset'),
  applyUploadedAssetFile:(file,role,target)=>applyUploadedAssetFile(file,role,target),
  openSketchEditor:opts=>openSketchLayerEditor({
    modal,
    heading:modalHeading,
    esc,
    options,
    notify:toast,
    getPanel:currentPanel,
    getCharacters:()=>draft.characters,
    uploadSketchPng:async(panelId,blob,{refId}={})=>{
      const qs=new URLSearchParams({panel:panelId});
      if(refId)qs.set('ref_id',refId);
      const res=await fetch(`/api/reference-asset?${qs.toString()}`,{method:'POST',headers:{'Content-Type':'image/png'},body:blob});
      const json=await res.json();
      if(!res.ok)throw new Error(json.error||'ラフ画像の保存に失敗しました');
      return json;
    },
    onSaved:(panelId,record,{replaceRefId}={})=>{
      const panel=allPanels(draft).find(item=>item.panel.id===panelId)?.panel??currentPanel();
      if(!panel)return;
      panel.reference_assets??=[];
      const idx=replaceRefId?panel.reference_assets.findIndex(r=>r.id===replaceRefId):-1;
      if(idx>=0)panel.reference_assets[idx]=record;
      else{
        const dupIdx=panel.reference_assets.findIndex(r=>r.id===record.id);
        if(dupIdx>=0)panel.reference_assets[dupIdx]=record;
        else panel.reference_assets.push(record);
      }
      updateDraft();
      render();
    },
    title:view==='name'?'下書きラフエディタ':undefined,
    ...opts
  })
});

function referenceSection(panel){
  const candidates=[panel.background.prompt,panel.direction].filter(Boolean)
    .flatMap(text=>text.split(/[。！？、,\n]/)).map(text=>text.trim().slice(0,80)).filter(Boolean);
  return `<section class="dialogue-card">
    <div class="section-label">リファレンス</div>
    <form action="https://www.pinterest.com/search/pins/" target="_blank" rel="noopener noreferrer">
      <label class="field"><span class="field-title">検索キーワード</span>
        <input name="q" list="reference-keywords" required maxlength="120" value="${esc(candidates[0]??'')}">
        <datalist id="reference-keywords">${[...new Set(candidates)].slice(0,8).map(text=>`<option value="${esc(text)}">`).join('')}</datalist>
      </label>
      <button class="small" type="submit">Pinterestで検索 ↗</button>
    </form>
    <p class="help-text">候補から選ぶか、検索語を入力してください。</p>
    <button class="small" data-action="add-reference" ${(panel.references?.length??0)>=50?'disabled':''}>参照画像のURLを登録</button>
    ${(panel.references??[]).map((ref,index)=>`<div class="dialogue-card">
      <strong>${esc(referenceTargets.find(([id])=>id===ref.target)?.[1])} · ${esc(ref.purpose)}</strong>
      <p class="help-text">${esc(ref.note)}</p>
      <a href="${esc(ref.url)}" target="_blank" rel="noopener noreferrer">参照元を開く ↗</a>
      <button class="small" data-action="preview-reference" data-reference-index="${index}">画像をプレビュー</button>
      <div data-reference-preview aria-live="polite"></div>
      <div class="field-row"><button class="small" data-action="edit-reference" data-reference-index="${index}">編集</button>
      <button class="small" data-action="delete-reference" data-reference-index="${index}">削除</button></div>
    </div>`).join('')}
  </section>`;
}

function referenceModal(index){
  const panel=currentPanel();
  const ref=panel.references?.[index]??{target:'background',url:'',purpose:'',note:''};
  const dialog=modal(`${modalHeading('参照画像の登録')}<form id="reference-form">
    <label class="field">対象<select name="target">${options(referenceTargets,ref.target)}</select></label>
    <label class="field">参照元URL<input name="url" type="url" required maxlength="2048" value="${esc(ref.url)}"></label>
    <label class="field">用途<input name="purpose" required maxlength="120" placeholder="構図、照明など" value="${esc(ref.purpose)}"></label>
    <label class="field">メモ<textarea name="note" maxlength="1000">${esc(ref.note)}</textarea></label>
    <p class="inline-error" id="reference-error" role="alert"></p>
    <div class="modal-actions"><button type="button" data-close>キャンセル</button><button class="primary" type="submit">反映</button></div>
  </form>`);
  dialog.querySelector('form').onsubmit=event=>{
    event.preventDefault();
    const next=Object.fromEntries(new FormData(event.currentTarget));
    next.url=next.url.trim();
    next.purpose=next.purpose.trim();
    if(!isReferenceURL(next.url)||!next.purpose){
      dialog.querySelector('#reference-error').textContent='HTTPまたはHTTPSのURLと用途を入力してください。';
      return;
    }
    panel.references??=[];
    if(index===undefined)panel.references.push(next);
    else panel.references[index]=next;
    dialog.close();
    render();
  };
}

function isCardSelected(type,id,panelId=currentPanel()?.id){
  return activeItem?.type===type&&activeItem?.id===id&&activeItem?.panelId===panelId;
}
function scopeBannerHTML(panel){
  if(!activeItem||activeItem.panelId!==panel.id)return '';
  let scopeLabel='';
  if(activeItem.type==='dialogue'){
    const d=panel.dialogue.find(item=>item.id===activeItem.id);
    if(d){
      const speaker=draft.characters.find(c=>c.id===d.speaker)?.name??d.speaker;
      scopeLabel=`💬 セリフ選択中: ${speaker}「${d.text.slice(0,14)}${d.text.length>14?'…':''}」`;
    }
  }else if(activeItem.type==='character'){
    const layer=panelLayers(panel).find(item=>item.id===activeItem.id);
    if(layer){
      const charName=draft.characters.find(c=>c.id===(layer.character_id??panel.visual.character))?.name??'人物';
      const occluded=Boolean(layer.has_occlusion||layer.group_id);
      scopeLabel=`👤 人物選択中: ${charName}${occluded?' ⚠️[オクルージョン未補完: 連動中]':''}`;
    }
  }else if(activeItem.type==='sfx'){
    const s=(panel.sfx??[]).find(item=>item.id===activeItem.id);
    if(s)scopeLabel=`⚡ 効果音選択中:「${s.text}」`;
  }else if(activeItem.type==='background'){
    const bgMeta=getBackgroundPresetMeta(panel.background.type);
    scopeLabel=`🖼 背景・画像選択中 (${bgMeta?bgMeta.label:panel.background.type})`;
  }else if(activeItem.type==='effect'){
    scopeLabel=`✨ エフェクト選択中`;
  }else if(activeItem.type==='panel'){
    scopeLabel=`⬜ コマ ${panel.layout.slot} 選択中`;
  }
  if(!scopeLabel)return '';
  return `<div class="inspector-scope-banner"><span class="inspector-scope-dot"></span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(scopeLabel)}</span>${activeItem.type!=='panel'?`<button type="button" class="quiet small" data-action="open-quick-inspector" title="画面上に編集モーダルを開く">画面編集</button>`:''}<button type="button" class="quiet small" data-action="clear-scope" title="選択を解除">解除</button></div>`;
}
function balloonShapePickerHTML(dialogue,attrName,attrVal){
  const current=normalizeBalloonShape(dialogue.balloon.shape);
  return `<div class="balloon-shape-grid">${BALLOON_SHAPE_META.map(meta=>`<button type="button" class="balloon-shape-btn${current===meta.id?' active':''}" ${attrName}="${esc(attrVal)}" data-shape="${esc(meta.id)}" title="${esc(meta.title)}">${balloonIconHTML(meta.id,{width:20,height:13,strokeWidth:2.8})}<span>${esc(meta.label)}</span></button>`).join('')}</div>`;
}
function balloonTailControlsHTML(dialogue,styleAttrName,styleAttrVal,aimAttrName,aimAttrVal){
  const curStyle=resolveTailStyle(dialogue.balloon);
  return `<div class="balloon-tail-box"><div class="balloon-tail-head"><span>話者を指す尻尾</span><button type="button" class="quiet small balloon-aim-btn" ${aimAttrName}="${esc(aimAttrVal)}" title="選択中の話者へ尻尾を向ける">話者の方向へ向ける</button></div><div class="quick-btn-group balloon-tail-group">${TAIL_STYLE_META.map(ts=>`<button type="button" class="quick-btn${curStyle===ts.id?' active':''}" ${styleAttrName}="${esc(styleAttrVal)}" data-tail-style="${esc(ts.id)}">${esc(ts.label)}</button>`).join('')}</div>${curStyle!=='none'?`<p class="help-text" style="margin:6px 0 0">プレビュー上の赤い先端をドラッグして微調整できます。</p>`:''}</div>`;
}
function applyBalloonShape(dialogue,nextShape){
  const prevCanonical=normalizeBalloonShape(dialogue.balloon.shape);
  const nextCanonical=normalizeBalloonShape(nextShape);
  dialogue.balloon.shape=nextCanonical;
  if(dialogue.balloon.tail){
    if(nextCanonical==='thought'&&(!dialogue.balloon.tail.style||dialogue.balloon.tail.style==='triangle'))dialogue.balloon.tail.style='dots';
    else if(prevCanonical==='thought'&&nextCanonical!=='thought'&&dialogue.balloon.tail.style==='dots')dialogue.balloon.tail.style='triangle';
  }
}
function applyBalloonTailStyle(panel,dialogue,nextStyle){
  if(nextStyle==='none'){delete dialogue.balloon.tail;return;}
  if(!dialogue.balloon.tail)dialogue.balloon.tail=suggestSpeakerTail(panel,dialogue,characterLayers(panel));
  dialogue.balloon.tail.style=nextStyle;
}
function aimBalloonTailToSpeaker(panel,dialogue){
  const target=suggestSpeakerTail(panel,dialogue,characterLayers(panel));
  const curStyle=resolveTailStyle(dialogue.balloon);
  dialogue.balloon.tail={x:target.x,y:target.y,style:curStyle!=='none'?curStyle:(normalizeBalloonShape(dialogue.balloon.shape)==='thought'?'dots':'triangle')};
}
function backgroundSelectOptions(currentType){
  const list=BACKGROUND_PRESET_META.map(m=>[m.id,m.label]);
  list.push(['image','背景PNG']);
  if(currentType&&!list.some(([v])=>v===currentType))list.unshift([currentType,currentType]);
  return list;
}
function backgroundPresetPickerHTML(panel,scope='right'){
  const curType=panel.background?.type??'white';
  const curOpts=panel.background?.options??{};
  const previewTone=(curOpts.palette||curOpts.invert)?{...(curOpts.palette?{palette:curOpts.palette}:{}),...(curOpts.invert?{invert:true}:{})}:null;
  const items=bgPickerCategory==='all'?BACKGROUND_PRESET_META:BACKGROUND_PRESET_META.filter(m=>m.category===bgPickerCategory);
  return `<div class="bg-picker-wrap${scope==='quick'?' is-quick':''}">
    <div class="bg-picker-cats" role="tablist" aria-label="背景カテゴリ">${BACKGROUND_CATEGORIES.map(c=>`<button type="button" class="bg-picker-cat${bgPickerCategory===c.id?' active':''}" data-bg-category="${esc(c.id)}" role="tab" aria-selected="${bgPickerCategory===c.id}">${esc(c.label)}</button>`).join('')}</div>
    <div class="bg-preset-grid${scope==='quick'?' is-quick':''}">${items.map(meta=>{
      const thumb=getPresetThumbnailDataURL(meta.id,previewTone,88,60);
      return `<button type="button" class="bg-preset-card${curType===meta.id?' active':''}" data-bg-preset-pick="${esc(meta.id)}" title="${esc(meta.label)} — ${esc(meta.description)}">${thumb?`<img class="bg-preset-thumb" src="${thumb}" alt="">`:`<span class="bg-preset-thumb bg-preset-thumb-empty"></span>`}<span class="bg-preset-name">${esc(meta.label)}</span></button>`;
    }).join('')}</div>
  </div>`;
}
function backgroundOptionsHTML(panel,scope='right'){
  const type=panel.background?.type;
  if(!type||type==='scene3d'||panel.background?.composite===true)return '';
  const isPreset=isPresetBackgroundType(type);
  const meta=isPreset?getBackgroundPresetMeta(type):null;
  const rawOpts=panel.background?.options;
  const opts=resolveBackgroundOptions(isPreset?type:'white',rawOpts);
  const hasCenter=presetUsesCenterHandle(isPreset?type:'image',rawOpts);
  const showAngle=Boolean(meta?.supportsAngle)||opts.cutout==='slash';
  const isFlashPreset=type==='halftone_flash'||type==='flash_only';
  const showBgPatternSliders=isPreset&&type!=='flash_only';
  const showCutoutSelect=type!=='flash_only';
  const showCutoutRadius=opts.cutout!=='none'||isFlashPreset;
  const showCutoutScale=opts.cutout==='flash'||opts.cutout==='radial_flash'||isFlashPreset;
  const showSeed=Boolean(meta?.supportsSeed)||opts.cutout!=='none';
  const inner=`
    <div class="bg-opt-row">
      <span class="bg-opt-label">色調</span>
      <div class="quick-btn-group bg-palette-group">${Object.entries(BACKGROUND_PALETTES).map(([k,v])=>`<button type="button" class="quick-btn${opts.palette===k?' active':''}" data-bg-opt-palette="${esc(k)}">${esc(v.label)}</button>`).join('')}</div>
    </div>
    ${showBgPatternSliders?`<div class="bg-opt-sliders">
      <label class="bg-opt-field"><span class="bg-opt-label">濃さ <span class="range-value mono">${opts.density.toFixed(2)}</span></span><input type="range" min="0" max="1" step="0.05" data-bg-opt="density" value="${opts.density}"></label>
      <label class="bg-opt-field"><span class="bg-opt-label">細かさ <span class="range-value mono">${opts.scale.toFixed(2)}</span></span><input type="range" min="0.25" max="3" step="0.05" data-bg-opt="scale" value="${opts.scale}"></label>
    </div>`:''}
    ${showAngle?`<label class="bg-opt-field"><span class="bg-opt-label">角度 <span class="range-value mono">${Math.round(opts.angle)}°</span></span><input type="range" min="-180" max="180" step="1" data-bg-opt="angle" value="${Math.round(opts.angle)}"></label>`:''}
    <div class="bg-opt-sliders">
      ${showCutoutSelect?`<label class="bg-opt-field"><span class="bg-opt-label">白抜き・フラッシュ</span><select data-bg-opt="cutout">${options(CUTOUT_MODES,opts.cutout)}</select></label>`:'<div></div>'}
      ${showCutoutRadius?`<label class="bg-opt-field"><span class="bg-opt-label">白抜き広さ <span class="range-value mono">${opts.cutout_radius.toFixed(2)}</span></span><input type="range" min="0.05" max="1" step="0.02" data-bg-opt="cutout_radius" value="${opts.cutout_radius}"></label>`:'<div></div>'}
    </div>
    ${showCutoutScale?`<label class="bg-opt-field"><span class="bg-opt-label">線の細かさ <span class="range-value mono">${opts.cutout_scale.toFixed(2)}</span></span><input type="range" min="0.25" max="3" step="0.05" data-bg-opt="cutout_scale" value="${opts.cutout_scale}"></label>`:''}
    ${hasCenter?`<div class="bg-opt-center-box">
      <div class="bg-opt-center-head"><span>中心位置</span><div class="bg-center-quick-btns"><button type="button" class="quiet small" data-bg-center-preset="left">左</button><button type="button" class="quiet small" data-bg-center-preset="center">中央</button><button type="button" class="quiet small" data-bg-center-preset="right">右</button></div></div>
      <div class="bg-opt-sliders"><label class="bg-opt-field"><span class="bg-opt-label">X</span><input type="number" min="-0.5" max="1.5" step="0.02" data-bg-opt="center.x" value="${Number(opts.center.x.toFixed(2))}"></label><label class="bg-opt-field"><span class="bg-opt-label">Y</span><input type="number" min="-0.5" max="1.5" step="0.02" data-bg-opt="center.y" value="${Number(opts.center.y.toFixed(2))}"></label></div>
    </div>`:''}
    <div class="bg-opt-actions">
      <label class="inline-check bg-invert-check"><input type="checkbox" data-bg-opt="invert" ${opts.invert?'checked':''}> 白黒反転</label>
      <div class="bg-opt-action-btns">
        ${showSeed?`<button type="button" class="small quiet" data-action="randomize-bg-seed" title="別のランダム模様を生成">🎲 模様</button>`:''}
        <button type="button" class="small quiet" data-action="reset-background-options" title="この背景の調整を初期値に戻す">↺ 初期値</button>
      </div>
    </div>`;
  if((type==='white'||type==='image')&&(!rawOpts||!Object.keys(rawOpts).length)){
    return `<details class="bg-options-details"><summary>色調・白抜きフラッシュ等を調整</summary><div class="bg-options-box is-${scope}">${inner}</div></details>`;
  }
  return `<div class="bg-options-box is-${scope}"><div class="bg-options-head"><span>${isPreset?'背景スタイル調整':'白抜き・フラッシュ調整'}</span><small>${esc(meta?.label??(type==='image'?'背景PNG':type))}</small></div>${inner}</div>`;
}
function setPanelBackgroundType(panel,nextType){
  const prevType=panel.background?.type;
  const prevOpts=panel.background?.options;
  panel.background??={type:'white'};
  panel.background.type=nextType;
  if(nextType!=='image'){delete panel.background.composite;delete panel.background.file;}
  if(nextType==='scene3d'){delete panel.background.prompt;delete panel.background.options;}
  else{
    const kept={};
    if(prevOpts?.palette&&prevOpts.palette!=='mono')kept.palette=prevOpts.palette;
    if(prevOpts?.invert)kept.invert=true;
    const wasFlashPreset=prevType==='halftone_flash'||prevType==='flash_only';
    const isFlashPreset=nextType==='halftone_flash'||nextType==='flash_only';
    if(prevOpts?.cutout&&prevOpts.cutout!=='none'&&!isFlashPreset){
      kept.cutout=prevOpts.cutout;
    }else if(wasFlashPreset&&!isFlashPreset){
      kept.cutout='flash';
    }
    if(kept.cutout||(wasFlashPreset&&isFlashPreset)){
      if(prevOpts?.cutout_radius!==undefined)kept.cutout_radius=prevOpts.cutout_radius;
      else if(wasFlashPreset)kept.cutout_radius=0.38;
      if(prevOpts?.cutout_scale!==undefined)kept.cutout_scale=prevOpts.cutout_scale;
      if(prevOpts?.center)kept.center={...prevOpts.center};
      else if(wasFlashPreset)kept.center={x:0.28,y:0.5};
      if(prevOpts?.seed!==undefined)kept.seed=prevOpts.seed;
    }
    if(Object.keys(kept).length)panel.background.options=kept;
    else delete panel.background.options;
  }
}
function syncBackgroundOptionDOM(panel){
  const opts=resolveBackgroundOptions(panel.background?.type,panel.background?.options);
  document.querySelectorAll('[data-bg-opt]').forEach(el=>{
    const key=el.dataset.bgOpt;
    if(key==='invert'){el.checked=opts.invert;return;}
    const val=key==='center.x'?Number(opts.center.x.toFixed(2)):key==='center.y'?Number(opts.center.y.toFixed(2)):opts[key];
    if(val===undefined)return;
    if(document.activeElement!==el)el.value=String(val);
    const rv=el.closest('.bg-opt-field')?.querySelector('.range-value');
    if(rv)rv.textContent=key==='angle'?`${Math.round(Number(val))}°`:Number(val).toFixed(2);
  });
}
function handleBackgroundInspectorClick(button){
  const p=currentPanel();if(!p)return false;
  if(button.dataset.bgCategory){
    bgPickerCategory=button.dataset.bgCategory;
    render();
    if(quickInspectorVisible)renderQuickInspector(true);
    return true;
  }
  if(button.dataset.bgPresetPick){
    setPanelBackgroundType(p,button.dataset.bgPresetPick);
    updateDraft();render();
    if(quickInspectorVisible)renderQuickInspector(true);
    return true;
  }
  if(button.dataset.bgOptPalette){
    p.background??={type:'white'};
    p.background.options??={};
    p.background.options.palette=button.dataset.bgOptPalette;
    updateDraft();render();
    if(quickInspectorVisible)renderQuickInspector(true);
    return true;
  }
  if(button.dataset.bgCenterPreset){
    p.background??={type:'white'};
    p.background.options??={};
    const preset=button.dataset.bgCenterPreset;
    const x=preset==='left'?0.26:preset==='right'?0.74:0.5;
    p.background.options.center={x,y:0.5};
    updateDraft();render();
    if(quickInspectorVisible)renderQuickInspector(true);
    return true;
  }
  if(button.dataset.action==='randomize-bg-seed'){
    p.background??={type:'white'};
    p.background.options??={};
    p.background.options.seed=Math.floor(Math.random()*900000)+100;
    updateDraft();render();
    if(quickInspectorVisible)renderQuickInspector(true);
    return true;
  }
  if(button.dataset.action==='reset-background-options'){
    if(p.background)delete p.background.options;
    updateDraft();render();
    if(quickInspectorVisible)renderQuickInspector(true);
    toast('背景スタイル設定を初期値に戻しました');
    return true;
  }
  return false;
}
function handleBackgroundInspectorInput(input,isRangeOrNumOnly=true){
  const key=input.dataset?.bgOpt;
  if(!key)return false;
  if(key==='invert'||key==='cutout')return false;
  if(isRangeOrNumOnly&&input.type!=='range'&&input.type!=='number')return false;
  const raw=input.value;
  if(raw.trim()===''||!Number.isFinite(Number(raw)))return true;
  const num=Number(raw);
  const p=currentPanel();if(!p)return true;
  p.background??={type:'white'};
  p.background.options??={};
  if(key==='center.x'||key==='center.y'){
    const def=resolveBackgroundOptions(p.background.type,p.background.options).center;
    p.background.options.center={...def,[key.split('.')[1]]:Math.max(-0.5,Math.min(1.5,num))};
  }else if(key==='density'){
    p.background.options.density=Math.max(0,Math.min(1,num));
  }else if(key==='scale'){
    p.background.options.scale=Math.max(0.25,Math.min(4,num));
  }else if(key==='angle'){
    p.background.options.angle=Math.max(-180,Math.min(180,num));
  }else if(key==='cutout_radius'){
    p.background.options.cutout_radius=Math.max(0.05,Math.min(1,num));
  }else if(key==='cutout_scale'){
    p.background.options.cutout_scale=Math.max(0.25,Math.min(4,num));
  }
  syncBackgroundOptionDOM(p);
  updateDraft({coalesceKey:`bg-opt:${p.id}:${key}`});
  return true;
}
function handleBackgroundInspectorChange(input){
  const key=input.dataset?.bgOpt;
  if(!key)return false;
  const p=currentPanel();if(!p)return true;
  p.background??={type:'white'};
  p.background.options??={};
  if(key==='invert'){
    p.background.options.invert=Boolean(input.checked);
    updateDraft();render();
    if(quickInspectorVisible)renderQuickInspector(true);
    return true;
  }
  if(key==='cutout'){
    p.background.options.cutout=input.value;
    updateDraft();render();
    if(quickInspectorVisible)renderQuickInspector(true);
    return true;
  }
  if(key==='center.x'||key==='center.y'||input.type==='range'){
    updateDraft();
    return true;
  }
  return false;
}
function moveDialogueToPanel(dialogueId,fromPanelId,targetPanelId){
  if(fromPanelId===targetPanelId)return;
  const page=currentPage();
  const fromPanel=page.panels.find(p=>p.id===fromPanelId);
  const targetPanel=page.panels.find(p=>p.id===targetPanelId);
  if(!fromPanel||!targetPanel)return;
  if(targetPanel.dialogue.length>=10){
    toast('移動先のコマの台詞が上限（10件）に達しています',true);
    return;
  }
  const index=fromPanel.dialogue.findIndex(d=>d.id===dialogueId);
  if(index===-1)return;
  const [dialogue]=fromPanel.dialogue.splice(index,1);
  if(dialogue.balloon){
    dialogue.balloon.x=Math.max(0.05,Math.min(0.7,Number(dialogue.balloon.x)||0.1));
    dialogue.balloon.y=Math.max(0.05,Math.min(0.7,Number(dialogue.balloon.y)||0.1));
  }
  targetPanel.dialogue.push(dialogue);
  selected=targetPanel.id;
  activeItem={type:'dialogue',id:dialogue.id,panelId:targetPanel.id};
  quickInspectorVisible=true;
  updateDraft();
  render();
  toast(`セリフをコマ ${targetPanel.layout.slot} へ移動しました`);
}
function cutDialogue(dialogueId,panelId){
  const panel=currentPage().panels.find(p=>p.id===panelId)??currentPanel();
  const index=panel.dialogue.findIndex(d=>d.id===dialogueId);
  if(index===-1)return;
  const [removed]=panel.dialogue.splice(index,1);
  clipboardDialogue=structuredClone(removed);
  const translations={};
  for(const [lang,map] of Object.entries(draft.locales??{})){
    if(map[removed.id]!==undefined)translations[lang]=map[removed.id];
  }
  clipboardDialogue._translations=translations;
  activeItem=null;
  quickInspectorVisible=false;
  updateDraft();
  render();
  toast('セリフを切り取りました（コマを選んで Ctrl+V で貼り付け）');
}
function copyDialogue(dialogueId,panelId){
  const panel=currentPage().panels.find(p=>p.id===panelId)??currentPanel();
  const d=panel.dialogue.find(item=>item.id===dialogueId);
  if(!d)return;
  clipboardDialogue=structuredClone(d);
  const translations={};
  for(const [lang,map] of Object.entries(draft.locales??{})){
    if(map[d.id]!==undefined)translations[lang]=map[d.id];
  }
  clipboardDialogue._translations=translations;
  toast('セリフをコピーしました（コマを選んで Ctrl+V で貼り付け）');
}
function pasteDialogue(targetPanelId){
  if(!clipboardDialogue){
    toast('貼り付けるセリフがクリップボードにありません',true);
    return;
  }
  const page=currentPage();
  const targetPanel=page.panels.find(p=>p.id===targetPanelId)??currentPanel();
  if(!targetPanel)return;
  if(targetPanel.dialogue.length>=10){
    toast('コマの台詞が上限（10件）に達しています',true);
    return;
  }
  const suffix=crypto.randomUUID().slice(0,8);
  const pasted=structuredClone(clipboardDialogue);
  pasted.id='d_'+suffix;
  if(pasted.balloon){
    pasted.balloon.x=Math.max(0.05,Math.min(0.7,Number(pasted.balloon.x)||0.1));
    pasted.balloon.y=Math.max(0.05,Math.min(0.7,Number(pasted.balloon.y)||0.1));
  }
  if(pasted._translations){
    draft.locales??={};
    for(const [lang,text] of Object.entries(pasted._translations)){
      draft.locales[lang]??={};
      draft.locales[lang][pasted.id]=text;
    }
    delete pasted._translations;
  }
  targetPanel.dialogue.push(pasted);
  selected=targetPanel.id;
  activeItem={type:'dialogue',id:pasted.id,panelId:targetPanel.id};
  quickInspectorVisible=true;
  updateDraft();
  render();
  toast(`コマ ${targetPanel.layout.slot} にセリフを貼り付けました`);
}
const FONT_WEIGHT_OPTIONS=[[300,'細'],[400,'標準'],[500,'中太'],[700,'太'],[900,'極太']];
const DEFAULT_SFX_FONT_SIZE=56;
const DEFAULT_SFX_FONT_WEIGHT=900;
function weightLabel(weight){
  const found=FONT_WEIGHT_OPTIONS.find(([value])=>value===Number(weight));
  return found?found[1]:String(weight);
}
function typographyConfig(kind,item){
  if(kind==='dialogue'){
    const baseSize=Number(draft.style?.text?.font_size??16);
    const baseWeight=Number(draft.style?.text?.font_weight??400);
    return {
      min:8,max:120,sliderMin:8,sliderMax:80,
      isCustomSize:item.font_size!==undefined,
      size:item.font_size??baseSize,
      sizeBadge:item.font_size!==undefined?`${item.font_size}px`:`全体標準 (${baseSize}px)`,
      resetSizeLabel:'標準に戻す',
      isCustomWeight:item.font_weight!==undefined,
      weight:item.font_weight??baseWeight,
      weightBadge:item.font_weight!==undefined?`${weightLabel(item.font_weight)} (${item.font_weight})`:`全体標準 (${weightLabel(baseWeight)})`,
      resetWeightLabel:'標準に戻す'
    };
  }
  return {
    min:8,max:240,sliderMin:12,sliderMax:200,
    isCustomSize:item.font_size!==undefined,
    size:item.font_size??DEFAULT_SFX_FONT_SIZE,
    sizeBadge:item.font_size!==undefined?`${item.font_size}px`:`自動 (${DEFAULT_SFX_FONT_SIZE}px)`,
    resetSizeLabel:'自動に戻す',
    isCustomWeight:item.font_weight!==undefined,
    weight:item.font_weight??DEFAULT_SFX_FONT_WEIGHT,
    weightBadge:item.font_weight!==undefined?`${weightLabel(item.font_weight)} (${item.font_weight})`:`既定 (${weightLabel(DEFAULT_SFX_FONT_WEIGHT)})`,
    resetWeightLabel:'既定に戻す'
  };
}
function typographyControlsHTML(kind,item,surface='quick'){
  const cfg=typographyConfig(kind,item);
  const idAttr=esc(item.id),kindAttr=esc(kind);
  const wrapClass=surface==='quick'?'quick-field typo-controls':'field typo-controls';
  const labelClass=surface==='quick'?'quick-field-label':'field-title';
  const targetName=kind==='dialogue'?'セリフ':'オノマトペ';
  return `
    <div class="${wrapClass}">
      <div class="${labelClass} typo-head">
        <span>文字の大きさ</span>
        <span class="typo-head-meta">
          <span class="typo-badge mono" data-typo-size-badge="1" data-typo-kind="${kindAttr}" data-typo-id="${idAttr}">${esc(cfg.sizeBadge)}</span>
          <button type="button" class="quiet small typo-reset-btn" data-typo-reset="size" data-typo-kind="${kindAttr}" data-typo-id="${idAttr}" ${cfg.isCustomSize?'':'hidden'}>${cfg.resetSizeLabel}</button>
        </span>
      </div>
      <div class="size-control-row">
        <input type="range" min="${cfg.sliderMin}" max="${cfg.sliderMax}" step="1" value="${Math.max(cfg.sliderMin,Math.min(cfg.sliderMax,Number(cfg.size)))}" data-typo-size-input="range" data-typo-kind="${kindAttr}" data-typo-id="${idAttr}" aria-label="${targetName}の文字の大きさ（スライダー）">
        <input type="number" class="size-number-input" min="${cfg.min}" max="${cfg.max}" step="1" value="${cfg.size}" data-typo-size-input="number" data-typo-kind="${kindAttr}" data-typo-id="${idAttr}" aria-label="${targetName}の文字の大きさ（数値）">
      </div>
    </div>
    <div class="${wrapClass}">
      <div class="${labelClass} typo-head">
        <span>文字の太さ</span>
        <span class="typo-head-meta">
          <span class="typo-badge" data-typo-weight-badge="1" data-typo-kind="${kindAttr}" data-typo-id="${idAttr}">${esc(cfg.weightBadge)}</span>
          <button type="button" class="quiet small typo-reset-btn" data-typo-reset="weight" data-typo-kind="${kindAttr}" data-typo-id="${idAttr}" ${cfg.isCustomWeight?'':'hidden'}>${cfg.resetWeightLabel}</button>
        </span>
      </div>
      <div class="quick-btn-group typo-weight-group" role="group" aria-label="${targetName}の文字の太さ">
        ${FONT_WEIGHT_OPTIONS.map(([w,label])=>`<button type="button" class="quick-btn${Number(cfg.weight)===w?' active':''}" data-typo-weight="${w}" data-typo-kind="${kindAttr}" data-typo-id="${idAttr}" title="${label} (${w})">${label}</button>`).join('')}
      </div>
    </div>`;
}
function findTypographyItem(kind,id,panel=currentPanel()){
  return kind==='dialogue'?(panel.dialogue??[]).find(item=>item.id===id):(panel.sfx??[]).find(item=>item.id===id);
}
function syncTypographySizeDOM(kind,id,item){
  const cfg=typographyConfig(kind,item);
  const sel=`[data-typo-kind="${CSS.escape(kind)}"][data-typo-id="${CSS.escape(id)}"]`;
  document.querySelectorAll(`[data-typo-size-input="range"]${sel}`).forEach(el=>{
    if(document.activeElement!==el)el.value=Math.max(cfg.sliderMin,Math.min(cfg.sliderMax,Number(cfg.size)));
  });
  document.querySelectorAll(`[data-typo-size-input="number"]${sel}`).forEach(el=>{
    if(document.activeElement!==el)el.value=cfg.size;
  });
  document.querySelectorAll(`[data-typo-size-badge]${sel}`).forEach(el=>{el.textContent=cfg.sizeBadge;});
  document.querySelectorAll(`[data-typo-reset="size"]${sel}`).forEach(el=>{el.hidden=!cfg.isCustomSize;});
}
function handleTypographyClick(button){
  const kind=button.dataset.typoKind,id=button.dataset.typoId;
  if(!kind||!id)return false;
  const panel=currentPanel(),item=findTypographyItem(kind,id,panel);
  if(!item)return false;
  if(button.dataset.typoWeight!==undefined){
    item.font_weight=Number(button.dataset.typoWeight);
    activeItem={type:kind,id,panelId:panel.id};
    render();return true;
  }
  if(button.dataset.typoReset==='size'){
    delete item.font_size;
    activeItem={type:kind,id,panelId:panel.id};
    render();return true;
  }
  if(button.dataset.typoReset==='weight'){
    delete item.font_weight;
    activeItem={type:kind,id,panelId:panel.id};
    render();return true;
  }
  return false;
}
function handleTypographyInput(input,fromQuick=false){
  const role=input.dataset.typoSizeInput;
  if(!role)return false;
  const kind=input.dataset.typoKind,id=input.dataset.typoId;
  const panel=currentPanel(),item=findTypographyItem(kind,id,panel);
  if(!item)return true;
  const cfg=typographyConfig(kind,item);
  const raw=input.value.trim(),parsed=Number(raw);
  if(raw===''||!Number.isFinite(parsed))return true;
  if(role==='number'&&(parsed<cfg.min||parsed>cfg.max))return true;
  item.font_size=Math.max(cfg.min,Math.min(cfg.max,parsed));
  if(!fromQuick)activeItem={type:kind,id,panelId:panel.id};
  syncTypographySizeDOM(kind,id,item);
  updateDraft();
  if(!fromQuick){updateActiveScopeElements();updateActiveCardStyles();if(quickInspectorVisible)renderQuickInspector();}
  return true;
}
function handleTypographyChange(input,fromQuick=false){
  const role=input.dataset.typoSizeInput;
  if(!role)return false;
  const kind=input.dataset.typoKind,id=input.dataset.typoId;
  const panel=currentPanel(),item=findTypographyItem(kind,id,panel);
  if(!item)return true;
  const cfg=typographyConfig(kind,item);
  const raw=input.value.trim(),parsed=Number(raw);
  if(role==='number'){
    if(raw===''||!Number.isFinite(parsed)){
      input.value=cfg.size;
    }else{
      const clamped=Math.max(cfg.min,Math.min(cfg.max,parsed));
      item.font_size=clamped;
      input.value=clamped;
    }
  }
  syncTypographySizeDOM(kind,id,item);
  updateDraft();
  if(!fromQuick&&quickInspectorVisible)renderQuickInspector();
  return true;
}
function inspector(){const panel=currentPanel(),stages=state.manifest.panels?.[panel.id]?.stages??{},chars=characterLayers(panel),vState=voiceController.getState();let content='';
  if(tab==='direction')content=`${panelMemoSectionHTML(panel)}<div class="section-label">演出・ビジュアル <span class="eyebrow">VISUAL</span></div>${field('脚本・ト書き（再生成入力）','direction',{rows:3,voice:{panelId:panel.id,panelSlot:panel.layout.slot,targetType:'panel_direction',fieldLabel:'脚本・ト書き'}})}${field('主役（生成対象）','visual.character',{values:draft.characters.map(c=>[c.id,c.name])})}<div class="field-row">${field('ショット','visual.shot',{values:[['wide','ロング'],['medium','ミディアム'],['closeup','クローズアップ'],['extreme_closeup','表情アップ'],['low_angle','あおり'],['overhead','俯瞰'],['dynamic','動きのある構図'],['establishing','状況説明']]})}${field('表情（演出意図・自由入力）','visual.expression',{placeholder:'例: ためらいがちに視線を伏せる',suggestions:[['ためらい','hesitate'],['真剣','serious'],['驚き','surprised'],['微笑み','smile'],['悲しみ','sad'],['照れ隠し','blush'],['焦り','flustered']]})}</div>${field('ポーズ','visual.pose',{rows:2})}${field('追加の視覚演出意図（日本語）','visual.prompt',{rows:3,placeholder:'例: 逆光で横顔を照らし、肩にわずかな緊張感を出す',help:'正本は日本語の演出意図のみ保持します。モデル別の英語プロンプト変換は後工程のコンパイラスキルが担当します。'})}<div class="prompt-maker"><div><strong>${icon('spark')} このコマの絵を作る</strong><p>Gemini用は背景込みJPG、詳細／GPT用は透過人物素材です。</p></div><select id="prompt-format" aria-label="画像指示の形式">${options([['short','短い指示（透過）'],['detailed','詳細指示（透過）'],['gemini','Gemini用（背景込みJPG）'],['gpt','GPT用（透過）']],promptFormat)}</select><button class="small primary" data-action="copy-panel-prompt">指示をコピー</button></div>${refAssetsUI.renderSection(panel,draft.characters)}<div class="advanced-only"><div class="field-row">${field('Seed','visual.seed',{type:'number',min:0,step:1})}${field('線幅','line.width',{type:'number',min:.2,max:4,step:.1})}</div><p class="help-text">表情の変更は演出から、線幅の変更は線処理から再ビルドします。</p><button class="small" data-action="global-line">${icon('layers')} 全コマの線幅を揃える</button></div><div class="inspector-rule"></div><div class="dialogue-card scope-card${isCardSelected('background','background',panel.id)?' active-card':''}" data-card-type="background" data-card-id="background" data-card-panel="${esc(panel.id)}"><div class="section-label">背景・静止効果</div>${field('背景','background.type',{values:backgroundSelectOptions(panel.background.type)})}${backgroundPresetPickerHTML(panel,'right')}${backgroundOptionsHTML(panel,'right')}<label class="field"><span class="field-title">効果</span><select data-static-effect>${options([['none','なし'],['focus','集中線'],['speed','スピード線'],['tone','トーン']],staticEffect(panel))}</select></label><div class="field"><div class="field-title"><span>背景の舞台・演出意図（日本語・任意）</span>${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'background_prompt',fieldLabel:'背景の舞台・演出意図',compact:true,voiceState:vState})}</div><textarea data-field="background.prompt" data-scope="panel" rows="2" placeholder="例: 夕暮れの屋上、柵越しにオレンジ色の空と街並み、目立たせたい小道具">${esc(panel.background.prompt??'')}</textarea></div><div class="field-row" style="margin-top:8px"><button class="small" data-action="upload-background">${icon('upload')} 背景画像を読み込む</button>${panel.background.type==='image'||panel.background.file||panel.background.composite?`<button class="small quiet danger" data-action="delete-background">${icon('trash')} 背景画像を削除</button>`:''}</div></div>${visualPlanUI.renderSection(panel)}`;
  if(tab==='dialogue')content=`<div class="section-label">台詞・吹き出し <span class="eyebrow">DIALOGUE</span></div>${panel.dialogue.map((d,i)=>`<div class="dialogue-card${isCardSelected('dialogue',d.id,panel.id)?' active-card':''}" data-card-type="dialogue" data-card-id="${esc(d.id)}" data-card-panel="${esc(panel.id)}"><div class="dialogue-card-head"><span>${advanced()?esc(d.id):`台詞 ${i+1}`}</span><div style="display:inline-flex;align-items:center;gap:4px;margin-left:auto;"><label style="font-size:11px;color:var(--muted);display:inline-flex;align-items:center;gap:3px;">コマ:<select class="small" data-right-move-dialogue="${esc(d.id)}" data-from-panel="${esc(panel.id)}" style="font-size:11px;padding:1px 4px;height:22px;" title="別のコマへ移動">${options(currentPage().panels.map(p=>[p.id,`コマ ${p.layout.slot}${p.id===panel.id?' (現在)':''}`]),panel.id)}</select></label><button class="quiet small" data-action="cut-dialogue" data-dialogue-id="${esc(d.id)}" data-panel-id="${esc(panel.id)}" title="切り取り (Ctrl+X)">✂</button><button class="quiet small" data-action="copy-dialogue" data-dialogue-id="${esc(d.id)}" data-panel-id="${esc(panel.id)}" title="コピー (Ctrl+C)">📋</button><button class="quiet small" data-delete-dialogue="${i}" title="台詞を削除">${icon('trash')}</button></div></div>${field('話者',`dialogue.${i}.speaker`,{values:draft.characters.map(c=>[c.id,c.name])})}${field('日本語の台詞',`dialogue.${i}.text`,{rows:4,voice:{panelId:panel.id,panelSlot:panel.layout.slot,targetType:'dialogue_text',targetId:d.id,fieldLabel:`台詞 #${i+1}`}})}<div class="field-row">${field('文字の向き',`dialogue.${i}.direction`,{values:[['vertical','縦書き'],['horizontal','横書き']]})}${field('意味分類',`dialogue.${i}.type`,{values:[['speech','通常の会話'],['thought','心の声'],['narration','ナレーション']]})}</div>${typographyControlsHTML('dialogue',d,'right')}<div class="field"><span class="field-title">吹き出しの形</span>${balloonShapePickerHTML(d,'data-right-dialogue-shape',i)}</div>${balloonTailControlsHTML(d,'data-right-tail-style',i,'data-right-tail-aim',i)}${field('演出意図（制作メモ）',`dialogue.${i}.direction_note`,{rows:2,placeholder:'例：本心を隠しているため、セリフは丁寧だが吹き出しは小さく圧迫感を出す',voice:{panelId:panel.id,panelSlot:panel.layout.slot,targetType:'dialogue_direction_note',targetId:d.id,fieldLabel:`台詞 #${i+1} 演出意図`}})}<label class="field"><span class="field-title">English（原文は残ります）</span><textarea data-translation="${d.id}" rows="3">${esc(draft.locales?.en?.[d.id]??'')}</textarea></label><div class="field-row advanced-only">${field('横位置 (X)',`dialogue.${i}.balloon.x`,{type:'number',min:-2,max:2,step:.01})}${field('縦位置 (Y)',`dialogue.${i}.balloon.y`,{type:'number',min:-2,max:2,step:.01})}</div><div class="field-row advanced-only">${field('幅',`dialogue.${i}.balloon.w`,{type:'number',min:.03,max:2,step:.01})}${field('高さ',`dialogue.${i}.balloon.h`,{type:'number',min:.03,max:2,step:.01})}</div></div>`).join('')}<div class="field-row" style="margin-top:6px;"><button class="small" data-action="add-dialogue">${icon('plus')} 台詞を追加</button>${clipboardDialogue?`<button class="small" data-action="paste-dialogue" data-panel-id="${esc(panel.id)}" title="クリップボードの台詞を貼り付け (Ctrl+V)">📋 台詞を貼り付け</button>`:''}</div><div class="inspector-rule"></div><div class="section-label">効果音・オノマトペ <span class="eyebrow">SFX</span></div>${(panel.sfx??[]).map((s,i)=>`<div class="dialogue-card${isCardSelected('sfx',s.id,panel.id)?' active-card':''}" data-card-type="sfx" data-card-id="${esc(s.id)}" data-card-panel="${esc(panel.id)}"><div class="dialogue-card-head"><span>${advanced()?esc(s.id):`効果音 ${i+1}`}</span><button class="quiet small" data-delete-sfx="${i}">${icon('trash')}</button></div>${field('日本語',`sfx.${i}.text`)}<label class="field"><span class="field-title">English</span><input data-translation="${s.id}" value="${esc(draft.locales?.en?.[s.id]??'')}"></label>${field('書体',`sfx.${i}.font_family`,{values:[['rock','勢い'],['reggae','不穏'],['gothic','太字'],['rampart','縁取り']]})}${typographyControlsHTML('sfx',s,'right')}<div class="field-row">${field('回転',`sfx.${i}.rotation`,{type:'number',min:-180,max:180,step:1})}${field('幅',`sfx.${i}.w`,{type:'number',min:.03,max:2,step:.01})}</div><div class="field-row advanced-only">${field('横位置 (X)',`sfx.${i}.x`,{type:'number',min:-2,max:2,step:.01})}${field('縦位置 (Y)',`sfx.${i}.y`,{type:'number',min:-2,max:2,step:.01})}</div><div class="advanced-only">${field('高さ',`sfx.${i}.h`,{type:'number',min:.03,max:2,step:.01})}</div><div class="field-row"><button class="small" data-upload-sfx="${s.id}">${icon('upload')} ${s.image?'透過画像を差し替え':'特別な透過画像を使う'}</button>${s.image?`<button class="small quiet danger" data-delete-sfx-image="${s.id}">${icon('trash')} 画像を削除</button>`:''}</div></div>`).join('')}<button class="small" data-action="add-sfx">${icon('plus')} 効果音を追加</button><div class="inspector-rule"></div><div class="field-row">${field('文字サイズ（作品全体）','style.text.font_size',{type:'number',min:8,max:80,step:1,scope:'master'})}${field('文字の太さ（作品全体）','style.text.font_weight',{values:FONT_WEIGHT_OPTIONS.map(([w,label])=>[w,`${label} (${w})`]),scope:'master',defaultValue:400,valueType:'number'})}</div><p class="help-text">吹き出し・効果音はプレビュー上でドラッグ移動や選択枠のハンドルでサイズ調整ができます。ルビは「｜漢字《かんじ》」で指定。台詞と効果音の翻訳は同じ仕組みで保存されます。</p>`;
  if(tab==='layout'){
    const bgT=panel.background?.transform??{x:0,y:0,scale:1,flip:false,z:0};
    const isImageBg=panel.background?.type==='image'||panel.background?.composite===true;
    const bgSection=`<div class="inspector-rule"></div><div class="section-label">コマ画像・背景の配置 <span class="eyebrow">${panel.background?.composite?'COMPOSITE':'BACKGROUND'}</span></div>${isImageBg?`<div class="dialogue-card scope-card${isCardSelected('background','background',panel.id)?' active-card':''}" data-card-type="background" data-card-id="background" data-card-panel="${esc(panel.id)}"><div class="field-row"><label class="field"><span class="field-title">横位置 (X)</span><input type="number" min="-2" max="2" step=".01" data-background-transform="true" data-transform-key="x" value="${bgT.x}"></label><label class="field"><span class="field-title">縦位置 (Y)</span><input type="number" min="-2" max="2" step=".01" data-background-transform="true" data-transform-key="y" value="${bgT.y}"></label></div><label class="field"><span class="field-title">拡大・縮小 <span class="range-value">${Number(bgT.scale).toFixed(2)}</span></span><input type="range" min=".1" max="5" step=".05" data-background-transform="true" data-transform-key="scale" value="${bgT.scale}"></label><div class="field-row"><label class="field"><span class="field-title">Z位置 (重ね順)</span><input type="number" min="-10" max="50" step="1" data-background-transform="true" data-transform-key="z" value="${bgT.z??0}"></label><div style="display:flex;align-items:flex-end;padding-bottom:10px"><label class="inline-check"><input type="checkbox" data-background-transform="true" data-transform-key="flip" ${bgT.flip?'checked':''}> 左右反転</label></div></div><p class="help-text">アスペクト比を保ったまま拡大・縮小・配置できます。プレビュー上で画像をドラッグして移動も可能です。</p><div class="field-row"><button class="small quiet" data-action="reset-background-transform">配置を初期値に戻す</button><button class="small quiet danger" data-action="delete-background">${icon('trash')} ${panel.background?.composite?'完成画像を削除':'背景画像を削除'}</button></div>${!panel.background?.composite?`<div style="margin-top:8px">${backgroundOptionsHTML(panel,'right')}</div>`:''}</div>`:`<div class="dialogue-card scope-card${isCardSelected('background','background',panel.id)?' active-card':''}" data-card-type="background" data-card-id="background" data-card-panel="${esc(panel.id)}">${field('背景','background.type',{values:backgroundSelectOptions(panel.background?.type)})}${backgroundPresetPickerHTML(panel,'right')}${backgroundOptionsHTML(panel,'right')}<div style="margin-top:8px"><button class="small" data-action="upload-background">${icon('upload')} 背景画像を読み込む</button></div></div>`}`;
    content=`${panelMemoSectionHTML(panel,{compact:true})}<div class="section-label">ページのコマ割り <span class="eyebrow">LAYOUT</span></div>${pageTemplatePickerHTML(currentPage())}${currentPage().composition?`<p class="help-text">境界線をドラッグして移動、両端の丸をドラッグして傾きを調整。</p>`:`<p class="help-text">横2列・横3列もスマホでは読順どおり縦に並びます。追加・削除するとカスタムへ切り替わります。</p><div class="field-row"><button class="small" data-action="add-panel" ${currentPage().composition?'disabled':''}>${icon('plus')} コマを追加</button><button class="small" data-action="delete-panel" ${currentPage().panels.length<=1?'disabled':''}>${icon('trash')} コマを削除</button></div>${currentPage().layout_id==='custom'?`<div class="inspector-rule"></div><div class="section-label">カスタム矩形（0〜1）</div><div class="field-row">${['x','y','w','h'].map(k=>field(k.toUpperCase(),`layout.rect.${k}`,{type:'number',min:0,max:1,step:.01})).join('')}</div>`:''}`}<div class="inspector-rule"></div>${splitControls()}${bgSection}<div class="inspector-rule"></div><div class="section-label">人物レイヤー <button class="quiet small" data-action="add-character-layer">${icon('plus')} 人物</button></div>${chars.map((layer,i)=>{const t=layer.transform??panel.layout,name=draft.characters.find(c=>c.id===(layer.character_id??panel.visual.character))?.name??'人物',hasOccl=Boolean(layer.has_occlusion||layer.group_id),isRestored=Boolean(layer.occlusion_restored),isLocked=hasOccl&&!isRestored,hasAsset=layer.source==='primary'?(Boolean(panel.asset?.file)||Boolean(layer.asset)):Boolean(layer.asset),isAssetLocked=isLayerAssetLocked(panel,layer);return`<div class="dialogue-card character-layer-card${isCardSelected('character',layer.id,panel.id)?' active-card':''}" data-card-type="character" data-card-id="${esc(layer.id)}" data-card-panel="${esc(panel.id)}"><div class="dialogue-card-head"><span>${esc(name)} · ${esc(layer.id)}</span>${isAssetLocked?'<span class="badge" style="font-size:10px;padding:2px 6px;border-radius:4px;background:#15803d;color:#fff;">🛡️再生成保護</span>':''}${layer.locked?'<span class="badge" style="font-size:10px;padding:2px 6px;border-radius:4px;background:#475569;color:#fff;">🔒位置ロック</span>':''}${hasOccl?`<span class="badge" style="font-size:10px;padding:2px 6px;border-radius:4px;background:${isRestored?'#15803d':'#c2410c'};color:#fff;">${isRestored?'補完済 (個別可)':'⚠️重なり連動中'}</span>`:''}${i?`<button class="quiet small" data-delete-layer="${esc(layer.id)}" title="人物レイヤーを削除">${icon('trash')}</button>`:'<span class="eyebrow">PRIMARY</span>'}</div>${hasOccl?`<div style="font-size:11px;color:#9a3412;background:#fff7ed;padding:6px 8px;border-radius:4px;margin-bottom:8px;border:1px solid #fed7aa;">${isLocked?'🔒 <b>オクルージョン未復元</b>: 隠蔽部位が未補完のため、誤認防止のためグループ連動移動に制限されています。':'✓ <b>補完済み</b>: 個別移動が許可されています。'}<br><label class="inline-check" style="margin-top:4px;display:inline-flex;align-items:center;cursor:pointer;"><input type="checkbox" data-layer-restore-toggle="${esc(layer.id)}" ${isRestored?'checked':''}> 隠蔽部を復元済みとして個別移動を許可</label></div>`:''}<label class="field"><span class="field-title">人物</span><select data-layer-character="${esc(layer.id)}">${options(draft.characters.map(c=>[c.id,c.name]),layer.character_id??panel.visual.character)}</select></label><div class="field-row"><label class="field"><span class="field-title">横位置</span><input type="number" min="-2" max="2" step=".01" data-layer-transform="${esc(layer.id)}" data-transform-key="x" value="${t.x}"></label><label class="field"><span class="field-title">縦位置</span><input type="number" min="-2" max="2" step=".01" data-layer-transform="${esc(layer.id)}" data-transform-key="y" value="${t.y}"></label></div><label class="field"><span class="field-title">拡大率 <span class="range-value">${Number(t.scale).toFixed(2)}</span></span><input type="range" min=".1" max="5" step=".05" data-layer-transform="${esc(layer.id)}" data-transform-key="scale" value="${t.scale}"></label><div class="field-row"><label class="field"><span class="field-title">Z位置 (重ね順)${Number(t.z??(layer.source==='primary'?1:2))<0?' <b style="color:var(--accent)">[ぶち抜き]</b>':''}</span><input type="number" min="-10" max="50" step="1" data-layer-transform="${esc(layer.id)}" data-transform-key="z" value="${t.z??(layer.source==='primary'?1:2)}"></label><div style="display:flex;align-items:flex-end;padding-bottom:10px"><label class="inline-check"><input type="checkbox" data-layer-transform="${esc(layer.id)}" data-transform-key="flip" ${t.flip?'checked':''}> 左右反転</label></div></div><div style="margin:4px 0 4px"><label class="inline-check" style="cursor:pointer;font-size:11px"><input type="checkbox" data-layer-asset-lock="${esc(layer.id)}" ${isAssetLocked?'checked':''} ${!hasAsset&&!isAssetLocked?'disabled':''}> <span>🛡️ 画像を再生成から保護（確定済み素材）</span></label></div><div style="margin:2px 0 8px"><label class="inline-check" style="cursor:pointer;font-size:11px"><input type="checkbox" data-layer-lock="${esc(layer.id)}" ${layer.locked?'checked':''}> <span>🔒 位置をロック（ドラッグ禁止・クリック透過）</span></label></div><div class="field-row"><button class="small" data-upload-layer="${esc(layer.id)}">${icon('upload')} ${layer.source==='primary'?'主役の透過素材':'透過人物画像'}を${hasAsset?'差し替え':'読み込む'}</button>${hasAsset?`<button class="small quiet danger" data-delete-layer-asset="${esc(layer.id)}">${icon('trash')} 素材画像を削除</button>`:''}</div>${i?`<div style="margin-top:8px;display:flex;justify-content:flex-end"><button class="small quiet danger" data-delete-layer="${esc(layer.id)}">${icon('trash')} 人物レイヤーを削除</button></div>`:''}</div>`;}).join('')}<label class="inline-check"><input type="checkbox" data-field="manual_override" ${panel.manual_override?'checked':''}> 手動調整のコマとして記録</label><p class="help-text">画像や人物ごとに透過PNGを重ねられます。プレビュー上でドラッグしても配置を更新できます。</p>`;
  }
  if(tab==='asset'){const composite=panel.background?.composite===true,hasBgFile=Boolean(panel.background?.file),hasCharAsset=Boolean(panel.asset?.file)||Boolean(panel.asset?.locked),asset=composite?panel.background.file:(panel.asset?.locked?panel.asset.file:stages.segment?.file);content=`<div class="section-label">コマの画像 <span class="eyebrow">${composite?'COMPLETE PANEL':advanced()?'RGBA PNG':'IMAGE'}</span></div><div class="asset-preview">${asset?`<img src="${esc(asset)}" alt="コマ素材の確認">`:'<p class="help-text">まだ画像がありません</p>'}</div>${(composite||hasBgFile||hasCharAsset)?`<div class="field-row" style="margin-bottom:12px">${composite?`<button class="small danger" data-action="delete-background">${icon('trash')} 完成画像を削除</button>`:''}${!composite&&hasBgFile?`<button class="small danger" data-action="delete-background">${icon('trash')} 背景画像を削除</button>`:''}${hasCharAsset?`<button class="small danger" data-action="delete-panel-asset">${icon('trash')} 人物素材を削除</button>`:''}</div>`:''}<div class="import-route recommended-route"><div><span class="mode-tag">Gemini向け</span><strong>かんたん貼り付け</strong><p>背景込みJPGを完成コマとして使います。台詞は後から編集できます。</p></div><button class="small primary" data-action="upload-composite">${icon('upload')} 完成画像を使う</button></div><div class="import-route"><div><strong>画像の一括取り込み</strong><p>フォルダまたは複数画像から、コマID（p001_01等）に一致する完成画像をまとめて反映します。</p></div><button class="small" data-action="batch-import-assets">${icon('layers')} まとめて取り込む</button></div><div class="import-route"><div><strong>あとから編集</strong><p>人物だけの透過PNG／WebP／GIF。人物と背景を個別に調整できます。</p></div><button class="small" data-action="upload-character">${icon('upload')} 透過人物を使う</button></div><dl class="asset-metadata advanced-only"><dt>mode</dt><dd>${composite?'composite':'layers'}</dd><dt>source</dt><dd>${esc(panel.asset.source)}</dd><dt>revision</dt><dd>${esc(stages.segment?.source_revision??'—')}</dd><dt>hash</dt><dd>${esc(stages.segment?.hash?.slice(0,16)??'—')}</dd></dl>${!composite?`<label class="inline-check"><input type="checkbox" id="asset-lock" ${panel.asset.locked?'checked':''}> ${icon('lock')} この素材を保護する</label><p class="help-text">保護した素材は、ほかの変更を反映しても作り直されません。</p>`:''}${asset?`<a href="${esc(asset)}" download class="muted" style="font-size:10px">使用中のPNGをダウンロード ↗</a>`:''}<div class="advanced-only"><div class="inspector-rule"></div><div class="section-label">ここからやり直す</div><div class="stack-buttons">${['raw','line','segment'].map(s=>`<button class="small" data-rebuild="${s}" ${state.job.running||panel.asset.locked?'disabled':''}>${icon('play')} ${LABELS[s]}から再ビルド</button>`).join('')}</div><p class="help-text">入力・出力・生成元revisionはビルドマニフェストで追跡できます。</p></div>`;}
  if(tab==='motion'){const target=chars.find(layer=>layer.id===motionTarget)??chars[0],camera=(panel.motion??[]).find(item=>item.target==='camera'),person=(panel.motion??[]).find(item=>item.target===target?.id),effects=Array.isArray(panel.effects)?panel.effects:panel.effects==='none'?[]:[{id:'legacy',preset:panel.effects,intensity:.5,center:{x:.5,y:.5}}];content=`<div class="section-label">コマ演出 <span class="eyebrow">WEB MOTION</span></div><label class="field"><span class="field-title">カメラ</span><select data-motion-preset="camera">${options([['none','なし'],['zoom_in','ゆっくり寄る'],['zoom_out','引く'],['pan_lr','左→右パン'],['shake','微振動']],camera?.preset??'none')}</select></label>${camera?`<label class="field"><span class="field-title">時間（ms）</span><input type="number" min="100" max="60000" step="100" data-motion-duration="${camera.id}" value="${camera.duration}"></label>`:''}<div class="inspector-rule"></div><div class="section-label">人物</div><label class="field"><span class="field-title">対象</span><select id="motion-target">${chars.map(layer=>`<option value="${esc(layer.id)}" ${layer.id===target?.id?'selected':''}>${esc(draft.characters.find(c=>c.id===(layer.character_id??panel.visual.character))?.name??layer.id)}</option>`).join('')}</select></label>${target?`<label class="field"><span class="field-title">動き</span><select data-motion-preset="${esc(target.id)}">${options([['none','なし'],['breathing','呼吸'],['sway','微揺れ'],['fade_in','フェードイン'],['slide_in','スライドイン']],person?.preset??'none')}</select></label>${person?`<label class="field"><span class="field-title">時間（ms）</span><input type="number" min="100" max="60000" step="100" data-motion-duration="${person.id}" value="${person.duration}"></label>`:''}`:'<p class="help-text">先に配置タブで人物レイヤーを追加してください。</p>'}<div class="inspector-rule"></div><div class="section-label">エフェクト <button class="quiet small" data-action="add-effect">${icon('plus')} 追加</button></div>${effects.map(effect=>`<div class="dialogue-card${isCardSelected('effect',effect.id,panel.id)?' active-card':''}" data-card-type="effect" data-card-id="${esc(effect.id)}" data-card-panel="${esc(panel.id)}"><div class="dialogue-card-head"><span>${esc(effect.preset)}</span><button class="quiet small" data-delete-effect="${esc(effect.id)}">${icon('trash')}</button></div><label class="field"><span class="field-title">preset</span><select data-effect-field="${esc(effect.id)}" data-effect-key="preset">${options([['focus','集中線'],['speed','スピード線'],['tone','トーン'],['dust','パーティクル：埃'],['spark','パーティクル：光']],effect.preset)}</select></label><label class="field"><span class="field-title">強度 <span class="range-value">${Number(effect.intensity??.5).toFixed(2)}</span></span><input type="range" min="0" max="1" step=".05" data-effect-field="${esc(effect.id)}" data-effect-key="intensity" value="${effect.intensity??.5}"></label>${effect.preset==='focus'?`<div class="field-row"><label class="field"><span class="field-title">中心 X</span><input type="number" min="0" max="1" step=".01" data-effect-field="${esc(effect.id)}" data-effect-key="center.x" value="${effect.center?.x??.5}"></label><label class="field"><span class="field-title">中心 Y</span><input type="number" min="0" max="1" step=".01" data-effect-field="${esc(effect.id)}" data-effect-key="center.y" value="${effect.center?.y??.5}"></label></div>`:''}</div>`).join('')}<button class="primary" data-action="motion-preview">${icon('play')} ${motionPreview?'動きを停止':'動きをプレビュー'}</button><p class="help-text">プリセットだけを保存します。自由キーフレーム編集はまだ行いません。motion / effects が空なら従来どおり静止漫画です。</p>`;}
  if(view==='name'&&tab==='direction')content+=referenceSection(panel);
  const voiceBar=`<div class="inspector-voice-bar"><span class="inspector-voice-label">音声メモ</span><div class="inspector-voice-btns">${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'panel_direction_note',fieldLabel:'演出意図',buttonText:'演出意図',voiceState:vState})}${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'panel_reason',fieldLabel:'修正理由',buttonText:'修正理由',voiceState:vState})}</div></div>`;
  return `<aside class="inspector"><div class="inspector-title"><h2>コマの編集</h2><span class="mono">${esc(panel.id)} <button class="quiet small mobile-inspector-toggle" data-action="toggle-inspector">${icon('close')}</button></span></div>${voiceBar}<div class="inspector-tabs">${[['direction','演出'],['dialogue','台詞'],['layout','配置'],['asset','素材'],['motion','モーション']].map(([id,label])=>`<button class="inspector-tab ${tab===id?'active':''}" data-tab="${id}">${label}</button>`).join('')}</div>${scopeBannerHTML(panel)}<div class="inspector-body">${content}</div></aside>`;
}
function selectElement(item,openInspector=true,clientPos=null){
  if(!item){activeItem=null;quickInspectorVisible=false;render();return;}
  if(item.type==='background'&&item.panelId!==selected&&!item.fromHandle){
    item={type:'panel',id:item.panelId,panelId:item.panelId};
  }
  activeItem=item;
  selected=item.panelId;
  if(item.type==='dialogue'||item.type==='sfx')tab='dialogue';
  else if(item.type==='character')tab='layout';
  else if(item.type==='background')tab=view==='name'?'direction':'layout';
  else if(item.type==='effect')tab='motion';
  if(openInspector&&item.type!=='panel'){
    if(item.panelId!==activeItem?.panelId||item.type!=='background')quickNameTextTab='bg_prompt';
    quickInspectorVisible=true;
    if(clientPos){
      const isNameBg=view==='name'&&item.type==='background';
      const pad=16,w=Math.min(isNameBg?472:368,Math.max(220,window.innerWidth-pad*2)),h=isNameBg?520:470;
      const preferLeft=clientPos.x+w+36>window.innerWidth&&clientPos.x-w-24>=pad;
      const rawLeft=preferLeft?clientPos.x-w-24:clientPos.x+20;
      const left=Math.max(pad,Math.min(Math.max(pad,window.innerWidth-w-pad),rawLeft));
      const top=Math.max(70,Math.min(Math.max(70,window.innerHeight-h-pad),clientPos.y-30));
      quickInspectorPos={top,left};
    }
  }else if(item.type==='panel'){
    quickInspectorVisible=false;
  }
  render();
  scrollToActiveCard();
  if(openInspector&&item.type==='dialogue'){
    requestAnimationFrame(()=>{
      const ta=document.querySelector('#quick-inspector-root .quick-textarea');
      if(ta){ta.focus();ta.setSelectionRange(ta.value.length,ta.value.length);}
    });
  }
}
function scrollToActiveCard(){
  requestAnimationFrame(()=>{
    const card=document.querySelector('.inspector .active-card');
    if(card)card.scrollIntoView({behavior:'smooth',block:'nearest'});
  });
}
function updateActiveScopeElements(){
  document.querySelectorAll('.editor-view .active-scope').forEach(el=>el.classList.remove('active-scope'));
  if(!activeItem)return;
  const idSel=activeItem.id!==undefined?CSS.escape(String(activeItem.id)):'';
  const panelSel=activeItem.panelId!==undefined?CSS.escape(String(activeItem.panelId)):'';
  if(activeItem.type==='panel'){
    document.querySelector(`.editor-view .manga-panel[data-panel-id="${panelSel}"]`)?.classList.add('active-scope');
  }else if(activeItem.type==='dialogue'){
    document.querySelector(`.editor-view .panel-balloon[data-dialogue-id="${idSel}"]`)?.classList.add('active-scope');
    document.querySelector(`.editor-view .balloon-tail-handle[data-dialogue-id="${idSel}"]`)?.classList.add('active-scope');
  }else if(activeItem.type==='character'){
    document.querySelector(`.editor-view .panel-character[data-layer-id="${idSel}"]`)?.classList.add('active-scope');
  }else if(activeItem.type==='sfx'){
    document.querySelector(`.editor-view .panel-sfx[data-sfx-id="${idSel}"]`)?.classList.add('active-scope');
  }else if(activeItem.type==='background'){
    const p=document.querySelector(`.editor-view .manga-panel[data-panel-id="${panelSel}"]`);
    p?.querySelector('.panel-background')?.classList.add('active-scope');
    p?.querySelector('.bg-pivot-indicator')?.classList.add('active-scope');
    p?.querySelector('.bg-center-handle')?.classList.add('active-scope');
  }else if(activeItem.type==='effect'){
    const p=document.querySelector(`.editor-view .manga-panel[data-panel-id="${panelSel}"]`);
    p?.querySelector('.panel-effects')?.classList.add('active-scope');
    p?.querySelector(`.effect-center-handle[data-effect-id="${idSel}"]`)?.classList.add('active-scope');
    p?.querySelector('.panel-effect-chip')?.classList.add('active-scope');
  }
}
function updateActiveCardStyles(){
  document.querySelectorAll('.inspector .active-card').forEach(el=>el.classList.remove('active-card'));
  const bannerHost=document.querySelector('.inspector-scope-banner');
  if(activeItem){
    const typeSel=CSS.escape(String(activeItem.type)),idSel=CSS.escape(String(activeItem.id));
    const card=document.querySelector(`.inspector [data-card-type="${typeSel}"][data-card-id="${idSel}"]`);
    card?.classList.add('active-card');
  }
  const panel=currentPanel();
  const nextBanner=scopeBannerHTML(panel);
  if(bannerHost){
    if(nextBanner)bannerHost.outerHTML=nextBanner;
    else bannerHost.remove();
  }else if(nextBanner){
    document.querySelector('.inspector-tabs')?.insertAdjacentHTML('afterend',nextBanner);
  }
}
function ensureQuickInspectorRoot(){
  let root=$('#quick-inspector-root');
  if(!root){
    root=document.createElement('div');
    root.id='quick-inspector-root';
    document.body.append(root);
  }
  bindQuickInspectorEvents(root);
  return root;
}
function quickNameBackgroundHTML(panel,bgT,isImageBg,bgTypeOpts){
  const hasBgFile=Boolean(panel.background?.file||panel.background?.composite);
  const isScene3d=panel.background?.type==='scene3d';
  const bgDisabled=isImageBg?'':'disabled';
  const vState=voiceController.getState();
  const hasBgPrompt=Boolean(panel.background?.prompt?.trim());
  const hasDirection=Boolean(panel.direction?.trim());
  const activeTextTab=quickNameTextTab==='direction'?'direction':'bg_prompt';
  const textAreaMarkup=activeTextTab==='direction'
    ?`<div class="quick-textarea-mic-wrap">
        <textarea class="quick-note-textarea quick-bg-prompt-textarea" data-quick-panel-direction="${esc(panel.id)}" rows="3" placeholder="このコマで起きる出来事・芝居・ト書きを入力…">${esc(panel.direction??'')}</textarea>
        <div class="quick-textarea-mic-float">${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'panel_direction',fieldLabel:'脚本・ト書き',compact:true,voiceState:vState})}</div>
      </div>`
    :`<div class="quick-textarea-mic-wrap">
        <textarea class="quick-note-textarea quick-bg-prompt-textarea" data-quick-bg-prompt="${esc(panel.id)}" rows="3" ${isScene3d?'disabled':''} placeholder="${isScene3d?'scene3d 背景では背景プロンプトは使用しません':'例: 夜の濡れた裏路地。街灯の逆光で孤独感を出し、足元の空き缶を目立たせる'}">${esc(panel.background?.prompt??'')}</textarea>
        ${isScene3d?'':`<div class="quick-textarea-mic-float">${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'background_prompt',fieldLabel:'背景の舞台・演出意図',compact:true,voiceState:vState})}</div>`}
      </div>`;
  const directionPeek=activeTextTab==='bg_prompt'&&hasDirection
    ?`<button type="button" class="quick-direction-peek" data-quick-name-text-tab="direction" title="クリックして脚本・ト書きを編集"><span class="quick-peek-tag">ト書き</span><span class="quick-peek-text">${esc(panel.direction)}</span></button>`
    :'';
  return `
    <div class="quick-name-bg-grid">
      <div class="quick-name-bg-col">
        <label class="quick-field">
          <span class="quick-field-label">背景タイプ</span>
          <select data-quick-bg-type>${options(bgTypeOpts,panel.background.type)}</select>
        </label>
        <button type="button" class="small quick-bg-upload-btn" data-action="upload-background">${icon('upload')} ${hasBgFile?'画像差し替え':'背景画像を読み込む'}</button>
        <label class="quick-field">
          <span class="quick-field-label">効果</span>
          <select data-quick-static-effect>${options([['none','なし'],['focus','集中線'],['speed','スピード線'],['tone','トーン']],staticEffect(panel))}</select>
        </label>
      </div>
      <div class="quick-name-bg-col">
        <div class="quick-name-bg-transforms${isImageBg?'':' is-disabled'}">
          <label class="quick-check-label quick-check-flip">
            <span>左右反転</span>
            <input type="checkbox" data-quick-bg-transform="flip" ${bgT.flip?'checked':''} ${bgDisabled}>
          </label>
          <div class="quick-field quick-scale-inline">
            <div class="quick-field-label">
              <span>拡大率</span>
              <span class="range-value mono">${Number(bgT.scale).toFixed(2)}</span>
            </div>
            <input type="range" min="0.1" max="5" step="0.05" data-quick-bg-transform="scale" value="${bgT.scale}" ${bgDisabled}>
          </div>
        </div>
        ${refAssetsUI.renderQuickControls(panel)}
      </div>
    </div>
    ${backgroundPresetPickerHTML(panel,'quick')}
    ${backgroundOptionsHTML(panel,'quick')}
    ${refAssetsUI.renderQuickRefList(panel,draft.characters)}
    <div class="quick-field">
      <div class="quick-field-label quick-bg-text-tabs">
        <div class="quick-btn-group quick-text-tab-group" role="tablist" aria-label="演出テキスト種別">
          <button type="button" class="quick-btn${activeTextTab==='bg_prompt'?' active':''}" data-quick-name-text-tab="bg_prompt" role="tab" aria-selected="${activeTextTab==='bg_prompt'}">背景の舞台・演出意図（日本語・任意）${hasBgPrompt?' ●':''}</button>
          <button type="button" class="quick-btn${activeTextTab==='direction'?' active':''}" data-quick-name-text-tab="direction" role="tab" aria-selected="${activeTextTab==='direction'}">脚本・ト書き${hasDirection?' ●':''}</button>
        </div>
      </div>
      ${directionPeek}
      ${textAreaMarkup}
    </div>
    <div class="quick-inspector-footer">
      <button type="button" class="quiet small danger" data-action="delete-background" ${bgDisabled}>${icon('trash')} ${panel.background.composite?'完成画像を削除':'背景画像を削除'}</button>
      <button type="button" class="small quiet" data-action="reset-background-transform" ${bgDisabled}>配置リセット</button>
    </div>`;
}
function quickInspectorHTML(){
  if(!isPageEditor()||!quickInspectorVisible||!activeItem||activeItem.type==='panel')return '';
  const panel=currentPage().panels.find(p=>p.id===activeItem.panelId);
  if(!panel)return '';
  let title='',badgeClass='',badgeText='',body='';
  if(activeItem.type==='dialogue'){
    const dialogue=panel.dialogue.find(d=>d.id===activeItem.id);
    if(!dialogue)return '';
    const index=panel.dialogue.indexOf(dialogue);
    const speaker=draft.characters.find(c=>c.id===dialogue.speaker)?.name??dialogue.speaker;
    title=speaker;badgeText=`セリフ #${index+1}`;badgeClass='';
    body=`
      <div class="quick-field">
        <span class="quick-field-label">所属コマ <span class="mono muted">（選ぶと別コマへ即時移動）</span></span>
        <select data-quick-move-dialogue="${esc(dialogue.id)}" data-from-panel="${esc(panel.id)}">${options(currentPage().panels.map(p=>[p.id,`コマ ${p.layout.slot}${p.id===panel.id?' (現在)':''}`]),panel.id)}</select>
      </div>
      <label class="quick-field">
        <span class="quick-field-label">セリフ内容 <span class="mono muted">コマ ${panel.layout.slot}</span></span>
        <textarea class="quick-textarea" data-quick-dialogue-text="${esc(dialogue.id)}" rows="3" placeholder="台詞を入力…">${esc(dialogue.text)}</textarea>
      </label>
      <div class="quick-field-row">
        <label class="quick-field">
          <span class="quick-field-label">話者</span>
          <select data-quick-dialogue-speaker="${esc(dialogue.id)}">${options(draft.characters.map(c=>[c.id,c.name]),dialogue.speaker)}</select>
        </label>
        <label class="quick-field">
          <span class="quick-field-label">意味分類</span>
          <select data-quick-dialogue-type="${esc(dialogue.id)}">${options([['speech','通常の会話'],['thought','心の声'],['narration','ナレーション']],dialogue.type)}</select>
        </label>
      </div>
      <div class="quick-field">
        <span class="quick-field-label">文字方向</span>
        <div class="quick-btn-group">
          <button type="button" class="quick-btn ${dialogue.direction==='vertical'?'active':''}" data-quick-dialogue-dir="${esc(dialogue.id)}" data-dir="vertical">縦書き</button>
          <button type="button" class="quick-btn ${dialogue.direction==='horizontal'?'active':''}" data-quick-dialogue-dir="${esc(dialogue.id)}" data-dir="horizontal">横書き</button>
        </div>
      </div>
      ${typographyControlsHTML('dialogue',dialogue,'quick')}
      <div class="quick-field">
        <span class="quick-field-label">吹き出しの形</span>
        ${balloonShapePickerHTML(dialogue,'data-quick-dialogue-shape',dialogue.id)}
      </div>
      ${balloonTailControlsHTML(dialogue,'data-quick-tail-style',dialogue.id,'data-quick-tail-aim',dialogue.id)}
      <div class="quick-field">
        <div class="quick-field-label"><span>演出意図（制作メモ）</span>${voiceMicButtonHTML({panelId:panel.id,panelSlot:panel.layout.slot,targetType:'dialogue_direction_note',targetId:dialogue.id,fieldLabel:`セリフ #${index+1} 演出意図`,compact:true,voiceState:voiceController.getState()})}</div>
        <textarea class="quick-note-textarea" data-quick-dialogue-note="${esc(dialogue.id)}" rows="2" placeholder="例：本心を隠しているため、セリフは丁寧だが吹き出しは小さく圧迫感を出す">${esc(dialogue.direction_note??'')}</textarea>
      </div>
      <div class="quick-inspector-footer">
        <button type="button" class="quiet small" data-action="cut-dialogue" data-dialogue-id="${esc(dialogue.id)}" data-panel-id="${esc(panel.id)}" title="切り取り (Ctrl+X)">✂ 切り取り</button>
        <button type="button" class="quiet small" data-action="copy-dialogue" data-dialogue-id="${esc(dialogue.id)}" data-panel-id="${esc(panel.id)}" title="コピー (Ctrl+C)">📋 コピー</button>
        <button type="button" class="quiet small danger" data-delete-dialogue="${index}">${icon('trash')} 削除</button>
        <span class="quick-hint">別コマで Ctrl+V · ルビ：｜漢字《かんじ》</span>
      </div>`;
  }else if(activeItem.type==='character'){
    const layers=panelLayers(panel);
    const layer=layers.find(l=>l.id===activeItem.id);
    if(!layer)return '';
    const charName=draft.characters.find(c=>c.id===(layer.character_id??panel.visual.character))?.name??'人物';
    const transform=layer.transform??panel.layout;
    const hasAsset=layer.source==='primary'?(Boolean(panel.asset?.file)||Boolean(layer.asset)):Boolean(layer.asset);
    title=charName;badgeText=layer.source==='primary'?'主役人物':'人物レイヤー';badgeClass='character';
    body=`
      <label class="quick-field">
        <span class="quick-field-label">キャラクター</span>
        <select data-quick-layer-character="${esc(layer.id)}">${options(draft.characters.map(c=>[c.id,c.name]),layer.character_id??panel.visual.character)}</select>
      </label>
      <div class="quick-field-row">
        <label class="quick-field">
          <span class="quick-field-label">拡大率 <span class="range-value mono">${Number(transform.scale).toFixed(2)}</span></span>
          <input type="range" min="0.1" max="5" step="0.05" data-quick-layer-transform="${esc(layer.id)}" data-transform-key="scale" value="${transform.scale}">
        </label>
        <label class="quick-check-label" style="align-self:flex-end;padding-bottom:6px">
          <input type="checkbox" data-quick-layer-transform="${esc(layer.id)}" data-transform-key="flip" ${transform.flip?'checked':''}>
          <span>左右反転</span>
        </label>
      </div>
      <div class="quick-field-row">
        <label class="quick-field">
          <span class="quick-field-label">重ね順 (Z)${Number(transform.z??(layer.source==='primary'?1:2))<0?' <b style="color:var(--accent)">[ぶち抜き]</b>':''}</span>
          <input type="number" min="-10" max="50" step="1" data-quick-layer-transform="${esc(layer.id)}" data-transform-key="z" value="${transform.z??(layer.source==='primary'?1:2)}">
        </label>
        <button type="button" class="small" data-upload-layer="${esc(layer.id)}" style="align-self:flex-end">${icon('upload')} ${hasAsset?'画像差し替え':'画像読み込み'}</button>
      </div>
      <div style="margin:4px 0 6px">
        <label class="quick-check-label" style="cursor:pointer;font-size:11px">
          <input type="checkbox" data-quick-layer-lock="${esc(layer.id)}" ${layer.locked?'checked':''}>
          <span>🔒 位置をロック（クリック透過・下のコマを操作可能に）</span>
        </label>
      </div>
      <div class="quick-inspector-footer">
        <div style="display:flex;gap:4px">
          ${hasAsset?`<button type="button" class="quiet small danger" data-delete-layer-asset="${esc(layer.id)}">${icon('trash')} 素材を削除</button>`:''}
          ${layer.source!=='primary'?`<button type="button" class="quiet small danger" data-delete-layer="${esc(layer.id)}">${icon('trash')} レイヤー削除</button>`:'<span class="muted" style="font-size:10px">主役レイヤー</span>'}
        </div>
        <span class="quick-hint">プレビュー上でドラッグ移動可</span>
      </div>`;
  }else if(activeItem.type==='sfx'){
    const sfx=(panel.sfx??[]).find(s=>s.id===activeItem.id);
    if(!sfx)return '';
    const index=panel.sfx.indexOf(sfx);
    title=sfx.text||'効果音';badgeText=`効果音 #${index+1}`;badgeClass='sfx';
    body=`
      <label class="quick-field">
        <span class="quick-field-label">日本語テキスト</span>
        <input type="text" data-quick-sfx-field="${index}" data-sfx-key="text" value="${esc(sfx.text)}">
      </label>
      <div class="quick-field-row">
        <label class="quick-field">
          <span class="quick-field-label">書体</span>
          <select data-quick-sfx-field="${index}" data-sfx-key="font_family">${options([['rock','勢い'],['reggae','不穏'],['gothic','太字'],['rampart','縁取り']],sfx.font_family)}</select>
        </label>
        <label class="quick-field">
          <span class="quick-field-label">回転角度</span>
          <input type="number" min="-180" max="180" step="1" data-quick-sfx-field="${index}" data-sfx-key="rotation" value="${sfx.rotation}">
        </label>
      </div>
      ${typographyControlsHTML('sfx',sfx,'quick')}
      <div class="quick-hint">ドラッグ移動・枠ハンドルで拡大縮小（Shiftで比率維持）</div>
      <div class="quick-inspector-footer">
        <button type="button" class="quiet small danger" data-delete-sfx="${index}">${icon('trash')} 削除</button>
        <div style="display:flex;gap:4px">
          <button type="button" class="small" data-upload-sfx="${esc(sfx.id)}">${icon('upload')} 画像</button>
          ${sfx.image?`<button type="button" class="quiet small danger" data-delete-sfx-image="${esc(sfx.id)}">${icon('trash')} 画像削除</button>`:''}
        </div>
      </div>`;
  }else if(activeItem.type==='background'){
    const bgT=panel.background?.transform??{x:0,y:0,scale:1,flip:false,z:0};
    const isImageBg=panel.background.type==='image'||panel.background.composite===true;
    const bgTypeOpts=backgroundSelectOptions(panel.background?.type);
    const bgMeta=getBackgroundPresetMeta(panel.background?.type);
    title=panel.background.composite?'完成コマ画像':(panel.background.type==='image'?'背景画像':(bgMeta?bgMeta.label:'背景'));badgeText=panel.background.composite?'完成画像':'背景';badgeClass='bg';
    body=view==='name'
      ?quickNameBackgroundHTML(panel,bgT,isImageBg,bgTypeOpts)
      :`
      <label class="quick-field">
        <span class="quick-field-label">背景タイプ</span>
        <select data-quick-bg-type>${options(bgTypeOpts,panel.background.type)}</select>
      </label>
      ${backgroundPresetPickerHTML(panel,'quick')}
      ${isImageBg?`
        <div class="quick-field-row">
          <label class="quick-field">
            <span class="quick-field-label">拡大率 <span class="range-value mono">${Number(bgT.scale).toFixed(2)}</span></span>
            <input type="range" min="0.1" max="5" step="0.05" data-quick-bg-transform="scale" value="${bgT.scale}">
          </label>
          <label class="quick-check-label" style="align-self:flex-end;padding-bottom:6px">
            <input type="checkbox" data-quick-bg-transform="flip" ${bgT.flip?'checked':''}>
            <span>左右反転</span>
          </label>
        </div>
        <div class="quick-field-row">
          <button type="button" class="small quiet" data-action="reset-background-transform">配置リセット</button>
          <button type="button" class="small" data-action="upload-background">${icon('upload')} 画像差し替え</button>
        </div>
        ${!panel.background?.composite?backgroundOptionsHTML(panel,'quick'):''}
        <div class="quick-inspector-footer">
          <button type="button" class="quiet small danger" data-action="delete-background">${icon('trash')} ${panel.background.composite?'完成画像を削除':'背景画像を削除'}</button>
        </div>`:`
        ${backgroundOptionsHTML(panel,'quick')}
        <button type="button" class="small" data-action="upload-background" style="margin-top:4px">${icon('upload')} 背景画像を読み込む</button>`}`;
  }else if(activeItem.type==='effect'){
    const effects=effectList(panel);
    const effect=effects.find(e=>e.id===activeItem.id)??effects[0];
    if(!effect)return '';
    title=effect.preset;badgeText='エフェクト';badgeClass='effect';
    body=`
      <label class="quick-field">
        <span class="quick-field-label">効果プリセット</span>
        <select data-quick-effect-field="${esc(effect.id)}" data-effect-key="preset">${options([['focus','集中線'],['speed','スピード線'],['tone','トーン'],['dust','パーティクル：埃'],['spark','パーティクル：光']],effect.preset)}</select>
      </label>
      <label class="quick-field">
        <span class="quick-field-label">強度 <span class="range-value mono">${Number(effect.intensity??0.5).toFixed(2)}</span></span>
        <input type="range" min="0" max="1" step="0.05" data-quick-effect-field="${esc(effect.id)}" data-effect-key="intensity" value="${effect.intensity??0.5}">
      </label>
      <div class="quick-inspector-footer">
        <button type="button" class="quiet small danger" data-delete-effect="${esc(effect.id)}">${icon('trash')} 削除</button>
      </div>`;
  }
  if(!body)return '';
  const isNameBg=view==='name'&&activeItem.type==='background';
  const stylePos=quickInspectorPos?`top:${quickInspectorPos.top}px;left:${quickInspectorPos.left}px;`:`top:95px;right:340px;`;
  return `<div class="quick-floating-inspector${isNameBg?' is-name-bg':''}" id="quick-inspector" style="${stylePos}" role="dialog" aria-label="クイック編集インスペクター">
    <div class="quick-inspector-header" id="quick-inspector-header">
      <div class="quick-inspector-title"><span class="quick-inspector-badge ${badgeClass}">${badgeText}</span><strong>${esc(title)}</strong></div>
      <div class="quick-inspector-actions">
        <button type="button" class="quiet small" data-action="focus-right-panel" title="右パネルで詳しく編集">右パネル ↗</button>
        <button type="button" class="quiet small" data-action="close-quick-inspector" title="閉じる" aria-label="閉じる">${icon('close')}</button>
      </div>
    </div>
    <div class="quick-inspector-body">${body}</div>
  </div>`;
}
function renderQuickInspector(force=false){
  const prevQib=$('#quick-inspector .quick-inspector-body');
  const prevScroll=prevQib?prevQib.scrollTop:0;
  const root=ensureQuickInspectorRoot();
  const activeElement=document.activeElement;
  const inside=Boolean(activeElement&&root.contains(activeElement));
  let focusAttr=null;
  if(inside){
    if(!force&&['TEXTAREA','INPUT','SELECT'].includes(activeElement.tagName)&&activeElement.type!=='checkbox')return;
    for(const name of ['data-quick-dialogue-speaker','data-quick-dialogue-type','data-quick-layer-character','data-quick-bg-type','data-quick-static-effect','data-quick-ref-origin','data-quick-ref-purpose','data-quick-ref-control-type','data-quick-effect-field','data-quick-sfx-field','data-bg-opt','data-bg-category','data-bg-preset-pick']){
      if(activeElement.hasAttribute(name)){focusAttr=[name,activeElement.getAttribute(name)];break;}
    }
  }
  root.innerHTML=quickInspectorHTML();
  setupQuickInspectorDrag();
  if(prevScroll>0){
    const nextQib=$('#quick-inspector .quick-inspector-body');
    if(nextQib)nextQib.scrollTop=prevScroll;
  }
  if(force&&focusAttr){
    const sel=focusAttr[1]===''?`[${focusAttr[0]}]`:`[${focusAttr[0]}="${CSS.escape(focusAttr[1])}"]`;
    const restored=root.querySelector(sel);
    restored?.focus();
  }
}
function setupQuickInspectorDrag(){
  const inspectorEl=$('#quick-inspector'),header=$('#quick-inspector-header');
  if(!inspectorEl||!header)return;
  header.addEventListener('pointerdown',e=>{
    if(e.target.closest('button'))return;
    e.preventDefault();
    const ox=e.clientX,oy=e.clientY,rect=inspectorEl.getBoundingClientRect(),startX=rect.left,startY=rect.top;
    const move=evt=>{
      const nx=Math.max(10,Math.min(window.innerWidth-rect.width-10,startX+(evt.clientX-ox)));
      const ny=Math.max(65,Math.min(window.innerHeight-rect.height-10,startY+(evt.clientY-oy)));
      inspectorEl.style.left=`${nx}px`;inspectorEl.style.top=`${ny}px`;
      quickInspectorPos={left:nx,top:ny};
    };
    const up=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',up);};
    window.addEventListener('pointermove',move);window.addEventListener('pointerup',up);
  });
}
const savedWorkspaceScrollByPage = new Map();
let savedSidebarScroll = 0;
let savedInspectorScroll = 0;
let savedQuickInspectorScroll = 0;
let isRestoringScroll = false;

function captureScrollState(){
  if(isRestoringScroll)return;
  const ws=$('.main-workspace');
  if(ws&&pageId)savedWorkspaceScrollByPage.set(pageId,{top:ws.scrollTop,left:ws.scrollLeft});
  const sb=$('.sidebar');
  if(sb)savedSidebarScroll=sb.scrollTop;
  const ins=$('.inspector-body')||$('.inspector');
  if(ins)savedInspectorScroll=ins.scrollTop;
  const qib=$('.quick-inspector-body');
  if(qib)savedQuickInspectorScroll=qib.scrollTop;
}

function restoreScrollState(){
  isRestoringScroll=true;
  try {
    const ws=$('.main-workspace');
    if(ws&&pageId&&savedWorkspaceScrollByPage.has(pageId)){
      const pos=savedWorkspaceScrollByPage.get(pageId);
      if(pos){ws.scrollTop=pos.top;ws.scrollLeft=pos.left;}
    }
    const sb=$('.sidebar');
    if(sb&&savedSidebarScroll>0)sb.scrollTop=savedSidebarScroll;
    const ins=$('.inspector-body')||$('.inspector');
    if(ins&&savedInspectorScroll>0)ins.scrollTop=savedInspectorScroll;
    const qib=$('.quick-inspector-body');
    if(qib&&savedQuickInspectorScroll>0)qib.scrollTop=savedQuickInspectorScroll;
  } finally {
    queueMicrotask(()=>{isRestoringScroll=false;});
  }
}

function scheduleRestoreScrollState(){
  restoreScrollState();
  requestAnimationFrame(restoreScrollState);
}

document.addEventListener('scroll',event=>{
  if(isRestoringScroll)return;
  const target=event.target;
  if(!target||!(target instanceof HTMLElement))return;
  if(target.classList?.contains('main-workspace')&&pageId){
    savedWorkspaceScrollByPage.set(pageId,{top:target.scrollTop,left:target.scrollLeft});
  }else if(target.classList?.contains('sidebar')){
    savedSidebarScroll=target.scrollTop;
  }else if(target.classList?.contains('inspector-body')||target.classList?.contains('inspector')){
    savedInspectorScroll=target.scrollTop;
  }else if(target.classList?.contains('quick-inspector-body')){
    savedQuickInspectorScroll=target.scrollTop;
  }
},true);
function render(){
  captureScrollState();
  cleanup.forEach(fn=>fn());cleanup=[];const open=$('.app-shell')?.classList.contains('inspector-open');
  const histState=draftHistory.status();
  $('#app').innerHTML=`<div class="app-shell ${view==='name'?'name-mode':''} ${!isPageEditor()?'wide':''} ${view==='docs'?'content-only':''} ${advanced()?'advanced-mode':'simple-mode'} ${open?'inspector-open':''}"><header class="app-header"><div class="brand"><span class="brand-mark">m</span><div><div class="brand-name">manga gitflow</div><div class="brand-sub">EDITABLE MANGA STUDIO.</div></div></div><span class="header-divider"></span><div class="header-project">${icon('book')}<strong>${esc(draft.title)}</strong><span class="pill">${esc(draft.subtitle||'第1話')}</span></div>${buildStrip()}<div class="header-status" data-working-status aria-live="polite">${workingStatusHTML()}</div><div class="header-actions"><button class="quiet small icon-btn" data-action="undo" ${histState.canUndo?'':'disabled'} aria-label="元に戻す (Ctrl+Z)" title="操作を元に戻す (Ctrl+Z)">↶</button><button class="quiet small icon-btn" data-action="redo" ${histState.canRedo?'':'disabled'} aria-label="やり直す (Ctrl+Y)" title="やり直す (Ctrl+Y)">↷</button><button class="quiet" data-action="tutorial" aria-label="チュートリアル" title="チュートリアル">${icon('help')}</button><button class="quiet" id="settings" data-action="settings" aria-label="表示設定" title="表示設定">${icon('settings')}</button><button class="small" data-action="export-images" title="Web表示のまま縦長PNG（赤入れレビュー用）や連番PNG（Kindle用）を書き出します">${icon('download')}<span class="export-label">画像書き出し</span></button><button class="small" data-action="export" ${state.job.running?'disabled':''} title="Web漫画HTML一式と透過PNGをZIPで書き出し">${icon('download')}<span class="export-label">Web書き出し</span></button><button class="small" data-action="save-draft" title="作業保存 (Ctrl+S)" aria-label="作業保存 (Ctrl+S)" ${!hasUnsavedWork()||workingOperation?'disabled':''}>${icon('file')}<span class="save-draft-label">作業保存</span></button>${pendingApproval()?`<button class="small quiet danger" data-action="reject-approval" ${state.job.running||workingOperation?'disabled':''}>却下</button>`:''}<button class="small" data-action="commit" ${!changed()||state.job.running||workingOperation||hasWorkingConflict()?'disabled':''}>${icon('commit')} ${pendingApproval()?(isApprovalEdited()?'修正版を承認':'承認してコミット'):(advanced()?'コミット':'保存ポイント')}</button><button class="primary small" data-action="build" ${state.job.running?'disabled':''}>${icon('play')} ${state.job.running?(advanced()?'ビルド中…':'反映中…'):(advanced()?'再ビルド':'変更を反映')}</button></div></header>${sidebar()}<main class="main-workspace"><div class="working-status-mobile" data-working-status aria-live="polite">${workingStatusHTML()}</div>${toolbar()}<div id="view-content" style="display:flex;flex:1;flex-direction:column;min-height:0"></div></main>${inspector()}</div>`;
  renderContent({fromRender:true});
  renderQuickInspector();
  scheduleRestoreScrollState();
  if(!applyingHistory)recordUndoCheckpoint();
  renderVoiceDock(voiceController.getState());
}
function guideCard(guide){return `<article class="guide-card" id="guide-${esc(guide.id)}"><div class="guide-number">${esc(guide.number)}</div><div class="guide-copy"><p class="eyebrow">${esc(guide.summary)}</p><h2>${esc(guide.title)}</h2>${guide.paragraphs.map(p=>`<p>${esc(p)}</p>`).join('')}${guide.checklist?`<ul class="guide-checklist">${guide.checklist.map(item=>`<li>${icon('check')}<span>${esc(item)}</span></li>`).join('')}</ul>`:''}${guide.callout?`<aside class="guide-callout">${icon('spark')}<strong>${esc(guide.callout)}</strong></aside>`:''}${guide.template?`<button class="small guide-copy-button" data-copy-template="${esc(guide.template)}">${icon('file')} ${guide.template==='brainstorm'?'AIへの依頼文':'選択中のコマの画像指示'}をコピー</button>`:''}${guide.code?`<pre><code>${esc(guide.code)}</code></pre>`:''}</div></article>`;}
function docsView(){
  const guides=docsAudience==='technical'?TECH_GUIDES:BEGINNER_GUIDES;
  return `<div class="docs-view"><section class="docs-hero"><div><p class="eyebrow">MANGA GITFLOW GUIDE</p><h1>画像を、直し続けられる<br>漫画作品にする。</h1><p>一枚絵を作る速さではなく、台詞・翻訳・コマ構成をあとから育てられること。このガイドは最初の1ページから制作基盤の運用まで案内します。</p><div class="docs-hero-actions"><button class="primary" data-action="tutorial">${icon('play')} 4コマ完成チュートリアル</button><button data-docs-audience="${docsAudience==='beginner'?'technical':'beginner'}">${docsAudience==='beginner'?'技術者向けを見る':'初心者向けに戻る'} ${icon('arrow')}</button></div></div><div class="docs-hero-art" aria-hidden="true"><div class="hero-panel hero-panel-one"><span>1</span><i></i></div><div class="hero-panel hero-panel-two"><span>2</span><b>...</b></div><div class="hero-panel hero-panel-three"><span>3</span><em>!</em></div><div class="hero-panel hero-panel-four"><span>4</span><strong>つづく</strong></div></div></section><div class="docs-layout"><aside class="docs-toc"><p class="eyebrow">${docsAudience==='beginner'?'はじめての方':'TECHNICAL REFERENCE'}</p>${guides.map(g=>`<a href="#guide-${esc(g.id)}"><span>${esc(g.number)}</span>${esc(g.title)}</a>`).join('')}<div class="docs-mode-note"><strong>今の表示</strong><span>${advanced()?'仕組みを見ながら作る':'作品づくりに集中'}</span><button class="quiet small" data-action="settings">変更する</button></div></aside><section class="docs-content"><div class="docs-section-heading"><span>${docsAudience==='beginner'?'BEGINNER PATH':'TECHNICAL PATH'}</span><strong>${guides.length} chapters</strong></div>${guides.map(guideCard).join('')}<footer class="docs-footer"><span class="brand-mark">m</span><div><strong>迷ったら、まず1ページ。</strong><p>使い方はいつでも左の「使い方ガイド」から読み直せます。</p></div><button class="primary" data-view="editor">作品へ戻る</button></footer></section></div></div>`;
}
function startInteractive(container){let disposed=false,stop;cleanup.push(()=>{disposed=true;stop?.();});import('/shared/interactive.mjs').then(({mountInteractive})=>mountInteractive(container,draft)).then(result=>{if(disposed)result?.();else stop=result;}).catch(error=>{motionPreview=false;toast('Web演出を開始できませんでした: '+error.message,true);});}
function renderContent(opts={}){
  if(!opts.fromRender)captureScrollState();
  cleanup.forEach(fn=>fn());cleanup=[];const el=$('#view-content');if(!el)return;
  const prevHeight=el.offsetHeight;
  if(prevHeight>0)el.style.minHeight=`${prevHeight}px`;
  try {
  if(isPageEditor()) {
    const nameMode=view==='name';
    const pageIndex=draft.pages.indexOf(currentPage());
    const totalPages=draft.pages.length;
    const prevPage=pageIndex>0?draft.pages[pageIndex-1]:null;
    const nextPage=pageIndex<totalPages-1?draft.pages[pageIndex+1]:null;
    const prevBtnAttrs=prevPage?`data-page="${esc(prevPage.id)}" title="前のページ (Page ${String(pageIndex).padStart(2,'0')})"`:'disabled title="最初のページです"';
    const nextBtnAttrs=nextPage?`data-page="${esc(nextPage.id)}" title="次のページ (Page ${String(pageIndex+2).padStart(2,'0')})"`:'disabled title="最後のページです"';
    const pageDots=draft.pages.map((p,i)=>`<button type="button" class="carousel-dot${p.id===pageId?' active':''}" data-page="${esc(p.id)}" title="Page ${String(i+1).padStart(2,'0')}へ移動" aria-label="Page ${i+1}" ${p.id===pageId?'aria-current="page"':''}>${i+1}</button>`).join('');
    el.innerHTML=`<div class="stage-area editor-view"><div class="page-meta"><div class="page-meta-title"><h3>${esc(draft.subtitle??'第1話')}</h3>${nameMode?`<p>${esc(draft.scenes.find(scene=>scene.id===currentPage().scene_id)?.direction??'')}</p>`:''}</div><div class="page-carousel-nav" role="navigation" aria-label="ページ送り"><button type="button" class="carousel-nav-btn" ${prevBtnAttrs} aria-label="前のページ">‹</button><div class="carousel-dots">${pageDots}</div><button type="button" class="carousel-nav-btn" ${nextBtnAttrs} aria-label="次のページ">›</button></div><span class="page-meta-dims">PAGE ${String(pageIndex+1).padStart(2,'0')} / ${String(totalPages).padStart(2,'0')} · ${draft.page_size.width} × ${draft.page_size.height}</span></div><div class="page-carousel-stage"><button type="button" class="carousel-arrow prev" ${prevBtnAttrs} aria-label="前のページ">‹</button><div class="paper-wrap"><div class="paper" style="width:${zoom}%;max-width:${570*zoom/100}px">${nameMode?'':`<div class="paper-header"><div class="paper-title">${esc(draft.title)}</div><div class="paper-subtitle">AFTER SCHOOL, BEFORE WORDS.</div></div>`}<div id="page-canvas"></div><div class="paper-footer">— ${String(pageIndex+1).padStart(2,'0')} —</div></div></div><button type="button" class="carousel-arrow next" ${nextBtnAttrs} aria-label="次のページ">›</button></div><div class="preview-note">${nameMode?'コマを選択して右側で編集':'コマを選んで編集'} · 画像・人物・吹き出しをクリックして直接編集・ドラッグ配置<br>${state.settings.mode==='mock'?'サンプルモード · オリジナルのテスト素材を使用':`ComfyUI · ${esc(state.settings.comfy_url)}`}</div></div>`;
    const result=renderPage($('#page-canvas'),draft,currentPage(),state.manifest,{
      selected,
      activeItem,
      labels:true,
      nameMode,
      showNameDirections,
      showNameComposite,
      onSelect:id=>{selected=id;activeItem={type:'panel',id,panelId:id};quickInspectorVisible=false;render();},
      onSelectElement:(item,e)=>{
        const clientPos=e?{x:e.clientX,y:e.clientY}:null;
        selectElement(item,true,clientPos);
      },
      onBackgroundMove:(id,v)=>{const p=currentPage().panels.find(p=>p.id===id);p.background.transform??={x:0,y:0,scale:1,flip:false,z:0};p.background.transform.x=Math.max(-2,Math.min(2,Math.round(v.x*100)/100));p.background.transform.y=Math.max(-2,Math.min(2,Math.round(v.y*100)/100));selected=id;activeItem={type:'background',id:'background',panelId:id};render();},
      onBackgroundCenterMove:(id,v)=>{const p=currentPage().panels.find(p=>p.id===id);p.background.options??={};p.background.options.center={x:Math.max(-0.5,Math.min(1.5,Math.round(v.x*100)/100)),y:Math.max(-0.5,Math.min(1.5,Math.round(v.y*100)/100))};selected=id;activeItem={type:'background',id:'background',panelId:id};updateDraft();render();if(quickInspectorVisible)renderQuickInspector(true);},
      onCharacterMove:(id,layerId,v,evt)=>{
        const p=currentPage().panels.find(p=>p.id===id),x=Math.max(-2,Math.min(2,Math.round(v.x*100)/100)),y=Math.max(-2,Math.min(2,Math.round(v.y*100)/100));
        if(p.layers){
          const layer=p.layers.find(item=>item.id===layerId);
          if(layer){
            const dx=x-(layer.transform?.x??0),dy=y-(layer.transform?.y??0);
            const isGrouped=Boolean(layer.group_id);
            const isRestored=Boolean(layer.occlusion_restored);
            if(isGrouped&&!isRestored){
              for(const l of p.layers){
                if(l.group_id===layer.group_id){
                  l.transform??={x:0.5,y:0,scale:1,flip:false,z:1};
                  l.transform.x=Math.max(-2,Math.min(2,Math.round((l.transform.x+dx)*100)/100));
                  l.transform.y=Math.max(-2,Math.min(2,Math.round((l.transform.y+dy)*100)/100));
                  if(l.source==='primary'){p.layout.x=l.transform.x;p.layout.y=l.transform.y;}
                }
              }
              toast('🔒 重なりオクルージョン未復元のためグループ連動移動となります（隠蔽部位補完後に個別移動可能）', false);
            }else{
              layer.transform.x=x;layer.transform.y=y;
              if(layer.source==='primary'){p.layout.x=x;p.layout.y=y;}
            }
          }
        }else{
          p.layout.x=x;p.layout.y=y;
        }
        selected=id;activeItem={type:'character',id:layerId,panelId:id};render();
      },
      onBalloonMove:(pid,id,v)=>{const p=currentPage().panels.find(p=>p.id===pid);Object.assign(p.dialogue.find(d=>d.id===id).balloon,v);selected=pid;activeItem={type:'dialogue',id,panelId:pid};render();},
      onBalloonResize:(pid,id,v)=>{const p=currentPage().panels.find(p=>p.id===pid);Object.assign(p.dialogue.find(d=>d.id===id).balloon,v);selected=pid;activeItem={type:'dialogue',id,panelId:pid};render();},
      onBalloonTailMove:(pid,id,v)=>{const p=currentPage().panels.find(p=>p.id===pid);const d=p.dialogue.find(d=>d.id===id);d.balloon.tail={...(d.balloon.tail??{}),...v};selected=pid;activeItem={type:'dialogue',id,panelId:pid};render();},
      onEffectCenterMove:(pid,id,v)=>{const p=currentPage().panels.find(p=>p.id===pid);p.effects.find(item=>item.id===id).center=v;selected=pid;activeItem={type:'effect',id,panelId:pid};render();},
      onSfxMove:(pid,id,v)=>{const p=currentPage().panels.find(p=>p.id===pid);Object.assign(p.sfx.find(item=>item.id===id),v);selected=pid;activeItem={type:'sfx',id,panelId:pid};render();},
      onSfxResize:(pid,id,v)=>{const p=currentPage().panels.find(p=>p.id===pid);Object.assign(p.sfx.find(item=>item.id===id),v);selected=pid;activeItem={type:'sfx',id,panelId:pid};render();}
    });cleanup.push(result.destroy);
    const stageArea=$('.stage-area');
    if(stageArea){
      stageArea.addEventListener('click',e=>{
        if(!e.target.closest('.manga-panel,.panel-balloon,.panel-sfx,button,input,textarea,select')){
          if(activeItem&&activeItem.type!=='panel'){
            activeItem={type:'panel',id:selected,panelId:selected};
            quickInspectorVisible=false;
            render();
          }
        }
      });
    }
    const page=currentPage();
    if(page.composition && (nameMode||!motionPreview)){
      const canvas=$('#page-canvas');
      cleanup.push(mountBoundaryEditor(canvas, draft, page, state.manifest, candidate=>{
        const before=page.composition.tree, after=candidate.tree;
        const diff=changes(before,after,'composition.tree');
        let validation;
        try {
          validateMaster({...draft,pages:draft.pages.map(item=>item===page?{...page,composition:candidate}:item)});
          validation={ok:true};
        } catch(error) {
          validation={ok:false,message:error.message};
        }
        console.info('[Gutterline boundary]',{pageId:page.id,before,after,validation,diff});
        if(validation.ok && diff.length)page.composition=candidate;
        render();
        if(!validation.ok)toast(validation.message,true);
      },{nameMode,showNameDirections}));
    }
    if(!nameMode&&motionPreview)startInteractive($('#page-canvas'));
    applyLayers();
  } else if(view==='reader') {
    el.innerHTML=`<div id="reader-container" class="reader-view ${transcript?'show-transcript':''} ${scrollReader?'reader-scroll':''}"></div>`;
    cleanup.push(renderReader($('#reader-container'),draft,state.manifest,{locale}));if(motionPreview)startInteractive($('#reader-container'));
  } else if(view==='source') {
    el.innerHTML=`<div class="code-view"><textarea id="source-editor" spellcheck="false" aria-label="正本JSON">${esc(sourceText||JSON.stringify(draft,null,2))}</textarea><div class="code-actions"><span class="help-text">schema_version 1.0 · ${allPanels(draft).length} panels · UTF-8</span><button class="primary small" data-action="apply-source">${icon('check')} JSONを反映</button></div></div>`;
  } else if(view==='history') {
    el.innerHTML=`<div class="revision-list"><p class="eyebrow">SOURCE REVISIONS</p><h2 style="font-family:var(--serif);font-weight:500;margin:15px 0 6px">物語の変更を、残しておく。</h2><p class="help-text">正本のスナップショットと、その時点の素材・編集意図を保持します。復元も新しいコミットとして記録。</p>${state.history.map(r=>`<div class="revision-item"><span class="revision-point"></span><div class="revision-content"><h3>${esc(r.message)}</h3><p><span class="mono">${r.id.slice(0,7)}</span> · revision ${r.number} · ${new Date(r.created_at).toLocaleString('ja-JP')}${r.id===state.head.id?' · <span class="clean-badge">HEAD</span>':''}</p>${r.edits_count?`<div class="revision-intent-summary"><div class="revision-intent-meta"><span class="revision-intent-badge">${r.edits_count}件の意図記録</span>${r.edits_summary?`<span><strong>意図:</strong> ${esc(r.edits_summary)}</span>`:''}</div><button class="quiet small revision-edits-btn" data-view-edits="${r.id}">${icon('file')} 意図の詳細を見る</button></div>`:''}</div><button class="small" data-restore="${r.id}" ${r.id===state.head.id||state.job.running?'disabled':''}>復元</button></div>`).join('')}</div>`;
  } else if(view==='docs') {
    el.innerHTML=docsView();
  }
  } finally {
    el.style.minHeight='';
    scheduleRestoreScrollState();
  }
}
function applyLayers(){const area=$('.editor-view');if(area)for(const name of ['background','character','effects','balloon','text'])area.classList.toggle('hide-'+name,!layers.has(name));}
function updateDraft({renderPreview=true,coalesceKey=null}={}){if(view==='name')console.debug('[name edit]',{pageId,panelId:selected});if(!applyingHistory)recordUndoCheckpoint({coalesceKey});updateWorkingStatus();const strip=$('.build-strip');if(strip)strip.outerHTML=buildStrip();if(renderPreview)renderContent();}
function changes(a,b,prefix=''){let result=[];if(stableJSON(a)===stableJSON(b))return result;if(a&&b&&typeof a==='object'&&typeof b==='object'){for(const key of new Set([...Object.keys(a),...Object.keys(b)]))result.push(...changes(a[key],b[key],prefix?prefix+'.'+key:key));}else result.push({path:prefix,before:a,after:b});return result;}
function modal(html){const dialog=$('#modal');dialog.ondragover=null;dialog.ondrop=null;dialog.innerHTML=html;if(!dialog.open)dialog.showModal();dialog.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>dialog.close());return dialog;}
function modalHeading(title){return `<div class="modal-heading"><h2>${title}</h2><button class="quiet" data-close aria-label="閉じる">${icon('close')}</button></div>`;}
async function copyText(text,message='コピーしました'){
  if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(text);
  else {const area=document.createElement('textarea');area.value=text;area.style.position='fixed';area.style.opacity='0';document.body.append(area);area.select();document.execCommand('copy');area.remove();}
  toast(message);
}
function chooseUiMode(mode){uiMode=mode;writeLocal(UI_MODE_KEY,mode);if(!advanced()&&['source','history'].includes(view))view='editor';render();}
function onboardingModal(){
  const dialog=modal(`<div class="onboarding"><div class="onboarding-brand"><span class="brand-mark">m</span><span>はじめまして</span></div><p class="eyebrow">WELCOME TO MANGA GITFLOW</p><h1>どんなふうに漫画を<br>作りたいですか？</h1><p class="onboarding-lead">設定はあとからいつでも変更できます。Gitの経験ではなく、今見たい情報の量で選んでください。</p><div class="mode-cards"><button class="mode-card recommended" data-onboarding-mode="simple"><span class="mode-tag">おすすめ</span>${icon('spark')}<strong>作品づくりに集中したい</strong><small>AIと壁打ちして始め、難しい設定を隠し、必要な操作だけ案内します。</small><span class="mode-link">この表示で始める ${icon('arrow')}</span></button><button class="mode-card" data-onboarding-mode="advanced">${icon('code')}<strong>仕組みを見ながら作りたい</strong><small>作品データ、反映状況、保存履歴、JSON、接続設定を確認できます。</small><span class="mode-link">詳細表示で始める ${icon('arrow')}</span></button></div></div>`);
  dialog.querySelectorAll('[data-onboarding-mode]').forEach(button=>button.onclick=()=>{const mode=button.dataset.onboardingMode;dialog.close();chooseUiMode(mode);setTimeout(()=>tutorialModal(0),120);});
}
function comfyStudioModal(){
  openComfyStudio({modal,heading:modalHeading,esc,options,api,notify:toast,
    getSettings:()=>state.settings,characters:state.master.characters,characterId:currentPanel()?.visual.character,
    onSettings:next=>{setState(next,true);render();}});
}
function settingsModal(){
  const dialog=modal(`${modalHeading('表示と制作環境')}<p class="help-text">Gitの経験ではなく、制作中に見たい情報の量を選びます。作品データはどちらも同じです。</p><div class="mode-cards compact"><button class="mode-card ${!advanced()?'selected':''}" data-ui-mode="simple">${icon('spark')}<strong>作品づくりに集中</strong><small>内部用語と反映工程を隠して、必要な操作だけ表示します。</small></button><button class="mode-card ${advanced()?'selected':''}" data-ui-mode="advanced">${icon('code')}<strong>仕組みを見ながら作る</strong><small>作品データ、保存履歴、反映工程と接続設定を表示します。</small></button></div>${advanced()?`<div class="settings-technical"><div><strong>生成環境の接続</strong><p>ComfyUI・Planner・workflowの詳細設定です。</p></div><button class="small" id="open-connection-settings">接続設定を開く ${icon('arrow')}</button></div>`:''}<div class="modal-actions"><button class="primary" data-close>閉じる</button></div>`);
  dialog.querySelectorAll('[data-ui-mode]').forEach(button=>button.onclick=()=>{const mode=button.dataset.uiMode;dialog.close();chooseUiMode(mode);toast(mode==='advanced'?'詳細表示に切り替えました':'かんたん表示に切り替えました');});
  const comfyButton=document.createElement('button');
  comfyButton.className='small';
  comfyButton.textContent='ComfyUI・LoRA';
  comfyButton.onclick=comfyStudioModal;
  dialog.querySelector('.modal-actions').prepend(comfyButton);
  dialog.querySelector('#open-connection-settings')?.addEventListener('click',()=>{dialog.close();connectionSettingsModal();});
}
function tutorialModal(step=tutorialStep){
  const index=Math.max(0,Math.min(Number.isFinite(step)?step:0,TUTORIAL_STEPS.length-1)),item=TUTORIAL_STEPS[index];tutorialStep=index;writeLocal(TOUR_KEY,index);
  const dialog=modal(`${modalHeading('4コマ完成チュートリアル')}<div class="tutorial-progress" aria-label="${index+1} / ${TUTORIAL_STEPS.length}">${TUTORIAL_STEPS.map((_,i)=>`<span class="${i<=index?'active':''}"></span>`).join('')}</div><div class="tutorial-body"><div class="tutorial-visual" data-step="${index+1}"><span class="tutorial-page">PAGE 01</span><div class="tutorial-mini-panels"><i></i><i></i><i></i><i></i></div><strong>${String(index+1).padStart(2,'0')}</strong></div><div class="tutorial-copy"><p class="eyebrow">${esc(item.kicker)}</p><h2>${esc(item.title)}</h2><p>${esc(item.body)}</p><ul>${item.points.map(point=>`<li>${icon('check')}<span>${esc(point)}</span></li>`).join('')}</ul></div></div><div class="tutorial-actions"><button id="tutorial-back" ${index===0?'disabled':''}>戻る</button><button id="tutorial-try">画面で試す</button><button class="primary" id="tutorial-next">${index===TUTORIAL_STEPS.length-1?'完了':'次へ'} ${icon(index===TUTORIAL_STEPS.length-1?'check':'arrow')}</button></div>`);
  $('#tutorial-back').onclick=()=>tutorialModal(index-1);
  $('#tutorial-next').onclick=()=>{if(index===TUTORIAL_STEPS.length-1){writeLocal(TOUR_KEY,TUTORIAL_STEPS.length);dialog.close();view='editor';render();toast('チュートリアル完了。最初の1ページを仕上げましょう。');}else tutorialModal(index+1);};
  $('#tutorial-try').onclick=()=>{dialog.close();if(item.action==='reader')view='reader';else if(item.action==='idea'){view='docs';docsAudience='beginner';}else {view='editor';if(['direction','asset','dialogue'].includes(item.action))tab=item.action;}render();if(item.action==='direction')toast('「指示をコピー」から外部AIへ渡せます');if(item.action==='asset')toast('GeminiのJPGは「かんたん貼り付け」を使います');};
}
async function editsModal(revisionId){
  try{
    const edits=await api(`/api/edits?revision=${revisionId}`);
    const rev=state.history.find(h=>h.id===revisionId);
    if(!edits||edits.length===0){
      modal(`${modalHeading('編集意図とSkill記録')}<p class="help-text">このリビジョンには記録された編集意図がありません。</p><div class="modal-actions"><button class="primary" data-close>閉じる</button></div>`);
      return;
    }
    const html=`<div class="commit-intent-dialog">
      ${modalHeading(`編集意図 · Revision ${rev?.number??''} (${revisionId.slice(0,7)})`)}
      <p class="help-text">${esc(rev?.message??'')} — ${edits.length}件の意図記録</p>
      <div class="intent-panels-list">
        ${edits.map(e=>{const dialogueNotes=(e.explicit_direction_notes??[]).filter(n=>n.scope!=='panel'&&(n.dialogue_id||!e.direction_intent));return`<div class="intent-card">
          <div class="intent-card-head">
            <div class="intent-card-title">
              <span>${e.panel_id?`コマ ${esc(e.panel_id)}`:esc(e.category)}</span>
              ${e.character?`<span class="mono muted">(${esc(e.character)})</span>`:''}
              ${(e.revision_before!==undefined&&e.revision_after!==undefined)?`<span class="mono muted">rev ${esc(e.revision_before)} → ${esc(e.revision_after)}</span>`:''}
            </div>
            <div class="intent-card-badges">
              ${e.reason_source&&e.reason_source!=='none'?`<span class="voice-source-badge" data-source="${esc(e.reason_source)}">${esc(reasonSourceLabel(e.reason_source))}</span>`:''}
              <span class="intent-badge ${esc(e.target_skill)}">${esc(SKILL_CATEGORIES[e.target_skill]?.name??e.target_skill)}</span>
              ${e.include_in_learning?'<span class="intent-badge prompt">Skill改善対象</span>':''}
            </div>
          </div>
          <div style="font-size:12px;line-height:1.6;color:var(--text);font-weight:500">
            <strong>修正理由:</strong> ${esc(e.reason||e.intent||'(理由未入力)')}
          </div>
          ${e.direction_intent?`<div class="explicit-intent-box"><span class="explicit-intent-badge">コマの演出意図 (panel.direction_note)</span><div class="explicit-intent-item">${esc(e.direction_intent)}</div></div>`:''}
          ${e.changed_paths?.length?`<div class="intent-changed-paths"><span class="muted">変更パス:</span> ${e.changed_paths.map(p=>`<code>${esc(p)}</code>`).join(' ')}</div>`:''}
          ${dialogueNotes.length?`<div class="explicit-intent-box"><span class="explicit-intent-badge">人間が明示した演出意図 (direction_note)</span>${dialogueNotes.map(n=>`<div class="explicit-intent-item"><b>${esc(n.speaker||n.dialogue_id||'セリフ')}:</b> ${esc(n.note)}</div>`).join('')}</div>`:''}
          ${e.diffs?.length?`<div class="intent-diff-list">${e.diffs.map(d=>`<div class="intent-diff-item"><b>${esc(d.label)}:</b> ${esc(d.summary)}</div>`).join('')}</div>`:''}
        </div>`;}).join('')}
      </div>
      <div class="modal-actions"><button class="primary" data-close>閉じる</button></div>
    </div>`;
    modal(html);
  }catch(err){toast(err.message,true);}
}
async function commitModal(after){
  if(workingOperation||state.job.running)return;
  if(hasWorkingConflict()){toast('作業保存の競合を確認してください',true);return;}
  try{validateMaster(draft);}catch(error){toast(error.message,true);return;}
  const reviewedMaster=stableJSON(draft),reviewedBase=workingBase;
  const rawDiff=changes(state.master,draft);
  const semantic=analyzeSemanticDiff(state.master,draft);
  const vState=voiceController.getState();
  const revBefore=state.head?.number??0;
  const revAfter=revBefore+1;
  const changedPanelIds=new Set(semantic.panels.map(p=>p.panelId));
  const unchangedPanelsWithReason=Object.entries(panelReasons)
    .filter(([pid,entry])=>entry?.text?.trim()&&!changedPanelIds.has(pid))
    .map(([pid])=>pid);
  const title=advanced()?'作品データをコミット（編集意図の記録）':'保存ポイントを作る（編集メモ）';
  const defaultMsg=semantic.panels[0]?.categories?.length
    ? `${semantic.panels[0].categories.join('・')}を修正`
    : (rawDiff[0]?.path.includes('dialogue')?'台詞を修正':rawDiff[0]?.path.includes('layout')?'コマの配置を調整':'演出・作品を更新');

  const panelsHTML=semantic.panels.length>0 ? `
    <div class="intent-panels-list">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-top:6px">
        <span class="eyebrow" style="color:var(--text);font-weight:600">修正箇所と修正理由（Why）の記録 · ${semantic.panels.length}コマ</span>
        <span class="muted" style="font-size:10px">rev ${revBefore} → ${revAfter} · 実際のJSON差分と理由を紐付けます</span>
      </div>
      ${semantic.panels.map(p=>{
        const reasonEntry=getPanelReasonEntry(p.panelId);
        const panelObj=findPanelEntryInDraft(p.panelId)?.panel;
        const panelDirectionIntent=typeof panelObj?.direction_note==='string'?panelObj.direction_note.trim():'';
        return `
        <div class="intent-card" data-panel-card="${esc(p.panelId)}">
          <div class="intent-card-head">
            <div class="intent-card-title">
              <span>Page ${p.pageIndex+1} · コマ ${p.panelSlot}</span>
              <span class="mono muted">(${esc(p.panelId)}${p.characterName?` · ${esc(p.characterName)}`:''})</span>
            </div>
            <div class="intent-card-badges">
              ${p.categories.map(c=>`<span class="intent-badge ${esc(p.suggestedSkill)}">${esc(c)}</span>`).join('')}
            </div>
          </div>

          <div class="intent-diff-list">
            ${p.diffs.slice(0,6).map(d=>`<div class="intent-diff-item"><b>${esc(d.label)}:</b> ${esc(d.summary)}</div>`).join('')}
            ${p.diffs.length>6?`<div class="intent-diff-item muted">…他 ${p.diffs.length-6} 件の変更</div>`:''}
          </div>
          ${p.changedPaths?.length?`<div class="intent-changed-paths"><span class="muted">changed_paths:</span> ${p.changedPaths.map(cp=>`<code>${esc(cp)}</code>`).join(' ')}</div>`:''}

          ${panelDirectionIntent?`
          <div class="explicit-intent-box">
            <span class="explicit-intent-badge">コマの演出意図（読者に何を感じさせたいか）</span>
            <div class="explicit-intent-item">${esc(panelDirectionIntent)}</div>
          </div>
          `:''}

          ${p.explicitIntents?.filter(item=>item.scope!=='panel').length?`
          <div class="explicit-intent-box">
            <span class="explicit-intent-badge">セリフ演出意図 (direction_note)</span>
            ${p.explicitIntents.filter(item=>item.scope!=='panel').map(note=>`<div class="explicit-intent-item"><b>${esc(note.speakerName)}:</b> ${esc(note.directionNote)}</div>`).join('')}
          </div>
          `:''}

          <label class="field" style="margin:0">
            <span class="field-title" style="font-size:10px;color:var(--muted)">学習先Skill（知見の蓄積先）</span>
            <div class="intent-target-skills">
              ${Object.values(SKILL_CATEGORIES).map(cat=>`
                <label class="skill-radio-label">
                  <input type="radio" name="skill_${esc(p.panelId)}" value="${esc(cat.id)}" ${cat.id===p.suggestedSkill?'checked':''}>
                  <div class="skill-radio-text">
                    <strong>${esc(cat.name)}</strong>
                    <small>${esc(cat.subtitle)}</small>
                  </div>
                </label>
              `).join('')}
            </div>
          </label>

          <div class="field" style="margin:0">
            <div class="field-title" style="font-size:10px;color:var(--muted)">
              <span>修正理由（以前の構図・配置の何が問題だったか）</span>
              <span style="display:inline-flex;align-items:center;gap:6px">
                <span class="voice-source-badge" data-modal-reason-source="${esc(p.panelId)}" data-source="${esc(reasonEntry.source)}">${esc(reasonSourceLabel(reasonEntry.source))}</span>
                ${voiceMicButtonHTML({panelId:p.panelId,panelSlot:p.panelSlot,targetType:'panel_reason',fieldLabel:'修正理由',compact:true,voiceState:vState})}
              </span>
            </div>
            <textarea class="intent-textarea" data-intent-input="${esc(p.panelId)}" placeholder="なぜこのように直しましたか？（例: エミの動作を先に認識させるため、凪を背面構図に変更）">${esc(reasonEntry.text)}</textarea>
          </div>

          <div class="quick-tags-container" data-tags-container="${esc(p.panelId)}">
            <span class="quick-tag-label">クイックタグ:</span>
            ${(PRESET_TAGS[p.suggestedSkill]||PRESET_TAGS.name_layout).map(tag=>`
              <button type="button" class="quick-chip" data-chip-tag="${esc(tag)}" data-target-panel="${esc(p.panelId)}">+ ${esc(tag)}</button>
            `).join('')}
          </div>

          <label class="learning-include-toggle">
            <input type="checkbox" data-learning-include="${esc(p.panelId)}" checked>
            <span>この修正意図を再帰改善ループ（Skill学習候補）として蓄積する</span>
          </label>
        </div>
      `;
      }).join('')}
    </div>
  ` : (advanced()?`<div class="diff-list" style="margin-top:10px">${rawDiff.slice(0,30).map(d=>`<div class="diff-row"><strong>${esc(d.path)}</strong><br><del>− ${esc(JSON.stringify(d.before)??'(なし)')}</del><br><ins>＋ ${esc(JSON.stringify(d.after)??'(削除)')}</ins></div>`).join('')}</div>`:'');

  const unchangedWarnHTML=unchangedPanelsWithReason.length
    ? `<p class="help-text" style="margin:0;color:#9a3412">※ JSON変更がないコマ (${unchangedPanelsWithReason.map(esc).join(', ')}) には架空の差分を作らないため、今回の変更履歴カードには含めていません。</p>`
    : '';

  const contentHTML=`
    <div class="commit-intent-dialog">
      ${modalHeading(title)}
      <div class="learning-banner">
        ${icon('spark')}
        <div>
          <strong>再帰改善ループへの知見フィードバック</strong>
          人間による編集・修正の意図（Why）と演出意図を分離して保存することで、次回以降の制作Skillが向上します。
        </div>
      </div>
      <label class="field" style="margin:0">
        <span class="field-title">${advanced()?'コミットメッセージ':'この保存ポイントの名前'}</span>
        <input class="commit-message" id="commit-message" value="${esc(defaultMsg)}">
      </label>
      <label class="field" style="margin:0">
        <span class="field-title" style="font-size:10px;color:var(--muted)">全体メモ・演出方針（任意）</span>
        <input class="commit-message" id="overall-intent" value="${esc(overallReason)}" placeholder="作品全体に対する演出意図や修正方針があれば記入（任意）">
      </label>
      ${unchangedWarnHTML}
      ${panelsHTML}
      <p class="inline-error" id="commit-error" role="alert" style="margin:8px 0 0;display:none"></p>
      <div class="modal-actions" style="margin-top:10px">
        <button data-close>キャンセル</button>
        <button class="primary" id="save-commit">${icon('commit')} ${advanced()?'コミットして知見を蓄積':'保存して知見を記録'}${after?(advanced()?'してビルド':'して反映'):''}</button>
      </div>
    </div>
  `;

  const dialog=modal(contentHTML);
  dialog.querySelector('#overall-intent').oninput=event=>{
    overallReason=event.target.value;
    updateDraft({renderPreview:false,coalesceKey:'overall-reason'});
  };

  dialog.onclick=event=>{
    const voiceBtn=event.target.closest('[data-voice-action]');
    if(voiceBtn&&!voiceBtn.disabled){
      event.preventDefault();
      handleVoiceButtonClick(voiceBtn);
    }
  };

  dialog.querySelectorAll('[data-intent-input]').forEach(textarea=>{
    textarea.addEventListener('input',()=>{
      const pid=textarea.dataset.intentInput;
      const updated=setPanelReasonEntry(pid,textarea.value,'manual');
      const badge=dialog.querySelector(`[data-modal-reason-source="${CSS.escape(pid)}"]`);
      if(badge){
        badge.textContent=reasonSourceLabel(updated.source);
        badge.dataset.source=updated.source;
      }
      syncPanelMemoFieldsDOM(pid,'panel_reason','');
      updateDraft({renderPreview:false,coalesceKey:`panel-reason:${pid}`});
    });
  });

  dialog.querySelectorAll('.quick-chip').forEach(chip=>{
    chip.onclick=(e)=>{
      e.preventDefault();
      const tag=chip.dataset.chipTag;
      const targetPanel=chip.dataset.targetPanel;
      const textarea=dialog.querySelector(`[data-intent-input="${targetPanel}"]`);
      if(textarea){
        const prefix=textarea.value.trim()?`${textarea.value.trim()} `:'' ;
        textarea.value=`${prefix}[${tag}] `;
        textarea.dispatchEvent(new Event('input',{bubbles:true}));
        textarea.focus();
      }
    };
  });

  semantic.panels.forEach(p=>{
    dialog.querySelectorAll(`input[name="skill_${p.panelId}"]`).forEach(radio=>{
      radio.onchange=()=>{
        const selectedSkill=radio.value;
        const container=dialog.querySelector(`[data-tags-container="${p.panelId}"]`);
        if(container&&PRESET_TAGS[selectedSkill]){
          container.innerHTML=`<span class="quick-tag-label">クイックタグ:</span>`+PRESET_TAGS[selectedSkill].map(tag=>`
            <button type="button" class="quick-chip" data-chip-tag="${esc(tag)}" data-target-panel="${esc(p.panelId)}">+ ${esc(tag)}</button>
          `).join('');
          container.querySelectorAll('.quick-chip').forEach(newChip=>{
            newChip.onclick=(e)=>{
              e.preventDefault();
              const tag=newChip.dataset.chipTag;
              const textarea=dialog.querySelector(`[data-intent-input="${p.panelId}"]`);
              if(textarea){
                const prefix=textarea.value.trim()?`${textarea.value.trim()} `:'' ;
                textarea.value=`${prefix}[${tag}] `;
                textarea.dispatchEvent(new Event('input',{bubbles:true}));
                textarea.focus();
              }
            };
          });
        }
      };
    });
  });

  $('#save-commit').onclick=async()=>{
    if(workingOperation)return;
    const button=$('#save-commit');
    const errorEl=$('#commit-error');
    if(errorEl){errorEl.textContent='';errorEl.style.display='none';}
    button.disabled=true;
    workingOperation='commit';
    updateWorkingStatus();
    try {
      if(reviewedMaster!==stableJSON(draft)||!sameDraftBase(reviewedBase,workingBase)){
        dialog.close();
        toast('作品データが変わりました。差分を開き直してください。',true);
        return;
      }
      const snapshot=structuredClone(workingSnapshot());
      const overallIntent=snapshot.overall_reason.trim();
      const edits=semantic.panels.map(p=>{
        const card=dialog.querySelector(`[data-panel-card="${p.panelId}"]`);
        const skill=card?.querySelector(`input[name="skill_${p.panelId}"]:checked`)?.value||p.suggestedSkill;
        const reasonInputVal=card?.querySelector(`[data-intent-input="${p.panelId}"]`)?.value?.trim()||'';
        const reasonMeta=getPanelReasonEntry(p.panelId);
        const reasonText=reasonInputVal||reasonMeta.text.trim();
        const reasonSource=reasonText?(reasonMeta.source!=='none'?reasonMeta.source:'manual'):(overallIntent?'manual':'none');
        const panelObj=findPanelEntryInDraft(p.panelId)?.panel;
        const directionIntent=typeof panelObj?.direction_note==='string'?panelObj.direction_note.trim():'';
        const include=card?.querySelector(`[data-learning-include="${p.panelId}"]`)?.checked!==false;
        const intent=reasonText||(overallIntent?`[全体] ${overallIntent}`:'');
        const tagsMatches=(intent.match(/\[([^\]]+)\]/g)||[]).map(t=>t.slice(1,-1));
        return {
          panel_id:p.panelId,
          page_index:p.pageIndex,
          page_id:p.pageId,
          character:p.characterName,
          category:p.categories.join('・')||'編集',
          target_skill:skill,
          intent,
          reason:reasonText||(overallIntent?`[全体] ${overallIntent}`:''),
          reason_source:reasonSource,
          direction_intent:directionIntent,
          revision_before:revBefore,
          revision_after:revAfter,
          changed_paths:p.changedPaths??p.diffs.map(d=>d.path).filter(Boolean),
          tags:tagsMatches,
          include_in_learning:include,
          diffs:p.diffs.map(d=>({label:d.label,summary:d.summary,path:d.path,field:d.field,origin:d.origin,inferred:d.inferred})),
          explicit_direction_notes:(p.explicitIntents??[]).map(item=>({
            scope:item.scope??(item.dialogueId?'dialogue':'panel'),
            dialogue_id:item.dialogueId??null,
            speaker:item.speakerName??'',
            note:item.directionNote,
            origin:'human_explicit',
            inferred:false
          })),
          inferred_classification:p.inferredClassification?{
            origin:'inferred_from_diff',
            inferred:true,
            suggested_skill:p.inferredClassification.suggestedSkill,
            preset_tags:p.inferredClassification.quickTags
          }:null,
          backend:state.settings?.mode??null
        };
      });

      if(edits.length===0&&overallIntent){
        edits.push({
          panel_id:null,
          category:'全体設定',
          target_skill:'name_layout',
          intent:overallIntent,
          reason:overallIntent,
          reason_source:'manual',
          revision_before:revBefore,
          revision_after:revAfter,
          changed_paths:semantic.globalDiffs.map(d=>d.path).filter(Boolean),
          include_in_learning:true,
          diffs:semantic.globalDiffs.map(d=>({label:d.label,summary:d.summary,path:d.path}))
        });
      }

      const message=dialog.querySelector('#commit-message').value;
      await persistWorkingDraft(snapshot);
      const activePending=pendingApproval();
      const next=activePending
        ? await api('/api/approval/approve',{
            approval_id:activePending.approval_id,
            expected_version:workingVersion,
            actor:'studio',
            allow_edited_draft:true,
            message,
            edits,
          })
        : await api('/api/commit',{
            master:snapshot.master,
            message,
            edits,
            working_draft:{...reviewedBase,version:workingVersion}
          });
      const localChanged=draftSignature(workingSnapshot())!==draftSignature(snapshot);
      if(next.draft_cleared&&!localChanged)setState(next);
      else{
        setState(next,true);
        if(next.draft_cleared){
          workingVersion=null;
          workingBase=next.source_base;
          savedSignature=draftSignature({master:next.master,panel_reasons:{},overall_reason:''});
        }
      }
      dialog.close();
      render();
      const learningCount=edits.filter(e=>e.include_in_learning&&(e.intent||e.reason||e.tags?.length)).length;
      toast(!next.draft_cleared?'確定結果を確認してください。作業保存を保持しています。':advanced()
        ? `コミット完了 (${state.head.id.slice(0,7)}) · ${edits.length}コマの編集意図を記録${learningCount?`（Skill候補: ${learningCount}件）`:''}`
        : `保存ポイントを作成しました · ${edits.length}コマの意図を記録`);
      if(after&&next.draft_cleared){
        try{await after();}catch(error){toast(error.message,true);}
      }
    }catch(error){
      if(errorEl){errorEl.textContent=error.message;errorEl.style.display='block';errorEl.scrollIntoView({block:'nearest'});}
      await reportWorkingFailure(error);
      button.disabled=false;
    }finally{
      workingOperation=null;
      updateWorkingStatus();
    }
  };
}
async function build(options={}) {
  if(workingOperation)return;
  if(changed())return commitModal(()=>buildCommitted(options));
  return buildCommitted(options);
}
async function buildCommitted(options) {
  await api('/api/build',options);state.job={running:true,events:[]};render();toast(advanced()?(options.from?`${LABELS[options.from]}から再ビルドしています`:'変更のある工程をビルドしています'):'変更を作品へ反映しています');startPolling();
}
async function restoreModal(id){
  if(workingOperation)return;
  if(hasUnsavedWork()){toast('履歴を復元する前に作業を保存してください。',true);return;}
  const target=await api('/api/revision?id='+id);
  const diff=changes(state.master,target);
  const dialog=modal(`${modalHeading('リビジョンを復元')}<p class="help-text">${diff.length}箇所をrevision ${esc(id.slice(0,7))}の内容へ戻し、新しいコミットを作成します。${workingVersion?'作業保存は別に保持します。':''}</p>
    <div class="diff-list">${diff.slice(0,30).map(d=>`<div class="diff-row">${esc(d.path)}</div>`).join('')}</div>
    <div class="modal-actions"><button data-close>キャンセル</button><button class="primary" id="do-restore">復元をコミット</button></div>`);
  $('#do-restore').onclick=async event=>{
    if(workingOperation||hasUnsavedWork()){toast('履歴を復元する前に作業を保存してください。',true);return;}
    event.currentTarget.disabled=true;
    workingOperation='restore';
    try{
      const next=await api('/api/restore',{id});
      setState(next,Boolean(workingVersion)||hasUnsavedWork());
      dialog.close();render();toast('復元をコミットしました');
    }catch(error){
      await reportWorkingFailure(error);
      const button=$('#do-restore');if(button)button.disabled=false;
    }finally{
      workingOperation=null;
      updateWorkingStatus();
    }
  };
}
function startPolling(){clearInterval(pollTimer);pollTimer=setInterval(async()=>{if(pollBusy)return;pollBusy=true;try{const previous=state;const next=await api('/api/state');if(previous!==state)return;const wasRunning=state.job.running;setState(next,sameDraftBase(workingBase,next.source_base)||Boolean(workingVersion)||hasUnsavedWork()||Boolean(workingOperation));const strip=$('.build-strip');if(strip)strip.outerHTML=buildStrip();if($('#build-menu-status'))refreshBuildMenu();if($('#build-log-panel')&&next.job.running)loadBuildLogs(buildLogTarget);if(!next.job.running){clearInterval(pollTimer);render();if($('#build-log-panel'))loadBuildLogs(buildLogTarget);if(wasRunning){const operation=next.job.operation??'rebuild',label=OPERATION_LABELS[operation]??operation;toast(next.job.error?`${label} 失敗: ${next.job.error}`:advanced()?`${label} 完了 · exit ${next.job.exit_code??'—'} · ${next.job.output??'build'}${next.plan?.dirty_count?' · 未処理の変更あり':''}`:'変更を反映しました',Boolean(next.job.error));}}}catch(error){toast(error.message,true);clearInterval(pollTimer);}finally{pollBusy=false;}},900);}
async function connectionSettingsModal(){const dialog=modal(`${modalHeading('ビルドの接続設定')}<p class="help-text">サンプルモードはGPU不要。ComfyUIモードでは生成・線処理・SAMを別ワークフローへ接続します。PlannerはOpenAI互換のllama.cpp / SGLangに対応。</p><div class="field-row"><button class="small" id="load-local">8188用の設定を読み込む</button><button class="small" id="test-connection">接続を確認</button></div><p id="connection-result" class="help-text"></p><textarea class="settings-code" id="settings-json" spellcheck="false" aria-label="ビルド設定JSON">${esc(JSON.stringify(state.settings,null,2))}</textarea><div class="modal-actions"><button data-close>キャンセル</button><button class="primary" id="save-settings">設定を保存</button></div>`);
  $('#load-local').onclick=async()=>{try{$('#settings-json').value=JSON.stringify(await api('/api/local-config'),null,2);$('#connection-result').textContent='ローカル用の生成・線・SAMワークフローを読み込みました。';}catch(error){toast(error.message,true);}};
  $('#test-connection').onclick=async()=>{try{const config=JSON.parse($('#settings-json').value),r=await api('/api/connection',{comfy_url:config.comfy_url});$('#connection-result').textContent=`接続済み · ${r.node_count}ノード · ${[...r.sam,...r.line].join(' / ')}`;}catch(error){$('#connection-result').textContent='接続エラー: '+error.message;}};
  $('#save-settings').onclick=async()=>{try{const next=await api('/api/settings',JSON.parse($('#settings-json').value));setState(next,true);dialog.close();render();toast('接続設定を保存しました');}catch(error){toast(error.message,true);}};
}
async function getFilesFromDataTransfer(dataTransfer){
  const files=[];const items=dataTransfer?.items;
  if(!items||!items.length)return Array.from(dataTransfer?.files??[]);
  async function traverse(entry){
    if(entry.isFile){
      try{const file=await new Promise((resolve,reject)=>entry.file(resolve,reject));files.push(file);}catch{}
    }else if(entry.isDirectory){
      const reader=entry.createReader();
      const readBatch=async()=>{
        let batch=[];
        try{batch=await new Promise((resolve,reject)=>reader.readEntries(resolve,reject));}catch{return;}
        if(batch.length>0){for(const child of batch)await traverse(child);await readBatch();}
      };
      await readBatch();
    }
  }
  const promises=[];
  for(let i=0;i<items.length;i++){
    const item=items[i];
    if(item.kind&&item.kind!=='file')continue;
    if(item.webkitGetAsEntry){const entry=item.webkitGetAsEntry();if(entry){promises.push(traverse(entry));continue;}}
    const file=item.getAsFile();if(file)files.push(file);
  }
  await Promise.allSettled(promises);
  if(!files.length&&dataTransfer?.files?.length)return Array.from(dataTransfer.files);
  return files;
}
function setBatchStatus(message,isError=false){
  const statusEl=$('#batch-status');
  if(!statusEl)return;
  statusEl.textContent=message;
  statusEl.className=isError?'inline-error':'help-text';
}
async function processBatchFiles(fileList){
  const files=Array.from(fileList??[]);if(!files.length)return;
  const plan=planBatchAssetMatches(files,draft);
  const matchCandidates=plan.matches;
  if(!matchCandidates.length){
    setBatchStatus(plan.errorMessage,true);
    toast(plan.errorMessage,true);
    return;
  }
  setBatchStatus('');
  const progressBox=$('#batch-progress'),progressBar=$('#batch-progress-bar'),progressText=$('#batch-progress-text');
  const btnFolder=$('#btn-batch-folder'),btnFiles=$('#btn-batch-files');
  if(btnFolder)btnFolder.disabled=true;
  if(btnFiles)btnFiles.disabled=true;
  if(progressBox)progressBox.style.display='block';
  let successCount=0;const errors=[];
  try{
    for(let i=0;i<matchCandidates.length;i++){
      const {file,targetName,panel}=matchCandidates[i];
      if(progressText)progressText.textContent=`変換・取り込み中: ${file.name} (${i+1}/${matchCandidates.length})`;
      if(progressBar)progressBar.style.width=`${Math.round(((i+1)/matchCandidates.length)*100)}%`;
      try{
        const normalized=await imageAsPNG(file,true);
        const response=await fetch(`/api/asset?role=background&name=${encodeURIComponent(targetName)}`,{method:'POST',headers:{'Content-Type':'image/png'},body:normalized.body});
        const asset=await response.json();
        if(!response.ok)throw new Error(asset.error??'アップロード失敗');
        panel.background={type:'image',file:asset.file,composite:true};
        panel.effects=[];
        successCount++;
      }catch(err){errors.push(`${file.name}: ${err.message}`);}
    }
    render();
    const dialog=$('#modal');if(dialog?.open)dialog.close();
    if(errors.length)toast(`${successCount}コマを取り込みましたが、${errors.length}件のエラーがありました`,true);
    else toast(`${successCount}コマの完成画像を一括取り込みしました`);
  }finally{
    if(btnFolder)btnFolder.disabled=false;
    if(btnFiles)btnFiles.disabled=false;
  }
}
function batchImportModal(){
  const dialog=modal(`${modalHeading('画像の一括取り込み')}<p class="help-text" style="margin-bottom:12px">フォルダまたは複数の画像ファイルを選択してください。<br>ファイル名（例: <code>p001_01.jpg</code> / <code>ep01_p001_01.jpg</code>）と一致するコマIDに完成コマ（背景込み画像）として自動で流し込みます。<br><small class="muted">※ <code>_clean_bg</code> や <code>_mask</code> などの派生素材は自動で除外されます。</small></p><div class="batch-drop-zone" id="batch-drop-zone"><div class="batch-drop-icon">${icon('layers')}</div><strong>画像フォルダやファイルをここにドロップ</strong><p class="help-text" style="margin:6px 0 14px">または下のボタンから選択</p><div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap"><button type="button" class="primary" id="btn-batch-folder">${icon('upload')} フォルダを選択</button><button type="button" class="secondary" id="btn-batch-files">${icon('upload')} 複数ファイルを選択</button></div></div><div id="batch-progress" style="display:none;margin-top:16px"><div class="progress-bar-container"><div class="progress-bar-fill" id="batch-progress-bar" style="width:0%"></div></div><div id="batch-progress-text" class="help-text" style="text-align:center;margin-top:8px">処理中...</div></div><div id="batch-status" class="help-text" style="margin-top:10px" role="status" aria-live="polite"></div><div class="modal-actions" style="margin-top:20px"><button data-close>キャンセル</button></div>`);
  const dropZone=$('#batch-drop-zone'),btnFolder=$('#btn-batch-folder'),btnFiles=$('#btn-batch-files'),inputFolder=$('#batch-import-folder'),inputFiles=$('#batch-import-files');
  if(btnFolder&&inputFolder)btnFolder.onclick=()=>inputFolder.click();
  if(btnFiles&&inputFiles)btnFiles.onclick=()=>inputFiles.click();
  const handleDrop=async e=>{
    e.preventDefault();e.stopPropagation();
    dropZone?.classList.remove('dragover');
    try{
      const files=await getFilesFromDataTransfer(e.dataTransfer);
      if(!files.length){
        const msg='ドロップされた画像ファイルを取得できませんでした。「フォルダを選択」または「複数ファイルを選択」をお試しください。';
        setBatchStatus(msg,true);toast(msg,true);return;
      }
      await processBatchFiles(files);
    }catch(err){
      const msg='ドロップファイルの読み込み失敗: '+err.message;
      setBatchStatus(msg,true);toast(msg,true);
    }
  };
  if(dropZone){
    let dragDepth=0;
    dropZone.addEventListener('dragenter',e=>{e.preventDefault();e.stopPropagation();dragDepth++;dropZone.classList.add('dragover');});
    dropZone.addEventListener('dragover',e=>{e.preventDefault();e.stopPropagation();dropZone.classList.add('dragover');});
    dropZone.addEventListener('dragleave',e=>{e.preventDefault();e.stopPropagation();dragDepth=Math.max(0,dragDepth-1);if(!dragDepth||!dropZone.contains(e.relatedTarget))dropZone.classList.remove('dragover');});
    dropZone.addEventListener('drop',e=>{dragDepth=0;handleDrop(e);});
  }
  dialog.ondragover=e=>{e.preventDefault();dropZone?.classList.add('dragover');};
  dialog.ondrop=handleDrop;
}
function triggerDownloadBlob(blob,filename){
  const url=URL.createObjectURL(blob);
  const a=document.createElement('a');
  a.href=url;a.download=filename;
  document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),4000);
}
function safeExportBasename(title){
  return String(title||'manga').replace(/[\\/:*?"<>|\s]+/g,'_').replace(/^_+|_+$/g,'').slice(0,48)||'manga';
}
function exportImagesModal(){
  const W=Number(draft.page_size?.width)||800,H=Number(draft.page_size?.height)||1100;
  const pageIdx=draft.pages.indexOf(currentPage())+1;
  const langs=[['ja','日本語'],...Object.keys(draft.locales??{}).map(id=>[id,id==='en'?'English':id])];
  const dialog=modal(`${modalHeading('ページ画像の書き出し（レビュー・Kindle用）')}
    <p class="help-text" style="margin-bottom:14px">Webで見たままの組版（背景・人物・効果線・吹き出し・縦書きセリフ・ルビ・効果音）を1枚の完成画像（PNG）としてレンダリングします。<br>スクロールキャプチャ拡張機能を使わずに赤入れレビュー用の縦長画像を作ったり、Kindle Unlimited（KDP）入稿用の連番ページ画像を一括出力できます。</p>
    <div class="field-row" style="margin-bottom:16px">
      <label class="field" style="margin:0"><span class="field-title">出力解像度</span>
        <select id="img-export-scale">
          <option value="2" selected>高画質 2x (${W*2} × ${H*2} px · Kindle / 入稿推奨)</option>
          <option value="1">標準 1x (${W} × ${H} px · 軽量レビュー用)</option>
        </select>
      </label>
      <label class="field" style="margin:0"><span class="field-title">セリフ言語</span>
        <select id="img-export-locale">${options(langs,locale)}</select>
      </label>
    </div>
    <div class="stack-buttons" style="gap:10px">
      <button type="button" class="primary" id="btn-export-strip" style="padding:12px 16px;justify-content:space-between">
        <span>${icon('download')} <strong>全ページ縦連結PNGを保存</strong>（レビュー・赤入れ描き込み用 1枚画像）</span>
        <span class="mono" style="font-size:11px;opacity:.9">全${draft.pages.length}ページ連結</span>
      </button>
      <button type="button" id="btn-export-pages-zip" style="padding:12px 16px;justify-content:space-between">
        <span>${icon('download')} <strong>全ページ連番PNGをZIPで保存</strong>（Kindle Unlimited / KDP入稿用）</span>
        <span class="mono" style="font-size:11px;color:var(--muted)">page_001.png 〜 page_${String(draft.pages.length).padStart(3,'0')}.png</span>
      </button>
      <button type="button" id="btn-export-current-page" style="padding:11px 16px;justify-content:space-between">
        <span>${icon('file')} <strong>現在のページ（Page ${String(pageIdx).padStart(2,'0')}）だけPNGで保存</strong></span>
        <span class="mono" style="font-size:11px;color:var(--muted)">page_${String(pageIdx).padStart(3,'0')}.png</span>
      </button>
    </div>
    <div id="img-export-status" class="help-text" style="margin-top:12px;text-align:center" role="status" aria-live="polite"></div>
    <div class="modal-actions"><button type="button" data-close>閉じる</button></div>`);

  const setBusy=(busyState,msg='')=>{
    ['#btn-export-strip','#btn-export-pages-zip','#btn-export-current-page'].forEach(sel=>{
      const btn=dialog.querySelector(sel);if(btn)btn.disabled=busyState;
    });
    const st=dialog.querySelector('#img-export-status');
    if(st)st.textContent=msg;
  };
  const getOpts=()=>({
    scale:Number(dialog.querySelector('#img-export-scale')?.value)||2,
    locale:dialog.querySelector('#img-export-locale')?.value||'ja'
  });

  dialog.querySelector('#btn-export-strip').onclick=async()=>{
    const opts=getOpts(),base=safeExportBasename(draft.title);
    setBusy(true,`全${draft.pages.length}ページを縦連結レンダリングしています…`);
    try{
      const canvas=await renderVerticalStripToCanvas(draft,state.manifest,opts);
      const blob=await canvasToBlob(canvas,'image/png');
      triggerDownloadBlob(blob,`${base}_strip_${opts.locale}.png`);
      setBusy(false,`縦連結PNG（${canvas.width}×${canvas.height}px）を保存しました。`);
      toast('全ページ縦連結PNGを保存しました');
    }catch(error){
      setBusy(false,'エラー: '+error.message);
      toast(error.message,true);
    }
  };

  dialog.querySelector('#btn-export-pages-zip').onclick=async()=>{
    const opts=getOpts(),base=safeExportBasename(draft.title);
    setBusy(true,`全${draft.pages.length}ページの連番PNGを生成しています…`);
    try{
      const files={};
      for(let i=0;i<draft.pages.length;i++){
        setBusy(true,`レンダリング中: Page ${i+1} / ${draft.pages.length}…`);
        const canvas=await renderPageToCanvas(draft,draft.pages[i],state.manifest,opts);
        const blob=await canvasToBlob(canvas,'image/png');
        files[`page_${String(i+1).padStart(3,'0')}.png`]=new Uint8Array(await blob.arrayBuffer());
      }
      const zipBytes=buildStoredZip(files);
      triggerDownloadBlob(new Blob([zipBytes],{type:'application/zip'}),`${base}_pages_${opts.locale}.zip`);
      setBusy(false,`全${draft.pages.length}ページの連番PNG（ZIP）を保存しました。`);
      toast(`全${draft.pages.length}ページの連番PNGをZIPで保存しました`);
    }catch(error){
      setBusy(false,'エラー: '+error.message);
      toast(error.message,true);
    }
  };

  dialog.querySelector('#btn-export-current-page').onclick=async()=>{
    const opts=getOpts(),base=safeExportBasename(draft.title);
    setBusy(true,`Page ${String(pageIdx).padStart(2,'0')} をレンダリングしています…`);
    try{
      const canvas=await renderPageToCanvas(draft,currentPage(),state.manifest,opts);
      const blob=await canvasToBlob(canvas,'image/png');
      triggerDownloadBlob(blob,`${base}_page_${String(pageIdx).padStart(3,'0')}.png`);
      setBusy(false,`Page ${String(pageIdx).padStart(2,'0')}（${canvas.width}×${canvas.height}px）を保存しました。`);
      toast(`Page ${String(pageIdx).padStart(2,'0')} のPNGを保存しました`);
    }catch(error){
      setBusy(false,'エラー: '+error.message);
      toast(error.message,true);
    }
  };
}
const panelLeaf=panel=>({t:'leaf',panel_id:panel.id});

function removePanelFromTree(node,panelId){
  if(node.t==='leaf')return node.panel_id===panelId?null:node;
  if(node.t==='split'){
    const left=removePanelFromTree(node.c[0],panelId);
    const right=removePanelFromTree(node.c[1],panelId);
    if(!left&&!right)return null;
    if(!left)return right;
    if(!right)return left;
    return {...node,c:[left,right]};
  }
  return node;
}

function pageLayoutLabel(page){
  if(page?.composition){
    const presetId=detectCompositionPreset(page);
    return presetId?COMPOSITION_PRESETS[presetId].label:'ガッターライン（カスタム）';
  }
  return LAYOUTS[page?.layout_id]?.name??'カスタム';
}

function pageTemplatePickerHTML(page){
  const activePreset=detectCompositionPreset(page);
  const isCustomComposition=Boolean(page.composition&&!activePreset);
  const currentVal=activePreset?`preset:${activePreset}`:(isCustomComposition?'composition_custom':`layout:${page.layout_id}`);
  const presetOptions=Object.entries(COMPOSITION_PRESETS).map(([id,p])=>`<option value="preset:${esc(id)}" ${currentVal===`preset:${id}`?'selected':''}>[${p.count}コマ] ${esc(p.label)}</option>`).join('');
  const legacyOptions=Object.entries(LAYOUTS).filter(([id,s])=>id==='custom'||s.slots.length===page.panels.length).map(([id,s])=>`<option value="layout:${esc(id)}" ${currentVal===`layout:${id}`?'selected':''}>${esc(s.name)}</option>`).join('');
  const desc=activePreset?COMPOSITION_PRESETS[activePreset].description:(isCustomComposition?'手動で調整したガッターライン構成です。':'固定レイアウト（矩形）またはガッターライン定型テンプレートを選択できます。');
  return `<label class="field"><span class="field-title">テンプレート</span><select id="page-template-select">${isCustomComposition?'<option value="composition_custom" selected>ガッターライン（カスタム）</option>':''}<optgroup label="コマ割りテンプレート（ガッターライン）">${presetOptions}</optgroup><optgroup label="固定レイアウト（従来）">${legacyOptions}</optgroup></select></label><p class="help-text">${esc(desc)}</p>`;
}

function panelHasTemplateContent(panel){
  if(!panel)return false;
  return Boolean(
    panel.direction?.trim()||
    panel.direction_note?.trim()||
    (panel.dialogue?.length??0)>0||
    (panel.sfx?.length??0)>0||
    panel.background?.file||
    panel.asset?.file||
    (panel.layers?.some(layer=>layer.asset))
  );
}

function commitPageTemplateUpdate(page,nextPage,removedPanels=[]){
  const pages=draft.pages.map(item=>item===page?nextPage:item);
  validateMaster({...draft,pages});
  draft.pages=pages;
  for(const removed of removedPanels){
    for(const item of [...(removed.dialogue??[]),...(removed.sfx??[])]){
      for(const map of Object.values(draft.locales??{}))delete map[item.id];
    }
  }
  if(!nextPage.panels.some(p=>p.id===selected)){
    selected=nextPage.panels[0].id;
    activeItem={type:'panel',id:selected,panelId:selected};
    quickInspectorVisible=false;
  }
  updateDraft();
  render();
}

function applyPageTemplateSelection(value){
  if(!value||value==='composition_custom')return;
  const page=currentPage();
  if(value.startsWith('preset:')){
    const presetId=value.slice('preset:'.length);
    const {page:nextPage,removedPanels}=applyCompositionPreset(page,presetId,src=>blankPanel(src??currentPanel()));
    const nonEmptyRemoved=removedPanels.filter(panelHasTemplateContent);
    if(nonEmptyRemoved.length>0){
      const dialog=modal(`${modalHeading('テンプレートを変更')}<p>「${esc(COMPOSITION_PRESETS[presetId].label)}」は${COMPOSITION_PRESETS[presetId].count}コマ構成です。末尾の${removedPanels.length}コマ（台詞・画像・メモ等を含むコマあり）が削除されますがよろしいですか？</p>
        <div class="modal-actions"><button data-close id="cancel-template-change">キャンセル</button><button id="confirm-template-change">変更する</button></div>`);
      dialog.querySelector('#cancel-template-change').onclick=()=>{dialog.close();render();};
      dialog.oncancel=()=>{render();};
      dialog.querySelector('#confirm-template-change').onclick=()=>{
        try{commitPageTemplateUpdate(page,nextPage,removedPanels);dialog.close();toast(`テンプレート「${COMPOSITION_PRESETS[presetId].label}」を適用しました`);}
        catch(err){dialog.close();render();toast(err.message,true);}
      };
      return;
    }
    commitPageTemplateUpdate(page,nextPage,removedPanels);
    toast(`テンプレート「${COMPOSITION_PRESETS[presetId].label}」を適用しました`);
    return;
  }
  if(value.startsWith('layout:')){
    const nextLayoutId=value.slice('layout:'.length);
    const nextPage={...page,layout_id:nextLayoutId};
    delete nextPage.composition;
    if(nextLayoutId==='custom'){
      const missingRect=nextPage.panels.some(p=>!p.layout?.rect);
      if(missingRect)customSlots(nextPage);
    }
    commitPageTemplateUpdate(page,nextPage,[]);
    toast(`固定レイアウト「${LAYOUTS[nextLayoutId]?.name??nextLayoutId}」へ切り替えました`);
  }
}

function splitControls(){
  const page=currentPage();
  const splitDisabled=(!page.composition&&page.panels.length!==1)||page.panels.length>=20;
  const deleteDisabled=page.panels.length<=1;
  return `<div class="section-label">選択コマの分割・削除</div>
    <div class="field-row">
      <button class="small" data-action="split-panel-horizontal" ${splitDisabled?'disabled':''}>上下に分割</button>
      <button class="small" data-action="split-panel-vertical" ${splitDisabled?'disabled':''}>左右に分割</button>
    </div>
    <button class="small quiet" data-action="delete-panel" ${deleteDisabled?'disabled':''} style="margin-top:6px;width:100%">${icon('trash')} 選択中のコマを削除</button>
    <p class="help-text">${!page.composition&&page.panels.length!==1?'新しいページを追加すると、1コマから分割を始められます。':'分割を間違えた時は「選択中のコマを削除」で戻せます。'}</p>`;
}

function deleteCurrentPanel(){
  const page=currentPage();
  if(page.panels.length<=1){toast('これ以上コマを削除できません（最低1コマ必要です）',true);return;}
  const removed=currentPanel();
  const nextPanels=page.panels.filter(p=>p.id!==removed.id);
  if(page.composition){
    const newTree=removePanelFromTree(page.composition.tree,removed.id);
    if(!newTree){toast('コマの削除に失敗しました',true);return;}
    const nextComposition={...page.composition,tree:newTree};
    const nextPage={
      ...page,
      composition:nextComposition,
      panels:nextPanels.map((panel,index)=>({...panel,layout:{...panel.layout,slot:index+1}}))
    };
    const nextPages=draft.pages.map(item=>item===page?nextPage:item);
    try{validateMaster({...draft,pages:nextPages});}catch(err){toast('コマ削除後の検証に失敗しました: '+err.message,true);return;}
    draft.pages=nextPages;
  }else{
    page.panels=nextPanels;
    customSlots(page);
  }
  for(const item of [...removed.dialogue,...(removed.sfx??[])]){
    for(const map of Object.values(draft.locales??{}))delete map[item.id];
  }
  selected=page.panels[0].id;
  activeItem=null;quickInspectorVisible=false;
  updateDraft();
  toast('選択中のコマを削除しました');
}

function deleteBackgroundAction(){
  const p=currentPanel();
  const wasComposite=p.background?.composite===true;
  delete p.background.file;
  delete p.background.composite;
  if(p.background.type==='image')p.background.type='white';
  if(p.layers){
    const bgLayer=p.layers.find(l=>l.type==='background'||l.id==='background');
    if(bgLayer)delete bgLayer.asset;
  }
  updateDraft();
  render();
  if(quickInspectorVisible)renderQuickInspector(true);
  toast(wasComposite?'完成画像を削除しました':'背景画像を削除しました');
}

function deletePanelAssetAction(){
  const p=currentPanel();
  p.asset={source:'generated',locked:false,file:null};
  if(p.layers){
    const primary=p.layers.find(l=>l.source==='primary'||l.id==='character_primary');
    if(primary){primary.asset=null;primary.asset_locked=false;}
  }
  updateDraft();
  render();
  if(quickInspectorVisible)renderQuickInspector(true);
  toast('人物素材を削除しました');
}

function deleteLayerAssetAction(layerId){
  const p=currentPanel();
  const layer=editableLayers(p).find(item=>item.id===layerId);
  if(layer){
    if(layer.source==='primary'){
      p.asset={source:'generated',locked:false,file:null};
      layer.asset=null;
      layer.asset_locked=false;
    }else{
      layer.asset=null;
      layer.asset_locked=false;
    }
    updateDraft();
    render();
    if(quickInspectorVisible)renderQuickInspector(true);
    toast('人物の素材画像を削除しました');
  }
}

function deleteLayerAction(layerId){
  const p=currentPanel();
  editableLayers(p);
  p.layers=p.layers.filter(layer=>layer.id!==layerId);
  p.motion=(p.motion??[]).filter(motion=>motion.target!==layerId);
  if(activeItem?.type==='character'&&activeItem?.id===layerId){
    activeItem=null;
    quickInspectorVisible=false;
  }
  updateDraft();
  render();
  if(quickInspectorVisible)renderQuickInspector(true);
  toast('人物レイヤーを削除しました');
}

function deleteSfxImageAction(sfxId){
  const p=currentPanel();
  const sfx=(p.sfx??[]).find(item=>item.id===sfxId);
  if(sfx){
    delete sfx.image;
    updateDraft();
    render();
    if(quickInspectorVisible)renderQuickInspector(true);
    toast('効果音の画像を削除しました');
  }
}

function blankPanel(source){
  const panel=newPanel(source,1);
  panel.direction='';
  panel.dialogue=[];
  panel.sfx=[];
  panel.effects='none';
  panel.background={type:'white'};
  delete panel.layers;
  delete panel.references;
  delete panel.layout.rect;
  delete panel.layout.clip;
  delete panel.bleed;
  delete panel.screen_text;
  delete panel.no_figures;
  return panel;
}

function splitLeaf(node,id,split){
  if(node.t==='leaf')return node.panel_id===id?split:node;
  return {...node,c:node.c.map(child=>splitLeaf(child,id,split))};
}

function splitSelectedPanel(dir){
  const page=currentPage();
  if((!page.composition&&page.panels.length!==1)||page.panels.length>=20)return;
  const original=currentPanel();
  const added=blankPanel(original);
  const composition=page.composition??{gutter_px:12,tree:panelLeaf(original)};
  const children=dir==='h'?[original,added]:[added,original];
  const split={t:'split',dir,a:.5,b:.5,c:children.map(panelLeaf)};
  const panels=[...page.panels];
  panels.splice(panels.indexOf(original)+1,0,added);
  const next={
    ...page,
    layout_id:'custom',
    composition:{...composition,tree:splitLeaf(composition.tree,original.id,split)},
    panels:panels.map((panel,index)=>({...panel,layout:{...panel.layout,slot:index+1}}))
  };
  const pages=draft.pages.map(item=>item===page?next:item);
  validateMaster({...draft,pages});
  draft.pages=pages;
  activeItem={type:'panel',id:added.id,panelId:added.id};quickInspectorVisible=false;
  render();
}

function removeSelectedPage(){
  if(draft.pages.length<=1)return;
  const page=currentPage();
  const index=draft.pages.indexOf(page);
  const dialog=modal(`${modalHeading('ページを削除')}<p>Page ${index+1}（${page.panels.length}コマ）を編集中の台本から削除します。</p>
    <div class="modal-actions"><button data-close>キャンセル</button><button id="confirm-delete-page">削除</button></div>`);
  dialog.querySelector('#confirm-delete-page').onclick=()=>{
    draft.pages.splice(index,1);
    for(const panel of page.panels){
      for(const item of [...panel.dialogue,...(panel.sfx??[])]){
        for(const map of Object.values(draft.locales??{}))delete map[item.id];
      }
    }
    const next=draft.pages[Math.min(index,draft.pages.length-1)];
    pageId=next.id;
    selected=next.panels[0].id;
    activeItem=null;quickInspectorVisible=false;
    dialog.close();
    render();
  };
}

function applyStaticEffectPreset(panel,presetValue){
  const effects=effectList(panel).filter(effect=>!['focus','speed','tone'].includes(effect.preset));
  if(presetValue!=='none')effects.unshift({id:'effect_'+crypto.randomUUID().slice(0,8),preset:presetValue,intensity:.5,center:{x:.5,y:.5}});
  panel.effects=effects;
}
function customSlots(page){page.layout_id='custom';page.panels.forEach((p,i)=>{p.layout.slot=i+1;p.layout.rect={x:0,y:i/page.panels.length,w:1,h:1/page.panels.length-.015};});}
function newPanel(source,slot){const p=structuredClone(source),suffix=crypto.randomUUID().slice(0,8);p.id='p_'+suffix;p.layout.slot=slot;p.visual.seed++;p.asset={source:'generated',locked:false,file:null};p.dialogue=p.dialogue.map((d,i)=>({...d,id:'d_'+suffix+'_'+i}));p.sfx=(p.sfx??[]).map((s,i)=>({...s,id:'sfx_'+suffix+'_'+i,image:null}));p.motion=[];return p;}
function bindQuickInspectorEvents(root){
  if(root.dataset.bound)return;
  root.dataset.bound='1';
  root.addEventListener('click',async event=>{
    const button=event.target.closest('button');if(!button||button.disabled)return;
    try{
      if(handleVoiceButtonClick(button))return;
      if(button.dataset.quickNameTextTab){
        const nextTab=button.dataset.quickNameTextTab==='direction'?'direction':'bg_prompt';
        const fromPeek=button.classList.contains('quick-direction-peek');
        quickNameTextTab=nextTab;
        renderQuickInspector(true);
        if(fromPeek){
          requestAnimationFrame(()=>{
            const ta=root.querySelector('[data-quick-panel-direction]');
            ta?.focus();
          });
        }
        return;
      }
      if(refAssetsUI.handleClick(button))return;
      if(button.dataset.action==='cut-dialogue'){cutDialogue(button.dataset.dialogueId,button.dataset.panelId);return;}
      if(button.dataset.action==='copy-dialogue'){copyDialogue(button.dataset.dialogueId,button.dataset.panelId);return;}
      if(button.dataset.action==='close-quick-inspector'){quickInspectorVisible=false;renderQuickInspector();return;}
      if(button.dataset.action==='focus-right-panel'){
        if(activeItem?.type==='dialogue'||activeItem?.type==='sfx')tab='dialogue';
        else if(activeItem?.type==='character')tab='layout';
        else if(activeItem?.type==='background')tab=view==='name'?'direction':'layout';
        else if(activeItem?.type==='effect')tab='motion';
        render();
        $('.app-shell')?.classList.add('inspector-open');
        scrollToActiveCard();
        return;
      }
      if(button.dataset.action==='upload-background'){openAssetPicker('background');return;}
      if(button.dataset.action==='reset-background-transform'){const p=currentPanel();p.background.transform={x:0,y:0,scale:1,flip:false,z:0};render();toast('コマ画像の配置を初期化しました');return;}
      if(button.dataset.quickDialogueDir){
        const d=currentPanel().dialogue.find(item=>item.id===button.dataset.quickDialogueDir);
        if(d){d.direction=button.dataset.dir;updateDraft();render();}
        return;
      }
      if(button.dataset.quickDialogueShape){
        const d=currentPanel().dialogue.find(item=>item.id===button.dataset.quickDialogueShape);
        if(d){applyBalloonShape(d,button.dataset.shape);updateDraft();render();}
        return;
      }
      if(button.dataset.quickTailStyle){
        const p=currentPanel(),d=p.dialogue.find(item=>item.id===button.dataset.quickTailStyle);
        if(d){applyBalloonTailStyle(p,d,button.dataset.tailStyle);updateDraft();render();}
        return;
      }
      if(button.dataset.quickTailAim){
        const p=currentPanel(),d=p.dialogue.find(item=>item.id===button.dataset.quickTailAim);
        if(d){aimBalloonTailToSpeaker(p,d);updateDraft();render();}
        return;
      }
      if(handleTypographyClick(button))return;
      if(handleBackgroundInspectorClick(button))return;
      if(button.dataset.deleteDialogue!==undefined){
        const removed=currentPanel().dialogue.splice(Number(button.dataset.deleteDialogue),1)[0];
        for(const map of Object.values(draft.locales??{}))delete map[removed.id];
        if(activeItem?.type==='dialogue'&&activeItem?.id===removed.id){activeItem=null;quickInspectorVisible=false;}
        render();return;
      }
      if(button.dataset.deleteSfx!==undefined){
        const removed=(currentPanel().sfx??[]).splice(Number(button.dataset.deleteSfx),1)[0];
        for(const map of Object.values(draft.locales??{}))delete map[removed.id];
        if(activeItem?.type==='sfx'&&activeItem?.id===removed.id){activeItem=null;quickInspectorVisible=false;}
        render();return;
      }
      if(button.dataset.uploadSfx){openAssetPicker('sfx',button.dataset.uploadSfx);return;}
      if(button.dataset.uploadLayer){openAssetPicker('character-layer',button.dataset.uploadLayer);return;}
      if(button.dataset.deleteLayerAsset){deleteLayerAssetAction(button.dataset.deleteLayerAsset);return;}
      if(button.dataset.deleteLayer){deleteLayerAction(button.dataset.deleteLayer);return;}
      if(button.dataset.deleteSfxImage){deleteSfxImageAction(button.dataset.deleteSfxImage);return;}
      if(button.dataset.action==='delete-background'){deleteBackgroundAction();return;}
      if(button.dataset.action==='delete-panel-asset'){deletePanelAssetAction();return;}
      if(button.dataset.deleteEffect){
        const effects=effectList();const id=button.dataset.deleteEffect;
        if(id==='legacy')currentPanel().effects=[];else currentPanel().effects=effects.filter(effect=>effect.id!==id);
        if(activeItem?.type==='effect'&&activeItem?.id===id){activeItem=null;quickInspectorVisible=false;}
        render();return;
      }
    }catch(error){toast(error.message,true);}
  });
  root.addEventListener('input',event=>{
    const input=event.target;
    if(handleTypographyInput(input,true))return;
    if(handleBackgroundInspectorInput(input,true))return;
    if(input.dataset.quickDialogueText){
      const p=currentPanel(),d=p.dialogue.find(item=>item.id===input.dataset.quickDialogueText);
      if(d){
        d.text=input.value;updateDraft();
        const idx=p.dialogue.indexOf(d);
        const rightEl=document.querySelector(`.inspector [data-field="dialogue.${idx}.text"]`);
        if(rightEl)rightEl.value=input.value;
        updateActiveCardStyles();
      }
      return;
    }
    if(input.dataset.quickDialogueNote){
      const p=currentPanel(),d=p.dialogue.find(item=>item.id===input.dataset.quickDialogueNote);
      if(d){
        if(input.value==='')delete d.direction_note;
        else d.direction_note=input.value;
        updateDraft({renderPreview:false});
        const idx=p.dialogue.indexOf(d);
        const rightEl=document.querySelector(`.inspector [data-field="dialogue.${idx}.direction_note"]`);
        if(rightEl)rightEl.value=input.value;
        updateActiveCardStyles();
      }
      return;
    }
    if(input.dataset.quickLayerTransform){
      const layer=editableLayers().find(item=>item.id===input.dataset.quickLayerTransform),key=input.dataset.transformKey;
      if(layer){
        layer.transform[key]=input.type==='checkbox'?input.checked:Number(input.value);
        if(key==='z'){
          if(layer.transform.z < 0){
            layer.clip = 'page';
          }else{
            delete layer.clip;
          }
        }
        if(layer.source==='primary'){
          currentPanel().layout[key]=layer.transform[key];
          if(key==='z'){
            currentPanel().layout.z=layer.transform.z;
            if(layer.clip){
              currentPanel().layout.clip = layer.clip;
            }else{
              delete currentPanel().layout.clip;
            }
          }
        }
        if(input.type==='range')input.closest('.quick-field').querySelector('.range-value').textContent=Number(input.value).toFixed(2);
        updateDraft();
        if(key==='z')renderQuickInspector();
        const rightEl=document.querySelector(`.inspector [data-layer-transform="${CSS.escape(layer.id)}"][data-transform-key="${CSS.escape(key)}"]`);
        if(rightEl){
          if(rightEl.type==='checkbox')rightEl.checked=layer.transform[key];
          else{
            rightEl.value=layer.transform[key];
            if(rightEl.type==='range'){const rv=rightEl.closest('.field')?.querySelector('.range-value');if(rv)rv.textContent=Number(layer.transform[key]).toFixed(2);}
          }
        }
      }
      return;
    }
    if(input.dataset.quickSfxField!==undefined){
      const idx=Number(input.dataset.quickSfxField),key=input.dataset.sfxKey,sfx=currentPanel().sfx?.[idx];
      if(sfx){
        sfx[key]=key==='rotation'?Number(input.value):input.value;
        updateDraft();
        if(key==='text'){
          const hdrTitle=root.querySelector('#quick-inspector-header strong');
          if(hdrTitle)hdrTitle.textContent=sfx.text||'効果音';
          updateActiveCardStyles();
        }
        const rightEl=document.querySelector(`.inspector [data-field="sfx.${idx}.${key}"]`);
        if(rightEl)rightEl.value=sfx[key];
      }
      return;
    }
    if(input.dataset.quickBgTransform){
      const p=currentPanel();p.background.transform??={x:0,y:0,scale:1,flip:false,z:0};
      const key=input.dataset.quickBgTransform;
      p.background.transform[key]=input.type==='checkbox'?input.checked:Number(input.value);
      if(input.type==='range')input.closest('.quick-field').querySelector('.range-value').textContent=Number(input.value).toFixed(2);
      updateDraft();
      const rightEl=document.querySelector(`.inspector [data-background-transform][data-transform-key="${CSS.escape(key)}"]`);
      if(rightEl){
        if(rightEl.type==='checkbox')rightEl.checked=p.background.transform[key];
        else{
          rightEl.value=p.background.transform[key];
          if(rightEl.type==='range'){const rv=rightEl.closest('.field')?.querySelector('.range-value');if(rv)rv.textContent=Number(p.background.transform[key]).toFixed(2);}
        }
      }
      return;
    }
    if(input.dataset.quickBgPrompt!==undefined){
      const p=findPanelEntryInDraft(input.dataset.quickBgPrompt)?.panel??currentPanel();
      if(p){
        p.background??={type:'white'};
        if(input.value==='')delete p.background.prompt;
        else p.background.prompt=input.value;
        updateDraft({renderPreview:false,coalesceKey:`bg-prompt:${p.id}`});
        if(currentPanel()?.id===p.id){
          const rightEl=document.querySelector('.inspector [data-field="background.prompt"]');
          if(rightEl&&rightEl.value!==input.value)rightEl.value=input.value;
        }
      }
      return;
    }
    if(input.dataset.quickPanelDirection!==undefined){
      const p=findPanelEntryInDraft(input.dataset.quickPanelDirection)?.panel??currentPanel();
      if(p){
        p.direction=input.value;
        updateDraft({renderPreview:view==='name'&&showNameDirections,coalesceKey:`panel-direction:${p.id}`});
        if(currentPanel()?.id===p.id){
          const rightEl=document.querySelector('.inspector [data-field="direction"]');
          if(rightEl&&rightEl.value!==input.value)rightEl.value=input.value;
        }
      }
      return;
    }
    if(input.dataset.quickEffectField){
      const effects=effectList(),effect=effects.find(item=>item.id===input.dataset.quickEffectField)||effects[0];
      if(effect){
        const key=input.dataset.effectKey;
        setPath(effect,key,key==='preset'?input.value:Number(input.value));
        if(input.type==='range')input.closest('.quick-field').querySelector('.range-value').textContent=Number(input.value).toFixed(2);
        const rightEl=document.querySelector(`.inspector [data-effect-field="${CSS.escape(effect.id)}"][data-effect-key="${CSS.escape(key)}"]`);
        if(rightEl){
          rightEl.value=key==='preset'?effect.preset:effect.intensity;
          if(rightEl.type==='range'){const rv=rightEl.closest('.field')?.querySelector('.range-value');if(rv)rv.textContent=Number(effect.intensity).toFixed(2);}
        }
        if(key==='preset'){render();renderQuickInspector(true);}
        else updateDraft();
      }
      return;
    }
  });
  root.addEventListener('change',event=>{
    const input=event.target;
    if(handleTypographyChange(input,true))return;
    if(handleBackgroundInspectorChange(input))return;
    if(refAssetsUI.handleChange(input))return;
    if(input.dataset.quickMoveDialogue){
      moveDialogueToPanel(input.dataset.quickMoveDialogue,input.dataset.fromPanel,input.value);
      return;
    }
    if(input.dataset.quickDialogueSpeaker){
      const d=currentPanel().dialogue.find(item=>item.id===input.dataset.quickDialogueSpeaker);
      if(d){d.speaker=input.value;updateDraft();render();renderQuickInspector(true);}
      return;
    }
    if(input.dataset.quickDialogueType){
      const d=currentPanel().dialogue.find(item=>item.id===input.dataset.quickDialogueType);
      if(d){d.type=input.value;updateDraft();render();renderQuickInspector(true);}
      return;
    }
    if(input.dataset.quickLayerCharacter){
      const layer=editableLayers().find(item=>item.id===input.dataset.quickLayerCharacter);
      if(layer){layer.character_id=input.value;if(layer.source==='primary')currentPanel().visual.character=input.value;updateDraft();render();renderQuickInspector(true);}
      return;
    }
    if(input.dataset.quickLayerLock){
      const layer=editableLayers().find(item=>item.id===input.dataset.quickLayerLock);
      if(layer){
        layer.locked=input.checked;
        if(layer.source==='primary')currentPanel().layout.locked=input.checked;
        updateDraft();render();renderQuickInspector(true);
        toast(input.checked?'人物レイヤーをロックしました（下のコマを直接編集できます）':'人物レイヤーのロックを解除しました');
      }
      return;
    }
    if(input.dataset.quickBgType){
      const p=currentPanel();setPanelBackgroundType(p,input.value);
      updateDraft();render();renderQuickInspector(true);
      return;
    }
    if(input.dataset.quickStaticEffect!==undefined){
      const p=currentPanel();
      applyStaticEffectPreset(p,input.value);
      updateDraft();render();renderQuickInspector(true);
      return;
    }
  });
}
$('#app').addEventListener('focusin',event=>{
  const card=event.target.closest('[data-card-type]');
  if(card&&card.dataset.cardType){
    const type=card.dataset.cardType,id=card.dataset.cardId,panelId=card.dataset.cardPanel||selected;
    if(!activeItem||activeItem.type!==type||activeItem.id!==id||activeItem.panelId!==panelId){
      activeItem={type,id,panelId};
      updateActiveScopeElements();
      updateActiveCardStyles();
      if(quickInspectorVisible)renderQuickInspector();
    }
  }
});
$('#app').addEventListener('click',async event=>{
  const card=event.target.closest('[data-card-type]');
  if(card&&!event.target.closest('button')){
    const type=card.dataset.cardType,id=card.dataset.cardId,panelId=card.dataset.cardPanel||selected;
    if(!activeItem||activeItem.type!==type||activeItem.id!==id||activeItem.panelId!==panelId){
      activeItem={type,id,panelId};
      updateActiveScopeElements();
      updateActiveCardStyles();
      if(quickInspectorVisible)renderQuickInspector();
    }
  }
  const button=event.target.closest('button,[data-restore]');if(!button||button.disabled)return;
  try{
    if(button.dataset.view){view=button.dataset.view;render();return;}
    if(button.dataset.docsAudience){docsAudience=button.dataset.docsAudience;renderContent();return;}
    if(button.dataset.copyTemplate){const text=button.dataset.copyTemplate==='brainstorm'?createBrainstormPrompt(draft):createPanelPrompt(draft,currentPage(),currentPanel(),promptFormat);await copyText(text,button.dataset.copyTemplate==='brainstorm'?'AIへの依頼文をコピーしました':'画像用の指示をコピーしました');return;}
    if(button.dataset.page){if(button.dataset.page!==pageId)savedWorkspaceScrollByPage.delete(button.dataset.page);pageId=button.dataset.page;selected=currentPage().panels[0].id;activeItem=null;quickInspectorVisible=false;if(!isPageEditor())view='name';render();requestAnimationFrame(()=>{$('.sidebar .page-item.active')?.scrollIntoView({block:'nearest'});$('.carousel-dot.active')?.scrollIntoView({block:'nearest',inline:'center'});});return;}
    if(button.dataset.panel){selected=button.dataset.panel;activeItem={type:'panel',id:selected,panelId:selected};quickInspectorVisible=false;if(!isPageEditor())view='name';render();return;}
    if(button.dataset.tab){tab=button.dataset.tab;render();return;}
    if(button.dataset.layerToggle){const name=button.dataset.layerToggle;layers.has(name)?layers.delete(name):layers.add(name);button.classList.toggle('active',layers.has(name));applyLayers();return;}
    if(button.dataset.rebuild){await build({panel:currentPanel().id,from:button.dataset.rebuild});return;}
    if(button.dataset.rightDialogueShape!==undefined){const p=currentPanel(),d=p.dialogue[Number(button.dataset.rightDialogueShape)];if(d){applyBalloonShape(d,button.dataset.shape);activeItem={type:'dialogue',id:d.id,panelId:p.id};updateDraft();render();}return;}
    if(button.dataset.rightTailStyle!==undefined){const p=currentPanel(),d=p.dialogue[Number(button.dataset.rightTailStyle)];if(d){applyBalloonTailStyle(p,d,button.dataset.tailStyle);activeItem={type:'dialogue',id:d.id,panelId:p.id};updateDraft();render();}return;}
    if(button.dataset.rightTailAim!==undefined){const p=currentPanel(),d=p.dialogue[Number(button.dataset.rightTailAim)];if(d){aimBalloonTailToSpeaker(p,d);activeItem={type:'dialogue',id:d.id,panelId:p.id};updateDraft();render();}return;}
    if(handleTypographyClick(button))return;
    if(handleBackgroundInspectorClick(button))return;
    if(button.dataset.deleteDialogue!==undefined){const removed=currentPanel().dialogue.splice(Number(button.dataset.deleteDialogue),1)[0];for(const map of Object.values(draft.locales??{}))delete map[removed.id];if(activeItem?.type==='dialogue'&&activeItem?.id===removed.id){activeItem=null;quickInspectorVisible=false;}render();return;}
    if(button.dataset.deleteSfx!==undefined){const removed=(currentPanel().sfx??[]).splice(Number(button.dataset.deleteSfx),1)[0];for(const map of Object.values(draft.locales??{}))delete map[removed.id];if(activeItem?.type==='sfx'&&activeItem?.id===removed.id){activeItem=null;quickInspectorVisible=false;}render();return;}
    if(button.dataset.uploadSfx){openAssetPicker('sfx',button.dataset.uploadSfx);return;}
    if(button.dataset.uploadLayer){openAssetPicker('character-layer',button.dataset.uploadLayer);return;}
    if(button.dataset.deleteLayerAsset){deleteLayerAssetAction(button.dataset.deleteLayerAsset);return;}
    if(button.dataset.deleteLayer){deleteLayerAction(button.dataset.deleteLayer);return;}
    if(button.dataset.deleteSfxImage){deleteSfxImageAction(button.dataset.deleteSfxImage);return;}
    if(button.dataset.deleteEffect){const effects=effectList();const id=button.dataset.deleteEffect;if(id==='legacy')currentPanel().effects=[];else currentPanel().effects=effects.filter(effect=>effect.id!==id);if(activeItem?.type==='effect'&&activeItem?.id===id){activeItem=null;quickInspectorVisible=false;}render();return;}
    if(button.dataset.restore){await restoreModal(button.dataset.restore);return;}
    if(button.dataset.viewEdits){await editsModal(button.dataset.viewEdits);return;}
    if(handleVoiceButtonClick(button))return;
    if(refAssetsUI.handleClick(button))return;
    if(visualPlanUI.handleClick(button))return;
    switch(button.dataset.action) {
      case 'undo':performUndo();break;
      case 'redo':performRedo();break;
      case 'open-quick-inspector':quickInspectorVisible=true;renderQuickInspector();break;
      case 'close-quick-inspector':quickInspectorVisible=false;renderQuickInspector();break;
      case 'clear-scope':activeItem=null;quickInspectorVisible=false;render();break;
      case 'focus-right-panel':{
        if(activeItem?.type==='dialogue'||activeItem?.type==='sfx')tab='dialogue';
        else if(activeItem?.type==='character')tab='layout';
        else if(activeItem?.type==='background')tab=view==='name'?'direction':'layout';
        else if(activeItem?.type==='effect')tab='motion';
        render();
        $('.app-shell')?.classList.add('inspector-open');
        scrollToActiveCard();
        break;
      }
      case 'build':await build();break;
      case 'build-menu':openBuildMenu();break;
      case 'commit':await commitModal();break;
      case 'reject-approval':rejectApprovalModal();break;
      case 'save-draft':await saveWorkingDraft();break;
      case 'download-draft':downloadWorkingDraft();break;
      case 'archive-draft':archiveWorkingDraft();break;
      case 'settings':await settingsModal();break;
      case 'tutorial':tutorialModal(Number.isFinite(tutorialStep)&&tutorialStep<TUTORIAL_STEPS.length?tutorialStep:0);break;
      case 'copy-panel-prompt':await copyText(createPanelPrompt(draft,currentPage(),currentPanel(),promptFormat),'このコマの画像用指示をコピーしました');break;
      case 'export-images':exportImagesModal();break;
      case 'open-viewer-window':window.open('/viewer/','_blank');break;
      case 'export':if(changed()||state.plan.dirty_count){toast('正本をコミットしてビルドした後に書き出せます',true);break;}window.location.href='/api/export';toast('Web漫画と透過PNGをZIPで書き出します');break;
      case 'zoom-out':zoom=Math.max(50,zoom-10);render();break;
      case 'zoom-in':zoom=Math.min(160,zoom+10);render();break;
      case 'toggle-inspector':$('.app-shell').classList.toggle('inspector-open');break;
      case 'reader-scroll':scrollReader=!scrollReader;renderContent();break;
      case 'transcript':transcript=!transcript;renderContent();break;
      case 'add-reference':referenceModal();break;
      case 'preview-reference':{
        const ref=currentPanel().references[Number(button.dataset.referenceIndex)];
        if(!isReferenceURL(ref.url))break;
        const preview=button.nextElementSibling;
        const image=document.createElement('img');
        image.alt='参照画像';
        image.referrerPolicy='no-referrer';
        image.style.maxWidth='100%';
        image.onerror=()=>{preview.textContent='画像を表示できません。参照元を開いて確認してください。';};
        preview.replaceChildren(image);
        image.src=ref.url;
        break;
      }
      case 'edit-reference':referenceModal(Number(button.dataset.referenceIndex));break;
      case 'delete-reference':{
        const panel=currentPanel();
        panel.references.splice(Number(button.dataset.referenceIndex),1);
        if(!panel.references.length)delete panel.references;
        render();
        break;
      }
      case 'name-composite':showNameComposite=!showNameComposite;render();break;
      case 'name-directions':showNameDirections=!showNameDirections;render();break;
      case 'motion-preview':motionPreview=!motionPreview;render();break;
      case 'import-json':$('#import-json').click();break;
      case 'batch-import-assets':batchImportModal();break;
      case 'sheets-sync-master':{
        const res=await api('/api/sheets/sync-master',{});
        state.sheets_sync=res.sheets_sync;
        updateWorkingStatus();
        toast(res.has_uncommitted_draft
          ? '確定済み正本の Sheets 同期を予約しました（未コミットの作業中データは含まれません）'
          : '確定済み正本の Sheets 同期を予約しました（Worker が数秒以内に反映します）');
        break;
      }
      case 'sheets-extract-skills':{
        const res=await api('/api/sheets/extract-skills',{});
        state.sheets_sync=res.sheets_sync;
        updateWorkingStatus();
        toast('Skill 候補の一括抽出を予約しました（Worker が数秒以内に処理します）');
        break;
      }
      case 'upload-character':openAssetPicker('character');break;
      case 'upload-background':openAssetPicker('background');break;
      case 'upload-composite':openAssetPicker('composite');break;
      case 'delete-background':deleteBackgroundAction();break;
      case 'delete-panel-asset':deletePanelAssetAction();break;
      case 'apply-source':applyMasterPack($('#source-editor').value,'JSONの変更を反映しました。コミットで保存できます。');break;
      case 'global-line':for(const {panel}of allPanels(draft))panel.line.width=currentPanel().line.width;render();toast('全コマに線幅を反映しました');break;
      case 'reset-background-transform':{const p=currentPanel();p.background.transform={x:0,y:0,scale:1,flip:false,z:0};render();toast('コマ画像の配置を初期化しました');break;}
      case 'add-panel':{const page=currentPage();if(page.composition)break;const p=newPanel(currentPanel(),page.panels.length+1);page.panels.push(p);customSlots(page);selected=p.id;activeItem={type:'panel',id:p.id,panelId:p.id};quickInspectorVisible=false;render();break;}
      case 'delete-panel':deleteCurrentPanel();break;
      case 'split-panel-horizontal':splitSelectedPanel('h');break;
      case 'split-panel-vertical':splitSelectedPanel('v');break;
      case 'delete-page':removeSelectedPage();break;
      case 'add-page':{
        const panel=blankPanel(currentPanel());
        const page={
          id:'page_'+crypto.randomUUID().slice(0,8),
          scene_id:currentPage().scene_id,
          layout_id:'full',
          panels:[panel]
        };
        const pages=[...draft.pages];
        pages.splice(pages.indexOf(currentPage())+1,0,page);
        validateMaster({...draft,pages});
        draft.pages=pages;
        pageId=page.id;
        selected=panel.id;
        activeItem={type:'panel',id:panel.id,panelId:panel.id};
        quickInspectorVisible=false;
        tab='layout';
        if(!isPageEditor())view='name';
        render();
        break;
      }
      case 'cut-dialogue':cutDialogue(button.dataset.dialogueId,button.dataset.panelId);break;
      case 'copy-dialogue':copyDialogue(button.dataset.dialogueId,button.dataset.panelId);break;
      case 'paste-dialogue':pasteDialogue(button.dataset.panelId??currentPanel().id);break;
      case 'add-dialogue':{const p=currentPanel();if(p.dialogue.length>=10)throw new Error('台詞は1コマ10件までです');const id='d_'+crypto.randomUUID().slice(0,8);p.dialogue.push({id,speaker:p.visual.character,text:'新しい台詞',direction:'vertical',type:'speech',balloon:{x:.07,y:.12,w:.2,h:.6,shape:'ellipse'}});activeItem={type:'dialogue',id,panelId:p.id};quickInspectorVisible=true;render();scrollToActiveCard();requestAnimationFrame(()=>{const ta=document.querySelector('#quick-inspector-root .quick-textarea');if(ta){ta.focus();ta.select();}});break;}
      case 'add-sfx':{const p=currentPanel();p.sfx??=[];if(p.sfx.length>=20)throw new Error('効果音は1コマ20件までです');const id='sfx_'+crypto.randomUUID().slice(0,8);p.sfx.push({id,text:'ドン',image:null,x:.08,y:.12,w:.28,h:.2,rotation:-8,font_family:'rock',font_size:DEFAULT_SFX_FONT_SIZE,font_weight:DEFAULT_SFX_FONT_WEIGHT,color:'#1d1d1d'});activeItem={type:'sfx',id,panelId:p.id};render();scrollToActiveCard();break;}
      case 'add-character-layer':{const p=currentPanel(),list=editableLayers(p),used=new Set(list.map(layer=>layer.character_id)),character=draft.characters.find(c=>!used.has(c.id))??draft.characters[0];const id='character_'+crypto.randomUUID().slice(0,8);list.push({id,type:'character',character_id:character.id,source:'manual',asset:null,transform:{x:.45,y:0,scale:1,flip:false}});activeItem={type:'character',id,panelId:p.id};render();scrollToActiveCard();break;}
      case 'add-effect':{const id='effect_'+crypto.randomUUID().slice(0,8);effectList().push({id,preset:'dust',intensity:.5,center:{x:.5,y:.5}});activeItem={type:'effect',id,panelId:currentPanel().id};render();scrollToActiveCard();break;}
    }
  }catch(error){toast(error.message,true);}
});
$('#app').addEventListener('input',event=>{
  const input=event.target;
  if(visualPlanUI.handleInput(input))return;
  if(handleTypographyInput(input,false))return;
  if(handleBackgroundInspectorInput(input,true))return;
  if(input.id==='source-editor'){sourceText=input.value;return;}
  if(input.dataset.panelDirectionNote){
    const pid=input.dataset.panelDirectionNote;
    const panel=findPanelEntryInDraft(pid)?.panel;
    if(panel){
      if(input.value==='')delete panel.direction_note;
      else panel.direction_note=input.value;
      updateDraft({renderPreview:false,coalesceKey:`panel-note:${pid}`});
    }
    return;
  }
  if(input.dataset.panelReason){
    const pid=input.dataset.panelReason;
    const updated=setPanelReasonEntry(pid,input.value,'manual');
    const badge=document.querySelector(`[data-reason-source-badge="${CSS.escape(pid)}"]`);
    if(badge){
      badge.textContent=reasonSourceLabel(updated.source);
      badge.dataset.source=updated.source;
    }
    updateDraft({renderPreview:false,coalesceKey:`panel-reason:${pid}`});
    return;
  }
  if(input.dataset.translation){draft.locales??={};draft.locales.en??={};draft.locales.en[input.dataset.translation]=input.value;updateDraft();return;}
  if(input.dataset.backgroundTransform){const p=currentPanel();p.background.transform??={x:0,y:0,scale:1,flip:false,z:0};const key=input.dataset.transformKey;p.background.transform[key]=input.type==='checkbox'?input.checked:Number(input.value);if(input.type==='range')input.closest('.field').querySelector('.range-value').textContent=Number(input.value).toFixed(2);updateDraft();if(quickInspectorVisible)renderQuickInspector();return;}
  if(input.dataset.layerTransform){
    const layer=editableLayers().find(item=>item.id===input.dataset.layerTransform),key=input.dataset.transformKey;
    layer.transform[key]=input.type==='checkbox'?input.checked:Number(input.value);
    if(key==='z'){
      if(layer.transform.z < 0){
        layer.clip = 'page';
      }else{
        delete layer.clip;
      }
    }
    if(layer.source==='primary'){
      currentPanel().layout[key]=layer.transform[key];
      if(key==='z'){
        currentPanel().layout.z=layer.transform.z;
        if(layer.clip){
          currentPanel().layout.clip = layer.clip;
        }else{
          delete currentPanel().layout.clip;
        }
      }
    }
    if(input.type==='range')input.closest('.field').querySelector('.range-value').textContent=Number(input.value).toFixed(2);
    updateDraft();
    if(key==='z')render();
    if(quickInspectorVisible)renderQuickInspector();
    return;
  }
  if(input.dataset.layerCharacter){const layer=editableLayers().find(item=>item.id===input.dataset.layerCharacter);layer.character_id=input.value;if(layer.source==='primary')currentPanel().visual.character=input.value;updateDraft();if(quickInspectorVisible)renderQuickInspector();return;}
  if(input.dataset.motionPreset){const p=currentPanel(),target=input.dataset.motionPreset;p.motion??=[];p.motion=p.motion.filter(item=>item.target!==target);if(input.value!=='none')p.motion.push({id:'motion_'+crypto.randomUUID().slice(0,8),target,preset:input.value,duration:['breathing','sway'].includes(input.value)?2400:1600,loop:['breathing','sway','shake','pan_lr'].includes(input.value)});render();return;}
  if(input.dataset.motionDuration){const motion=(currentPanel().motion??[]).find(item=>item.id===input.dataset.motionDuration);if(motion)motion.duration=Number(input.value);updateDraft();return;}
  if(input.dataset.effectField){const effects=effectList(),effect=effects.find(item=>item.id===input.dataset.effectField)||effects[0];if(!effect)return;setPath(effect,input.dataset.effectKey,input.dataset.effectKey==='preset'?input.value:Number(input.value));if(input.type==='range')input.closest('.field').querySelector('.range-value').textContent=Number(input.value).toFixed(2);if(input.dataset.effectKey==='preset')render();else{updateDraft();if(quickInspectorVisible)renderQuickInspector();}return;}
  if(input.dataset.staticEffect!==undefined){applyStaticEffectPreset(currentPanel(),input.value);render();return;}
  const path=input.dataset.field;if(!path)return;
  const object=input.dataset.scope==='master'?draft:input.dataset.scope==='page'?currentPage():currentPanel();
  const isNum=['number','range'].includes(input.type)||input.dataset.valueType==='number';
  if(isNum&&(input.value.trim()===''||!Number.isFinite(Number(input.value))))return;
  if(path==='style.text.font_size'){const n=Number(input.value);if(n<8||n>80)return;}
  const value=input.type==='checkbox'?input.checked:isNum?Number(input.value):input.value;
  const isDirectionNote=path.endsWith('.direction_note');
  if(isDirectionNote&&value===''){
    const parts=path.split('.');let target=object;for(const part of parts.slice(0,-1))target=target[part];
    delete target.direction_note;
  }else if(path==='background.prompt'&&value===''){
    delete currentPanel().background.prompt;
  }else{
    setPath(object,path,value);
  }
  if(path==='background.type'){setPanelBackgroundType(currentPanel(),value);}
  if(input.type==='range')input.closest('.field').querySelector('.range-value').textContent=value.toFixed(2);
  if(path==='visual.character'){const primary=currentPanel().layers?.find(layer=>layer.source==='primary');if(primary)primary.character_id=value;}
  updateDraft({renderPreview:!isDirectionNote,coalesceKey:`field:${currentPanel()?.id??''}:${path}`});
  visualPlanUI.refreshDraftHint();
  if(quickInspectorVisible)renderQuickInspector();
});
$('#app').addEventListener('change',event=>{
  const input=event.target;
  if(handleTypographyChange(input,false))return;
  if(handleBackgroundInspectorChange(input))return;
  if(refAssetsUI.handleChange(input))return;
  if(input.dataset.rightMoveDialogue){
    moveDialogueToPanel(input.dataset.rightMoveDialogue,input.dataset.fromPanel,input.value);
    return;
  }
  if(input.dataset.layerRestoreToggle){
    const layer=editableLayers().find(item=>item.id===input.dataset.layerRestoreToggle);
    if(layer){
      layer.occlusion_restored=input.checked;
      updateDraft();render();
      toast(input.checked?'オクルージョン補完済みとして個別移動を許可しました':'オクルージョン未補完としてグループ連動移動に制限しました');
    }
    return;
  }
  if(input.dataset.layerAssetLock){
    const p=currentPanel(),layer=editableLayers().find(item=>item.id===input.dataset.layerAssetLock);
    if(layer){
      const fallbackAsset=layer.source==='primary'?(p.asset?.file??state.manifest.panels?.[p.id]?.stages?.segment?.file):null;
      if(input.checked&&!layer.asset&&!fallbackAsset){
        input.checked=false;
        toast('保護する画像素材がありません',true);
        return;
      }
      layer.asset_locked=input.checked;
      if(layer.source==='primary'){
        p.asset.locked=input.checked;
        if(input.checked)p.asset.file??=layer.asset??fallbackAsset;
      }
      updateDraft();render();if(quickInspectorVisible)renderQuickInspector(true);
      toast(input.checked?'この人物画像をAI再生成から保護しました':'この人物画像のAI再生成保護を解除しました');
    }
    return;
  }
  if(input.dataset.layerLock){
    const layer=editableLayers().find(item=>item.id===input.dataset.layerLock);
    if(layer){
      layer.locked=input.checked;
      if(layer.source==='primary')currentPanel().layout.locked=input.checked;
      updateDraft();render();if(quickInspectorVisible)renderQuickInspector(true);
      toast(input.checked?'位置をロックしました（AI再生成保護とは独立しています）':'位置ロックを解除しました（AI再生成保護は維持されます）');
    }
    return;
  }
  if(input.id==='page-template-select'){try{applyPageTemplateSelection(input.value);}catch(err){render();toast(err.message,true);}return;}
  if(input.id==='reader-locale'){locale=input.value;renderContent();}
  if(input.id==='mobile-view'){view=input.value;render();}
  if(input.id==='prompt-format'){promptFormat=input.value;}
  if(input.id==='motion-target'){motionTarget=input.value;render();}
  if(input.id==='asset-lock'){const p=currentPanel(),asset=state.manifest.panels?.[p.id]?.stages?.segment?.file;if(input.checked&&!p.asset.file&&!asset){input.checked=false;toast('ロックするカットがありません',true);return;}p.asset.locked=input.checked;if(input.checked)p.asset.file??=asset;if(p.layers){const primary=p.layers.find(l=>l.source==='primary'||l.id==='character_primary');if(primary)primary.asset_locked=input.checked;}updateDraft();render();}
  if(input.dataset.field==='style.text.font_size'){
    const raw=input.value.trim(),parsed=Number(raw);
    const clamped=raw===''||!Number.isFinite(parsed)?Number(draft.style.text.font_size??16):Math.max(8,Math.min(80,parsed));
    draft.style.text.font_size=clamped;input.value=clamped;render();return;
  }
  if(input.dataset.field==='layout_id'||input.dataset.field==='background.type'||input.dataset.field==='style.text.font_weight')render();
});
async function applyUploadedAssetFile(file,role=assetRole,target=assetTarget){
  const transparent=['character','character-layer','sfx'].includes(role),normalized=await imageAsPNG(file,!transparent),uploadRole=transparent?'character':'background',response=await fetch('/api/asset?role='+uploadRole,{method:'POST',headers:{'Content-Type':'image/png'},body:normalized.body}),asset=await response.json();
  if(!response.ok)throw new Error(asset.error);
  const panel=currentPanel();
  if(role==='character'){panel.asset={source:'manual',locked:true,file:asset.file};if(panel.background?.composite)panel.background={type:'white'};if(panel.layers){const primary=panel.layers.find(l=>l.source==='primary'||l.id==='character_primary');if(primary){primary.asset=asset.file;primary.asset_locked=true;}}}
  else if(role==='character-layer'){const layer=editableLayers(panel).find(item=>item.id===target);if(!layer)throw new Error('人物レイヤーが見つかりません');if(layer.source==='primary'){panel.asset={source:'manual',locked:true,file:asset.file};layer.asset=asset.file;layer.asset_locked=true;}else{layer.asset=asset.file;layer.asset_locked=true;}}
  else if(role==='sfx'){const sfx=(panel.sfx??[]).find(item=>item.id===target);if(!sfx)throw new Error('効果音が見つかりません');sfx.image=asset.file;}
  else if(role==='composite'){panel.background={type:'image',file:asset.file,composite:true};panel.effects=[];}
  else{panel.background={...panel.background,type:'image',file:asset.file,composite:false};delete panel.background.options;}
  updateDraft();render();if(quickInspectorVisible)renderQuickInspector(true);
  toast(transparent?(normalized.converted?'透過画像をRGBA PNGへ変換して取り込みました':'透過PNGを取り込みました'):role==='composite'?'背景込み画像を完成コマとして取り込みました':normalized.converted?'背景画像をPNGへ変換して取り込みました':'背景PNGを取り込みました');
}
$('#import-json').onchange=async event=>{try{const file=event.target.files[0];if(!file)return;applyMasterPack(await file.text(),'台本パックを読み込みました。コミットで保存できます。');}catch(error){toast(error.message,true);}event.target.value='';};
$('#import-asset').onchange=async event=>{try{const file=event.target.files[0];if(!file)return;await applyUploadedAssetFile(file,assetRole,assetTarget);}catch(error){toast(error.message,true);}event.target.value='';assetTarget=null;};
$('#import-reference-asset').onchange=event=>refAssetsUI.handleFileInputChange(event);
const handleBatchInputChange=async event=>{const files=Array.from(event.target.files??[]);event.target.value='';try{if(files.length)await processBatchFiles(files);}catch(error){setBatchStatus(error.message,true);toast(error.message,true);}};
$('#batch-import-folder').onchange=handleBatchInputChange;
$('#batch-import-files').onchange=handleBatchInputChange;
document.addEventListener('keydown',event=>{
  const isModalOpen=Boolean($('#modal')?.open);
  const isInput=['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName);
  if(!isModalOpen&&!isInput&&(event.ctrlKey||event.metaKey)){
    const key=event.key.toLowerCase();
    if(key==='z'&&!event.shiftKey){
      event.preventDefault();
      performUndo();
      return;
    }
    if(key==='y'||(key==='z'&&event.shiftKey)){
      event.preventDefault();
      performRedo();
      return;
    }
    if(key==='x'&&activeItem?.type==='dialogue'){
      event.preventDefault();
      cutDialogue(activeItem.id,activeItem.panelId);
      return;
    }
    if(key==='c'&&activeItem?.type==='dialogue'){
      event.preventDefault();
      copyDialogue(activeItem.id,activeItem.panelId);
      return;
    }
    if(key==='v'&&clipboardDialogue){
      event.preventDefault();
      pasteDialogue(selected??currentPanel().id);
      return;
    }
  }
  if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='s'){event.preventDefault();void saveWorkingDraft();}
  else if(event.key==='Escape'&&quickInspectorVisible&&!isModalOpen){quickInspectorVisible=false;renderQuickInspector();}
});
window.addEventListener('beforeunload',event=>{if(hasUnsavedWork()){event.preventDefault();event.returnValue='';}});
try{
  const {working_draft}=await api('/api/draft').catch(error=>{
    if(error.status===404)throw new Error('起動中のStudioが作業保存に対応していません。サーバーのウィンドウでCtrl+Cを押し、Start Manga Gitflow.batを起動し直してください。');
    throw error;
  });
  setState(await api('/api/state'),false,working_draft);
  render();
  if(state.job.running)startPolling();
  if(!uiMode)setTimeout(onboardingModal,100);
}catch(error){$('#app').innerHTML=`<div class="loading-screen"><span class="brand-mark">m</span><p class="inline-error">${esc(error.message)}</p><button onclick="location.reload()">再読み込み</button></div>`;}
