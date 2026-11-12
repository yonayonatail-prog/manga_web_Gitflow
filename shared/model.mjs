import { isReferenceURL } from './reference-url.mjs';
import { computePanelGeometry } from './panel-geometry.mjs';

export const STAGES=['script','visual','raw','line','segment','background','layout','text','web','render'];
export const BALLOON_SHAPES=['ellipse','thought','cloud','box','rounded','double_box','jagged','flash','burst','wavy','dashed','none'];
export const TAIL_STYLES=['none','triangle','curved','dots','zigzag'];
export const FONT_WEIGHTS=[300,400,500,700,900];
export const LABELS={script:'脚本',visual:'演出',raw:'生成',line:'線',segment:'抜き',background:'背景',layout:'配置',text:'文字',web:'Web演出',render:'出力'};
export const DEPS={script:[],visual:['script'],raw:['visual'],line:['raw'],segment:['line'],background:[],layout:[],text:[],web:[],render:['segment','background','layout','text','web']};
export const LAYOUTS={
  '3step_emphasis':{name:'三段・余韻',slots:[{x:0,y:0,w:1,h:.27},{x:0,y:.285,w:1,h:.27},{x:0,y:.57,w:1,h:.43}]},
  '3_vertical_focus':{name:'縦三段',slots:[{x:0,y:0,w:1,h:.323},{x:0,y:.338,w:1,h:.323},{x:0,y:.676,w:1,h:.324}]},
  '2_columns':{name:'横2列',slots:[{x:.51,y:0,w:.49,h:1},{x:0,y:0,w:.49,h:1}]},
  '3_columns':{name:'横3列',slots:[{x:.68,y:0,w:.32,h:1},{x:.34,y:0,w:.32,h:1},{x:0,y:0,w:.32,h:1}]},
  '4_grid':{name:'四コマ・対話',slots:[{x:.51,y:0,w:.49,h:.493},{x:0,y:0,w:.49,h:.493},{x:.51,y:.507,w:.49,h:.493},{x:0,y:.507,w:.49,h:.493}]},
  '2A':{name:'二段・大ゴマ',slots:[{x:0,y:0,w:1,h:.35},{x:0,y:.365,w:1,h:.635}]},
  'full':{name:'一枚・見開き感',slots:[{x:0,y:0,w:1,h:1}]},
  'custom':{name:'カスタム',slots:[]}
};
export function panelRect(page,panel) {
  if(page.layout_id==='custom')return panel.layout.rect;
  return LAYOUTS[page.layout_id]?.slots[panel.layout.slot-1];
}
export function allPanels(master) {return master.pages.flatMap(page=>page.panels.map(panel=>({page,panel})));}
export function staticEffect(panel) {
  if(typeof panel.effects==='string')return panel.effects;
  return panel.effects?.find(effect=>['speed','focus','tone'].includes(effect.preset))?.preset??'none';
}
export function panelLayers(panel) {
  if(Array.isArray(panel.layers)&&panel.layers.length)return panel.layers;
  const bgTransform = panel.background?.transform ?? {x:0, y:0, scale:1, flip:false, z:0};
  return [
    {id:'background',type:'background',transform:bgTransform},
    {id:'character_primary',type:'character',character_id:panel.visual?.character,source:'primary',asset:null,transform:{x:panel.layout?.x??.5,y:panel.layout?.y??0,scale:panel.layout?.scale??1,flip:panel.layout?.flip??false,z:1}}
  ];
}
export function downstream(stage) {
  const affected=new Set([stage]);
  for(const current of STAGES)if(DEPS[current].some(dep=>affected.has(dep)))affected.add(current);
  return [...affected];
}
export function stableJSON(value) {
  if(Array.isArray(value))return `[${value.map(stableJSON).join(',')}]`;
  if(value&&typeof value==='object')return `{${Object.keys(value).sort().filter(k=>value[k]!==undefined).map(k=>JSON.stringify(k)+':'+stableJSON(value[k])).join(',')}}`;
  return JSON.stringify(value??null);
}
export function stageInput(master,page,panel,stage,settings={}) {
  const scene=master.scenes.find(s=>s.id===page.scene_id);
  const character=master.characters.find(c=>c.id===panel.visual.character);
  switch(stage) {
    case 'script':return {direction:panel.direction,scene:scene?.direction};
    case 'visual':return {character,shot:panel.visual.shot,pose:panel.visual.pose,expression:panel.visual.expression,prompt:panel.visual.prompt,style:master.style.visual};
    case 'raw':return {seed:panel.visual.seed,model:panel.visual.model,width:panel.visual.width,height:panel.visual.height,parameters:panel.visual.parameters,references:panel.visual.references,adapter:settings.mode,workflow:settings.workflows?.raw};
    case 'line':return {line:panel.line,adapter:settings.mode,workflow:settings.workflows?.line};
    case 'segment':return panel.asset?.locked ? {manual:panel.asset} : {segment:panel.segment,adapter:settings.mode,workflow:settings.workflows?.segment};
    case 'background':return {background:panel.background,adapter:settings.mode,workflow:settings.workflows?.background};
    case 'layout':return {...(page.composition===undefined?{}:{composition:page.composition}),layout_id:page.layout_id,layout:panel.layout,layers:panel.layers,background_transform:panel.background?.transform,legacy_effect:typeof panel.effects==='string'?panel.effects:undefined,balloons:panel.dialogue.map(d=>({id:d.id,balloon:d.balloon})),sfx:(panel.sfx??[]).map(s=>({id:s.id,x:s.x,y:s.y,w:s.w,h:s.h,rotation:s.rotation})),manual_override:panel.manual_override};
    case 'text':return {dialogue:panel.dialogue.map(({direction_note:_,...rest})=>rest),sfx:(panel.sfx??[]).map(({id,text,image,font_family,color,font_size,font_weight})=>({id,text,image,font_family,color,...(font_size!==undefined?{font_size}:{}),...(font_weight!==undefined?{font_weight}:{})})),style:master.style.text,locales:Object.fromEntries(Object.entries(master.locales??{}).map(([language,map])=>[language,Object.fromEntries([...panel.dialogue,...(panel.sfx??[])].filter(item=>map[item.id]!==undefined).map(item=>[item.id,map[item.id]]))]))};
    case 'web':return {motion:panel.motion??[],effects:Array.isArray(panel.effects)?panel.effects:[]};
    case 'render':return {renderer_version:3,pageSize:master.page_size};
  }
}
const required=(value,message)=>{if(!value)throw new Error(message);};
const finite=(v,min,max)=>typeof v==='number'&&Number.isFinite(v)&&v>=min&&v<=max;
export function validateMaster(master) {
  required(master?.schema_version==='1.0','schema_version は "1.0" が必要です');
  required(typeof master.title==='string'&&master.title.trim(),'作品タイトルが必要です');
  required(Array.isArray(master.pages)&&master.pages.length>0&&master.pages.length<=200,'pages は1〜200ページにしてください');
  required(Array.isArray(master.scenes)&&Array.isArray(master.characters),'scenes / characters が必要です');
  required(master.style?.visual&&master.style?.text,'style.visual / style.text が必要です');
  required(finite(master.style.text.font_size,8,80)&&finite(master.style.text.line_height,1,3),'文字サイズ・行間が範囲外です');
  if(master.style.text.font_weight!==undefined)required(finite(master.style.text.font_weight,100,900),'文字の太さは100〜900で指定してください');
  required(['serif','sans-serif'].includes(master.style.text.font_family),'font_familyはserif / sans-serifで指定してください');
  if(master.locales!==undefined){required(master.locales&&typeof master.locales==='object'&&!Array.isArray(master.locales),'localesは言語コードをキーにしたオブジェクトにしてください');for(const map of Object.values(master.locales)){required(map&&typeof map==='object'&&!Array.isArray(map)&&Object.values(map).every(text=>typeof text==='string'),'翻訳はdialogue IDをキーにした文字列にしてください');}}
  required(finite(master.page_size?.width,200,4000)&&finite(master.page_size?.height,200,6000),'page_size は width / height が必要です');
  const ids=new Set(),identifier=(id)=>{required(typeof id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(id),'IDは英数字・_・-の1〜80文字にしてください');required(!ids.has(id),`ID重複: ${id}`);ids.add(id);};
  for(const c of master.characters){identifier(c.id);required(typeof c.name==='string'&&typeof c.prompt==='string','キャラクターにname / promptが必要です');}
  for(const s of master.scenes){identifier(s.id);required(typeof s.direction==='string','シーンにdirectionが必要です');}
  for(const page of master.pages) {
    identifier(page.id);required(LAYOUTS[page.layout_id],`未知のコマ割り: ${page.layout_id}`);
    required(master.scenes.some(s=>s.id===page.scene_id),`シーンが見つかりません: ${page.scene_id}`);
    required(Array.isArray(page.panels)&&page.panels.length>0&&page.panels.length<=20,'各ページは1〜20コマにしてください');
    required(page.layout_id==='custom'||page.panels.length===LAYOUTS[page.layout_id].slots.length,'定型コマ割りとコマ数が一致しません。コマ数を変える場合は追加・削除またはカスタムを使ってください');
    if(page.composition!==undefined)computePanelGeometry(page.composition,master.page_size,page.panels.map(panel=>panel.id));
    const slots=new Set();
    for(const panel of page.panels) {
      if(panel.references!==undefined){
        required(Array.isArray(panel.references)&&panel.references.length<=50,'参照資料は50件以内にしてください');
        for(const ref of panel.references){
          required(ref&&['background','character','prop'].includes(ref.target)&&isReferenceURL(ref.url)&&
            typeof ref.purpose==='string'&&ref.purpose.trim()&&ref.purpose.length<=120&&
            typeof ref.note==='string'&&ref.note.length<=1000,'参照資料の対象・URL・用途・メモを確認してください');
        }
      }
      identifier(panel.id);required(typeof panel.direction==='string','コマにdirectionが必要です');
      required(master.characters.some(c=>c.id===panel.visual?.character),`人物が見つかりません: ${panel.visual?.character}`);
      required(['shot','pose','expression','prompt','model'].every(k=>typeof panel.visual[k]==='string'),'visual に shot / pose / expression / prompt / model が必要です');
      required(Number.isSafeInteger(panel.visual.seed)&&panel.visual.seed>=0,'seedは0以上の安全な整数にしてください');
      required(Number.isInteger(panel.visual.width)&&Number.isInteger(panel.visual.height)&&finite(panel.visual.width,64,4096)&&finite(panel.visual.height,64,4096),'生成サイズは64〜4096pxの整数にしてください');
      required(finite(panel.line?.width,.2,4),'線幅は0.2〜4にしてください');
      required(typeof panel.segment?.target==='string'&&typeof panel.segment.invert==='boolean'&&finite(panel.segment.feather,0,20),'segment に target / invert / feather が必要です');
      required(finite(panel.layout?.x,-2,2)&&finite(panel.layout.y,-2,2)&&finite(panel.layout.scale,.1,5)&&typeof panel.layout.flip==='boolean','人物配置の数値が範囲外です');
      required(Number.isInteger(panel.layout.slot)&&panel.layout.slot>=1&&!slots.has(panel.layout.slot),'slotは重複のない1以上の整数にしてください');slots.add(panel.layout.slot);
      if(page.layout_id!=='custom')required(panel.layout.slot<=page.panels.length,'slotがコマ数を超えています');
      const rect=panelRect(page,panel);if(page.composition===undefined)required(rect&&['x','y','w','h'].every(k=>finite(rect[k],0,1))&&rect.w>0&&rect.h>0&&rect.x+rect.w<=1.001&&rect.y+rect.h<=1.001,'コマの矩形はページ内の0〜1で指定してください');
      required(['school','tone','white','night','gradient','image'].includes(panel.background?.type),'背景タイプが不正です');
      if(panel.background.composite!==undefined)required(typeof panel.background.composite==='boolean'&&(!panel.background.composite||panel.background.type==='image'&&/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(panel.background.file??'')),'完成コマ画像にはcomposite: trueと読み込み済みPNGが必要です');
      if(panel.background.type==='image')required(/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(panel.background.file??'')||typeof panel.background.prompt==='string'&&panel.background.prompt.trim(),'背景画像にはPNGパスまたは生成プロンプトを指定してください');
      if(panel.background.transform!==undefined){const bt=panel.background.transform;required(bt&&finite(bt.x,-2,2)&&finite(bt.y,-2,2)&&finite(bt.scale,.1,5)&&typeof bt.flip==='boolean','background.transformが範囲外です');if(bt.z!==undefined)required(finite(bt.z,-10,50),'background.transform.zが範囲外です');}
      required(panel.effects===undefined||typeof panel.effects==='string'&&['none','speed','focus','tone'].includes(panel.effects)||Array.isArray(panel.effects),'effectsは旧形式の文字列または配列にしてください');
      if(Array.isArray(panel.layers)) {
        required(panel.layers.length<=20,'layersは20件以内にしてください');const layerIds=new Set();
        for(const layer of panel.layers) {
          required(typeof layer.id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(layer.id)&&!layerIds.has(layer.id),'layer IDはコマ内で一意な英数字にしてください');layerIds.add(layer.id);
          required(['background','character'].includes(layer.type),'layer.typeはbackground / characterにしてください');
          if(layer.transform!==undefined){const t=layer.transform;required(t&&finite(t.x,-2,2)&&finite(t.y,-2,2)&&finite(t.scale,.1,5)&&typeof t.flip==='boolean','layer.transformが範囲外です');if(t.z!==undefined)required(finite(t.z,-10,50),'layer.transform.zが範囲外です');}
          if(layer.type==='character') {
            required(master.characters.some(c=>c.id===(layer.character_id??panel.visual.character)),'layerの人物が見つかりません');
            required(['primary','manual'].includes(layer.source??'manual'),'layer.sourceはprimary / manualにしてください');
            if(layer.asset!==null&&layer.asset!==undefined)required(/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(layer.asset),'layer.assetは読み込み済みPNGにしてください');
            const t=layer.transform;required(t,'character layerにtransformが必要です');
          }
        }
      }
      if(Array.isArray(panel.motion)){const motionIds=new Set(),targets=new Set(['camera',...panelLayers(panel).map(layer=>layer.id)]);for(const motion of panel.motion) {
        required(typeof motion.id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(motion.id)&&!motionIds.has(motion.id),'motion.idが不正または重複しています');motionIds.add(motion.id);
        required(targets.has(motion.target)&&['zoom_in','zoom_out','pan_lr','shake','breathing','sway','fade_in','slide_in'].includes(motion.preset),'motionのtarget / presetが不正です');
        required(Number.isInteger(motion.duration)&&finite(motion.duration,100,60000)&&typeof motion.loop==='boolean','motionのduration / loopが不正です');
      }}
      if(Array.isArray(panel.effects)){const effectIds=new Set();for(const effect of panel.effects) {
        required(typeof effect.id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(effect.id)&&!effectIds.has(effect.id),'effect.idが不正または重複しています');effectIds.add(effect.id);
        required(['focus','speed','tone','dust','spark'].includes(effect.preset),'effect presetが不正です');
        if(effect.intensity!==undefined)required(finite(effect.intensity,0,1),'effect intensityは0〜1にしてください');
        if(effect.center!==undefined)required(finite(effect.center.x,0,1)&&finite(effect.center.y,0,1),'effect centerは0〜1にしてください');
      }}
      required(Array.isArray(panel.dialogue)&&panel.dialogue.length<=10,'dialogueは10件以内の配列にしてください');
      for(const d of panel.dialogue) {
        identifier(d.id);required(typeof d.text==='string'&&d.text.length<=2000,'台詞は2000文字以内にしてください');
        if(d.direction_note!==undefined)required(typeof d.direction_note==='string'&&d.direction_note.length<=2000,'演出意図（制作メモ）は2000文字以内の文字列にしてください');
        required(['vertical','horizontal'].includes(d.direction),'台詞のdirectionが不正です');
        required(['speech','thought','narration'].includes(d.type),'台詞のtypeが不正です');
        if(d.font_size!==undefined)required(finite(d.font_size,8,120),'台詞の文字サイズは8〜120で指定してください');
        if(d.font_weight!==undefined)required(finite(d.font_weight,100,900),'台詞の文字の太さは100〜900で指定してください');
        required(master.characters.some(c=>c.id===d.speaker),'speakerが見つかりません');
        required(d.balloon&&finite(d.balloon.x,-2,2)&&finite(d.balloon.y,-2,2)&&finite(d.balloon.w,.01,2)&&finite(d.balloon.h,.01,2),'吹き出しの座標が範囲外です');
        required(BALLOON_SHAPES.includes(d.balloon.shape),'吹き出しshapeが不正です');
        if(d.balloon.tail!==undefined){
          required(d.balloon.tail&&typeof d.balloon.tail==='object'&&finite(d.balloon.tail.x,-2,2)&&finite(d.balloon.tail.y,-2,2),'吹き出しの尻尾座標は範囲外です');
          if(d.balloon.tail.style!==undefined)required(TAIL_STYLES.includes(d.balloon.tail.style),'吹き出しの尻尾スタイルが不正です');
        }
      }
      if(panel.sfx!==undefined) {
        required(Array.isArray(panel.sfx)&&panel.sfx.length<=20,'sfxは20件以内の配列にしてください');
        for(const sfx of panel.sfx) {
          identifier(sfx.id);required(typeof sfx.text==='string'&&sfx.text.length<=200,'効果音は200文字以内にしてください');
          if(sfx.image!==null&&sfx.image!==undefined)required(/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(sfx.image),'効果音画像は読み込み済みPNGにしてください');
          required(finite(sfx.x,-2,2)&&finite(sfx.y,-2,2)&&finite(sfx.w,.01,2)&&finite(sfx.h,.01,2),'効果音の座標が範囲外です');
          required(finite(sfx.rotation,-180,180)&&['rock','reggae','gothic','rampart'].includes(sfx.font_family),'効果音の回転または書体が不正です');
          if(sfx.font_size!==undefined)required(finite(sfx.font_size,8,240),'効果音の文字サイズは8〜240で指定してください');
          if(sfx.font_weight!==undefined)required(finite(sfx.font_weight,100,900),'効果音の文字の太さは100〜900で指定してください');
        }
      }
      if(panel.asset?.file)required(/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(panel.asset.file),'asset.fileは読み込み済みPNGのパスが必要です');
      required(panel.asset&&['manual','generated'].includes(panel.asset.source)&&typeof panel.asset.locked==='boolean'&&(panel.asset.file===null||typeof panel.asset.file==='string'),'asset に source / locked / file が必要です');
      required(!panel.asset?.locked||panel.asset?.file,'ロックする素材ファイルが必要です');
    }
  }
  return master;
}
