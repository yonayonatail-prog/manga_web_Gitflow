import { isReferenceURL } from './reference-url.mjs';
import { computePanelGeometry } from './panel-geometry.mjs';
import { stageReferenceMetadata, validatePanelReferenceAssets } from './reference-assets.mjs';
import { ALL_BACKGROUND_TYPES, BACKGROUND_PALETTES, CUTOUT_MODES } from './background-presets.mjs';

export const STAGES=['script','visual','raw','line','segment','bg_shot','bg_style','background','layout','text','web','render'];
export const ASSET_STAGES=['scene_gen'];
export const BALLOON_SHAPES=['ellipse','thought','cloud','box','rounded','double_box','jagged','flash','burst','wavy','dashed','none'];
export const TAIL_STYLES=['none','triangle','curved','dots','zigzag'];
export const FONT_WEIGHTS=[300,400,500,700,900];
export const LABELS={
  script:'脚本',visual:'演出',raw:'生成',line:'線',segment:'抜き',
  bg_shot:'撮影',bg_style:'背景画',background:'背景',layout:'配置',text:'文字',web:'Web演出',render:'出力',
  scene_gen:'3D空間'
};
export const DEPS={
  script:[],visual:['script'],raw:['visual'],line:['raw'],segment:['line'],
  bg_shot:[],bg_style:['bg_shot'],background:[],layout:[],text:[],web:[],
  render:['segment','background','layout','text','web']
};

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

export function depsFor(panel, stage) {
  if (stage === 'segment' && panel?.asset?.locked) return [];
  if (stage === 'bg_shot') return [];
  if (stage === 'bg_style') return panel?.background?.type === 'scene3d' ? ['bg_shot'] : [];
  if (stage === 'background') {
    if (panel?.background?.scene?.lock) return [];
    return panel?.background?.type === 'scene3d' ? ['bg_style'] : [];
  }
  if (stage === 'render') {
    const deps = [];
    if (!panel?.no_figures) deps.push('segment');
    deps.push('background', 'layout', 'text', 'web');
    return deps;
  }
  return DEPS[stage] ?? [];
}

export function panelRect(page,panel) {
  if(page.layout_id==='custom')return panel.layout.rect;
  return LAYOUTS[page.layout_id]?.slots[panel.layout.slot-1];
}

export function allPanels(master) {return master.pages.flatMap(page=>page.panels.map(panel=>({page,panel})));}

export function staticEffect(panel) {
  if(typeof panel.effects==='string')return panel.effects;
  return panel.effects?.find(effect=>['speed','focus','tone'].includes(effect.preset))?.preset??'none';
}

export function isLayerAssetLocked(panel, layer) {
  if (!layer || layer.type !== 'character') return false;
  const hasAsset = Boolean(layer.asset) || (layer.source === 'primary' && Boolean(panel?.asset?.file));
  if (!hasAsset) return false;
  if (typeof layer.asset_locked === 'boolean') return layer.asset_locked;
  // Legacy migration fallback ONLY when asset_locked is absent
  if (layer.source === 'primary' && panel?.asset?.locked === true) return true;
  return layer.locked === true;
}

export function migrateMasterLayerLocks(master) {
  if (!master || !Array.isArray(master.pages)) return { master, migratedCount: 0 };
  let migratedCount = 0;
  for (const page of master.pages) {
    for (const panel of page.panels ?? []) {
      if (!Array.isArray(panel.layers)) continue;
      for (const layer of panel.layers) {
        if (!layer || layer.type !== 'character') continue;
        if (typeof layer.asset_locked !== 'boolean') {
          layer.asset_locked = isLayerAssetLocked(panel, layer);
          migratedCount += 1;
        }
      }
    }
  }
  return { master, migratedCount };
}

export function panelLayers(panel) {
  if(Array.isArray(panel.layers)&&panel.layers.length) {
    return panel.layers.map(layer => ({
      ...layer,
      clip: layer.clip ?? (layer.transform?.z < 0 ? 'page' : 'panel'),
      locked: Boolean(layer.locked),
      ...(layer.type === 'character' ? { asset_locked: isLayerAssetLocked(panel, layer) } : {})
    }));
  }
  const bgTransform = panel.background?.transform ?? {x:0, y:0, scale:1, flip:false, z:0};
  if (panel.no_figures) {
    return [
      {id:'background',type:'background',transform:bgTransform,clip:'panel'}
    ];
  }
  const charZ = panel.layout?.z ?? 1;
  return [
    {id:'background',type:'background',transform:bgTransform,clip:'panel'},
    {id:'character_primary',type:'character',character_id:panel.visual?.character,source:'primary',asset:null,transform:{x:panel.layout?.x??.5,y:panel.layout?.y??0,scale:panel.layout?.scale??1,flip:panel.layout?.flip??false,z:charZ},clip:charZ<0?'page':'panel',locked:Boolean(panel.layout?.locked),asset_locked:Boolean(panel.asset?.locked&&panel.asset?.file)}
  ];
}

export function downstream(stage, panel=null) {
  const affected=new Set([stage]);
  for(const current of STAGES) {
    const deps = panel ? depsFor(panel, current) : DEPS[current];
    if(deps.some(dep=>affected.has(dep)))affected.add(current);
  }
  return [...affected];
}

export function stableJSON(value) {
  if(Array.isArray(value))return `[${value.map(stableJSON).join(',')}]`;
  if(value&&typeof value==='object')return `{${Object.keys(value).sort().filter(k=>value[k]!==undefined).map(k=>JSON.stringify(k)+':'+stableJSON(value[k])).join(',')}}`;
  return JSON.stringify(value??null);
}

export function stageInput(master,page,panel,stage,settings={}) {
  const scene=master.scenes.find(s=>s.id===page.scene_id);
  const character=master.characters.find(c=>c.id===panel.visual?.character);
  switch(stage) {
    case 'script': {
      const inp = {direction:panel.direction,scene:scene?.direction};
      if(typeof panel.direction_request==='string'&&panel.direction_request.trim()!=='')inp.direction_request=panel.direction_request.trim();
      return inp;
    }
    case 'visual': {
      if (panel.no_figures) return null;
      const inp = {character,shot:panel.visual.shot,pose:panel.visual.pose,expression:panel.visual.expression,prompt:panel.visual.prompt,style:master.style.visual};
      if (typeof panel.direction_request==='string'&&panel.direction_request.trim()!=='') {
        inp.direction_request = panel.direction_request.trim();
      }
      if (panel.human_name_override?.visual_prompt) {
        inp.human_name_override = { visual_prompt: panel.human_name_override.visual_prompt };
      }
      const refMeta = stageReferenceMetadata(panel, { includePathAndHash: false });
      if (refMeta) inp.reference_assets = refMeta;
      return inp;
    }
    case 'raw': {
      if (panel.no_figures) return null;
      const inp = {seed:panel.visual.seed,model:panel.visual.model,width:panel.visual.width,height:panel.visual.height,parameters:panel.visual.parameters,references:panel.visual.references,adapter:settings.mode,workflow:settings.workflows?.raw};
      if (panel.human_name_override) {
        inp.human_name_override = {
          image_path: panel.human_name_override.image_path,
          ...(panel.human_name_override.image_sha256 ? { image_sha256: panel.human_name_override.image_sha256 } : {})
        };
      }
      const refMeta = stageReferenceMetadata(panel, { includePathAndHash: true });
      if (refMeta) inp.reference_assets = refMeta;
      return inp;
    }
    case 'line':
      if (panel.no_figures) return null;
      return {line:panel.line,adapter:settings.mode,workflow:settings.workflows?.line};
    case 'segment':
      if (panel.no_figures) return null;
      return panel.asset?.locked ? {manual:panel.asset} : {segment:panel.segment,adapter:settings.mode,workflow:settings.workflows?.segment};
    case 'bg_shot': {
      if (panel.background?.type !== 'scene3d') return null;
      const sbg = panel.background.scene;
      const asset = master.scene_assets?.find(a => a.id === sbg.asset_id);
      const rev = asset?.revisions?.find(r => r.scene_rev === sbg.scene_rev);
      return {
        asset_id: sbg.asset_id,
        scene_rev: sbg.scene_rev,
        artifact_sha256: rev?.artifact_sha256,
        camera: sbg.camera,
        mode: settings.mode
      };
    }
    case 'bg_style': {
      if (panel.background?.type !== 'scene3d') return null;
      const sbg = panel.background.scene;
      return {
        style_id: sbg.style.id,
        seed: sbg.style.seed,
        mode: settings.mode
      };
    }
    case 'background': {
      if (panel.background?.type === 'scene3d') {
        if (panel.background.scene?.lock) {
          return { manual: panel.background.scene.lock };
        }
        return { type: 'scene3d' };
      }
      // P-24: 配置transformを分離し、transform変更だけでComfyUIを再実行させない
      const bg = { ...panel.background };
      delete bg.transform;
      return { background: bg, adapter: settings.mode, workflow: settings.workflows?.background };
    }
    case 'layout': {
      const input = {
        ...(page.composition===undefined?{}:{composition:page.composition}),
        layout_id: page.layout_id,
        layout: panel.layout,
        layers: panel.layers,
        background_transform: panel.background?.transform,
        legacy_effect: typeof panel.effects==='string'?panel.effects:undefined,
        balloons: panel.dialogue.map(d=>({id:d.id,balloon:d.balloon})),
        sfx: (panel.sfx??[]).map(s=>({id:s.id,x:s.x,y:s.y,w:s.w,h:s.h,rotation:s.rotation})),
        manual_override: panel.manual_override
      };
      if (panel.bleed) input.bleed = panel.bleed;
      if (page.trim) input.trim = page.trim;
      if (page.bleed_mm !== undefined) input.bleed_mm = page.bleed_mm;
      if (panel.screen_text?.length) input.screen_text_pos = panel.screen_text.map(t => ({ id: t.id, anchor: t.anchor, rect: t.rect, quad: t.quad, rotation: t.rotation }));
      return input;
    }
    case 'text': {
      const input = {
        dialogue: panel.dialogue.map(({direction_note:_,...rest})=>rest),
        sfx: (panel.sfx??[]).map(({id,text,image,font_family,color,font_size,font_weight})=>({id,text,image,font_family,color,...(font_size!==undefined?{font_size}:{}),...(font_weight!==undefined?{font_weight}:{})})),
        style: master.style.text,
        locales: Object.fromEntries(Object.entries(master.locales??{}).map(([language,map])=>[language,Object.fromEntries([...panel.dialogue,...(panel.sfx??[])].filter(item=>map[item.id]!==undefined).map(item=>[item.id,map[item.id]]))]))
      };
      if (panel.screen_text?.length) {
        input.screen_text = panel.screen_text.map(t => ({ id: t.id, text: t.text, font_family: t.font_family, font_size: t.font_size, color: t.color }));
      }
      return input;
    }
    case 'web':return {motion:panel.motion??[],effects:Array.isArray(panel.effects)?panel.effects:[]};
    case 'render':return {renderer_version:3,pageSize:master.page_size};
  }
}

const required=(value,message)=>{if(!value)throw new Error(message);};
const finite=(v,min,max)=>typeof v==='number'&&Number.isFinite(v)&&v>=min&&v<=max;

export function validateMaster(master) {
  required(master?.schema_version==='1.0'||master?.schema_version==='1.1','schema_version は "1.0" または "1.1" が必要です');
  required(typeof master.title==='string'&&master.title.trim(),'作品タイトルが必要です');
  required(Array.isArray(master.pages)&&master.pages.length>0&&master.pages.length<=200,'pages は1〜200ページにしてください');
  required(Array.isArray(master.scenes)&&Array.isArray(master.characters),'scenes / characters が必要です');
  required(master.style?.visual&&master.style?.text,'style.visual / style.text が必要です');
  required(finite(master.style.text.font_size,8,80)&&finite(master.style.text.line_height,1,3),'文字サイズ・行間が範囲外です');
  if(master.style.text.font_weight!==undefined)required(finite(master.style.text.font_weight,100,900),'文字の太さは100〜900で指定してください');
  required(['serif','sans-serif'].includes(master.style.text.font_family),'font_familyはserif / sans-serifで指定してください');
  if(master.locales!==undefined){required(master.locales&&typeof master.locales==='object'&&!Array.isArray(master.locales),'localesは言語コードをキーにしたオブジェクトにしてください');for(const map of Object.values(master.locales)){required(map&&typeof map==='object'&&!Array.isArray(map)&&Object.values(map).every(text=>typeof text==='string'),'翻訳はdialogue IDをキーにした文字列にしてください');}}
  required(finite(master.page_size?.width,200,4000)&&finite(master.page_size?.height,200,6000),'page_size は width / height が必要です');

  // V-01: v0.3機能チェック用フラグ
  let usesV03 = false;
  if (Array.isArray(master.scene_assets) && master.scene_assets.length > 0) usesV03 = true;

  const ids=new Set(),identifier=(id)=>{required(typeof id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(id),'IDは英数字・_・-の1〜80文字にしてください');required(!ids.has(id),`ID重複: ${id}`);ids.add(id);};
  for(const c of master.characters){identifier(c.id);required(typeof c.name==='string'&&typeof c.prompt==='string','キャラクターにname / promptが必要です');}
  for(const s of master.scenes){identifier(s.id);required(typeof s.direction==='string','シーンにdirectionが必要です');}

  // scene_assets の検証（V-02, V-03, V-07）
  const sceneAssetMap = new Map();
  if (master.scene_assets !== undefined) {
    required(Array.isArray(master.scene_assets) && master.scene_assets.length <= 200, 'scene_assetsは200件以内の配列にしてください');
    for (const sa of master.scene_assets) {
      identifier(sa.id);
      required(sa.source_image && typeof sa.source_image.file === 'string' && /^[a-f0-9]{64}$/.test(sa.source_image.sha256 ?? ''), 'scene_asset に有効な source_image が必要です');
      required(sa.generator && typeof sa.generator.adapter === 'string' && typeof sa.generator.model_version === 'string', 'scene_asset に generator が必要です');
      
      // V-07: 秘密情報の混入禁止
      if (sa.generator.params && typeof sa.generator.params === 'object') {
        for (const k of Object.keys(sa.generator.params)) {
          required(!/key|token|secret|password|credential/i.test(k), `generator.params に秘密情報キーワード "${k}" は使用できません`);
        }
      }
      required(typeof sa.locked === 'boolean', 'scene_asset に locked (boolean) が必要です');

      // V-02: revisions の scene_rev 単調増加・一意性
      required(Array.isArray(sa.revisions), 'scene_asset に revisions 配列が必要です');
      const revNumbers = new Set();
      let lastRev = 0;
      for (const rev of sa.revisions) {
        required(Number.isInteger(rev.scene_rev) && rev.scene_rev > lastRev, `revisions[].scene_rev は正の整数で狭義増加する必要があります: ${rev.scene_rev}`);
        lastRev = rev.scene_rev;
        revNumbers.add(rev.scene_rev);
        required(/^[a-f0-9]{64}$/.test(rev.artifact_sha256 ?? ''), 'revision に artifact_sha256 が必要です');
        required(rev.artifact_format === '3dgs_ply', 'artifact_format は "3dgs_ply" にしてください');
        required(rev.frame_spec === 'mgf-frame-1', 'frame_spec は "mgf-frame-1" にしてください');
        required(finite(rev.home_fov_y_deg, 10, 120), 'home_fov_y_deg は 10〜120 の範囲にしてください');
        required(Array.isArray(rev.norm_matrix) && rev.norm_matrix.length === 16, 'norm_matrix は要素数16の配列が必要です');
      }

      // V-03: active_rev の存在チェック
      if (sa.revisions.length === 0) {
        required(sa.active_rev === null, 'revisionsが空のとき active_rev は null にしてください');
      } else {
        required(revNumbers.has(sa.active_rev), `active_rev (${sa.active_rev}) が revisions に存在しません`);
      }
      sceneAssetMap.set(sa.id, sa);
    }
  }

  for(const page of master.pages) {
    identifier(page.id);required(LAYOUTS[page.layout_id],`未知のコマ割り: ${page.layout_id}`);
    required(master.scenes.some(s=>s.id===page.scene_id),`シーンが見つかりません: ${page.scene_id}`);
    required(Array.isArray(page.panels)&&page.panels.length>0&&page.panels.length<=20,'各ページは1〜20コマにしてください');
    required(page.layout_id==='custom'||page.panels.length===LAYOUTS[page.layout_id].slots.length,'定型コマ割りとコマ数が一致しません。コマ数を変える場合は追加・削除またはカスタムを使ってください');

    if (page.trim !== undefined) {
      usesV03 = true;
      required(finite(page.trim.margin_top, 0, 500) && finite(page.trim.margin_bottom, 0, 500) &&
               finite(page.trim.margin_inside, 0, 500) && finite(page.trim.margin_outside, 0, 500), 'page.trim のマージン値が範囲外です');
    }
    if (page.bleed_mm !== undefined) {
      usesV03 = true;
      required(finite(page.bleed_mm, 0, 50), 'page.bleed_mm は 0〜50 にしてください');
    }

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
      validatePanelReferenceAssets(panel, required);
      identifier(panel.id);required(typeof panel.direction==='string','コマにdirectionが必要です');
      if(panel.direction_note!==undefined)required(typeof panel.direction_note==='string'&&panel.direction_note.length<=2000,'コマの演出意図（制作メモ）は2000文字以内の文字列にしてください');
      if (panel.direction_request!==undefined)required(typeof panel.direction_request==='string'&&panel.direction_request.length<=2000,'コマの追加演出指示（direction_request）は2000文字以内の文字列にしてください');
      if (panel.staging_mode !== undefined) required(['direction_first', 'pose_first'].includes(panel.staging_mode), `staging_mode が不正です: ${panel.staging_mode}`);
      if (panel.coupling_mode !== undefined) required(['separated', 'coupled'].includes(panel.coupling_mode), `coupling_mode が不正です: ${panel.coupling_mode}`);
      if (panel.previs_scope !== undefined) required(['none', 'single', 'group'].includes(panel.previs_scope), `previs_scope が不正です: ${panel.previs_scope}`);
      if (panel.interaction_type !== undefined) required(typeof panel.interaction_type === 'string' && panel.interaction_type.trim() && panel.interaction_type.length <= 80, 'interaction_type は1〜80文字の文字列にしてください');
      if (panel.requires_previs !== undefined) required(typeof panel.requires_previs === 'boolean', 'requires_previs はbooleanにしてください');
      if (panel.line_style !== undefined) required(['normal', 'detailed'].includes(panel.line_style), `line_style が不正です: ${panel.line_style}`);
      if (panel.layer_prompts !== undefined) {
        required(panel.layer_prompts && typeof panel.layer_prompts === 'object' && !Array.isArray(panel.layer_prompts), 'layer_prompts はオブジェクトで指定してください');
        const lpKeys = Object.keys(panel.layer_prompts);
        required(lpKeys.length <= 20, 'layer_prompts は20件以内にしてください');
        for (const cid of lpKeys) {
          required(/^[a-zA-Z0-9_-]{1,80}$/.test(cid) && master.characters.some(c => c.id === cid), `layer_prompts の人物が見つかりません: ${cid}`);
          required(typeof panel.layer_prompts[cid] === 'string' && panel.layer_prompts[cid].length <= 2000, `layer_prompts.${cid} は2000文字以内の文字列にしてください`);
        }
      }
      if (panel.character_ids !== undefined) {
        required(Array.isArray(panel.character_ids) && panel.character_ids.length <= 20, 'character_ids は20件以内の配列にしてください');
        const seenCharIds = new Set();
        for (const cid of panel.character_ids) {
          required(typeof cid === 'string' && /^[a-zA-Z0-9_-]{1,80}$/.test(cid), `character_ids のIDが不正です: ${cid}`);
          required(!seenCharIds.has(cid), `character_ids に重複があります: ${cid}`);
          seenCharIds.add(cid);
          required(master.characters.some(c => c.id === cid), `character_ids の人物が見つかりません: ${cid}`);
        }
        if (panel.no_figures === true) {
          required(panel.character_ids.length === 0, 'no_figures: true のコマに character_ids は指定できません');
        }
      }

      if (panel.human_name_override !== undefined) {
        const hno = panel.human_name_override;
        required(hno && typeof hno === 'object' && !Array.isArray(hno), 'human_name_override はオブジェクトで指定してください');
        required(typeof hno.image_path === 'string' && /^master\/overrides\/[a-zA-Z0-9_-]+\/[a-zA-Z0-9_.-]+\.(png|jpg|jpeg|webp)$/.test(hno.image_path), 'human_name_override.image_path は "master/overrides/<panel_id>/<file>.(png|jpg|jpeg|webp)" 形式で指定してください');
        required(!hno.image_path.includes('..'), 'human_name_override.image_path に ".." は使用できません');
        if (hno.reference_scope !== undefined) {
          required(hno.reference_scope === 'panel', 'human_name_override.reference_scope は "panel" のみ許可されます');
        }
        required(typeof hno.visual_prompt === 'string' && hno.visual_prompt.trim() && hno.visual_prompt.length <= 2000, 'human_name_override.visual_prompt は2000文字以内の文字列が必要です');
        if (hno.issue_type !== undefined) {
          required(['staging_and_pacing', 'composition_balance', 'acting_emotion', 'dialogue_density', 'camera_angle', 'other'].includes(hno.issue_type), 'human_name_override.issue_type が不正です');
        }
        if (hno.reason !== undefined) {
          required(typeof hno.reason === 'string' && hno.reason.length <= 1000, 'human_name_override.reason は1000文字以内の文字列にしてください');
        }
      }

      if (panel.no_figures === true) {
        usesV03 = true;
      } else {
        required(master.characters.some(c=>c.id===panel.visual?.character),`人物が見つかりません: ${panel.visual?.character}`);
        required(['shot','pose','expression','prompt','model'].every(k=>typeof panel.visual[k]==='string'),'visual に shot / pose / expression / prompt / model が必要です');
        required(Number.isSafeInteger(panel.visual.seed)&&panel.visual.seed>=0,'seedは0以上の安全な整数にしてください');
        required(Number.isInteger(panel.visual.width)&&Number.isInteger(panel.visual.height)&&finite(panel.visual.width,64,4096)&&finite(panel.visual.height,64,4096),'生成サイズは64〜4096pxの整数にしてください');
        required(finite(panel.line?.width,.2,4),'線幅は0.2〜4にしてください');
        required(typeof panel.segment?.target==='string'&&typeof panel.segment.invert==='boolean'&&finite(panel.segment.feather,0,20),'segment に target / invert / feather が必要です');
      }

      required(finite(panel.layout?.x,-2,2)&&finite(panel.layout.y,-2,2)&&finite(panel.layout.scale,.1,5)&&typeof panel.layout.flip==='boolean','人物配置の数値が範囲外です');
      required(Number.isInteger(panel.layout.slot)&&panel.layout.slot>=1&&!slots.has(panel.layout.slot),'slotは重複のない1以上の整数にしてください');slots.add(panel.layout.slot);
      if(page.layout_id!=='custom')required(panel.layout.slot<=page.panels.length,'slotがコマ数を超えています');
      const rect=panelRect(page,panel);if(page.composition===undefined)required(rect&&['x','y','w','h'].every(k=>finite(rect[k],0,1))&&rect.w>0&&rect.h>0&&rect.x+rect.w<=1.001&&rect.y+rect.h<=1.001,'コマの矩形はページ内の0〜1で指定してください');

      // V-09: bleed検証
      if (panel.bleed !== undefined) {
        usesV03 = true;
        required(Array.isArray(panel.bleed) && panel.bleed.length <= 4, 'bleed は配列で指定してください');
        required(page.trim !== undefined, 'bleed を指定する場合は page.trim が必要です（余白0時はbleed不可）');
      }

      required(ALL_BACKGROUND_TYPES.includes(panel.background?.type),'背景タイプが不正です');
      if (panel.background?.type === 'scene3d') {
        usesV03 = true;
        required(panel.background.file === undefined, 'scene3d では file を指定できません');
        required(panel.background.prompt === undefined, 'scene3d では prompt を指定できません');
        required(panel.background.options === undefined, 'scene3d では options を指定できません');
        required(!panel.background.composite, 'scene3d では composite を指定できません');
        required(panel.background.scene, 'scene3d には scene オブジェクトが必要です');
        
        // V-04: asset_id と scene_rev の検証
        const sbg = panel.background.scene;
        const targetAsset = sceneAssetMap.get(sbg.asset_id);
        required(targetAsset, `scene_asset が見つかりません: ${sbg.asset_id}`);
        required(targetAsset.revisions.some(r => r.scene_rev === sbg.scene_rev), `指定された scene_rev (${sbg.scene_rev}) が scene_asset (${sbg.asset_id}) に存在しません`);

        // V-05: カメラクォータニオンの正規化検証
        const cam = sbg.camera;
        required(cam && cam.spec === 'mgf-camera-1', 'camera に spec: "mgf-camera-1" が必要です');
        required(Array.isArray(cam.rotation) && cam.rotation.length === 4, 'camera.rotation は4要素のクォータニオンが必要です');
        const [rx, ry, rz, rw] = cam.rotation;
        required(rw >= 0, `クォータニオンの w は 0 以上にしてください: ${rw}`);
        const norm = Math.hypot(rx, ry, rz, rw);
        required(Math.abs(norm - 1.0) < 1e-3, `クォータニオンが単位長ではありません (norm: ${norm})`);
        
        // V-06: near < far
        const near = cam.near ?? 0.01;
        const far = cam.far ?? 1000;
        required(near < far, `near (${near}) は far (${far}) より小さくしてください`);

        // V-12: scene.lock の検証
        if (sbg.lock) {
          required(typeof sbg.lock.file === 'string' && /^[a-f0-9]{64}$/.test(sbg.lock.sha256 ?? ''), 'scene.lock の形式が不正です');
        }
      } else {
        required(panel.background.scene === undefined, 'scene は background.type: "scene3d" 以外では指定できません');
        if(panel.background.composite!==undefined)required(typeof panel.background.composite==='boolean'&&(!panel.background.composite||panel.background.type==='image'&&/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(panel.background.file??'')),'完成コマ画像にはcomposite: trueと読み込み済みPNGが必要です');
        if(panel.background.type==='image')required(/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(panel.background.file??'')||typeof panel.background.prompt==='string'&&panel.background.prompt.trim(),'背景画像にはPNGパスまたは生成プロンプトを指定してください');
      }

      if(panel.background.options!==undefined){
        const bo=panel.background.options;
        const allowedKeys=new Set(['density','scale','angle','invert','palette','center','cutout','cutout_radius','cutout_scale','seed']);
        required(bo&&typeof bo==='object'&&!Array.isArray(bo),'background.options はオブジェクトで指定してください');
        for(const k of Object.keys(bo))required(allowedKeys.has(k),`background.options に未定義のキー "${k}" は指定できません`);
        if(bo.density!==undefined)required(finite(bo.density,0,1),'background.options.density は0〜1にしてください');
        if(bo.scale!==undefined)required(finite(bo.scale,.25,4),'background.options.scale は0.25〜4にしてください');
        if(bo.angle!==undefined)required(finite(bo.angle,-180,180),'background.options.angle は-180〜180にしてください');
        if(bo.invert!==undefined)required(typeof bo.invert==='boolean','background.options.invert はbooleanにしてください');
        if(bo.palette!==undefined)required(Boolean(BACKGROUND_PALETTES[bo.palette]),'background.options.palette が不正です');
        if(bo.center!==undefined){
          required(bo.center&&typeof bo.center==='object'&&!Array.isArray(bo.center),'background.options.center はオブジェクトで指定してください');
          for(const ck of Object.keys(bo.center))required(ck==='x'||ck==='y','background.options.center にx/y以外は指定できません');
          required(finite(bo.center.x,-0.5,1.5)&&finite(bo.center.y,-0.5,1.5),'background.options.center は -0.5〜1.5 の範囲にしてください');
        }
        if(bo.cutout!==undefined)required(CUTOUT_MODES.some(([id])=>id===bo.cutout),'background.options.cutout が不正です');
        if(bo.cutout_radius!==undefined)required(finite(bo.cutout_radius,0.05,1),'background.options.cutout_radius は0.05〜1にしてください');
        if(bo.cutout_scale!==undefined)required(finite(bo.cutout_scale,0.25,4),'background.options.cutout_scale は0.25〜4にしてください');
        if(bo.seed!==undefined)required(Number.isInteger(bo.seed)&&bo.seed>=0&&bo.seed<=999999,'background.options.seed は0〜999999の整数にしてください');
      }

      if(panel.background.transform!==undefined){const bt=panel.background.transform;required(bt&&finite(bt.x,-2,2)&&finite(bt.y,-2,2)&&finite(bt.scale,.1,5)&&typeof bt.flip==='boolean','background.transformが範囲外です');if(bt.z!==undefined)required(finite(bt.z,-10,50),'background.transform.zが範囲外です');}
      required(panel.effects===undefined||typeof panel.effects==='string'&&['none','speed','focus','tone'].includes(panel.effects)||Array.isArray(panel.effects),'effectsは旧形式の文字列または配列にしてください');
      
      if(Array.isArray(panel.layers)) {
        required(panel.layers.length<=20,'layersは20件以内にしてください');const layerIds=new Set();
        for(const layer of panel.layers) {
          required(typeof layer.id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(layer.id)&&!layerIds.has(layer.id),'layer IDはコマ内で一意な英数字にしてください');layerIds.add(layer.id);
          required(['background','character'].includes(layer.type),'layer.typeはbackground / characterにしてください');
          
          // V-08: no_figures 時の character レイヤー禁止
          if (panel.no_figures === true) {
            required(layer.type !== 'character', 'no_figures: true のコマに character レイヤーは配置できません');
          }

          // V-10: layers[].clip
          if (layer.clip !== undefined) {
            if (layer.clip !== 'panel') {
              usesV03 = true;
            }
            required(['panel', 'page', 'bleed'].includes(layer.clip), 'clip は panel / page / bleed にしてください');
            if (layer.type === 'background') {
              required(layer.clip === 'panel', 'background レイヤーの clip は "panel" のみ許可されます');
            }
          }

          if(layer.transform!==undefined){const t=layer.transform;required(t&&finite(t.x,-2,2)&&finite(t.y,-2,2)&&finite(t.scale,.1,5)&&typeof t.flip==='boolean','layer.transformが範囲外です');if(t.z!==undefined)required(finite(t.z,-10,50),'layer.transform.zが範囲外です');}
          if(layer.locked!==undefined)required(typeof layer.locked==='boolean','layer.lockedはbooleanにしてください');
          if(layer.asset_locked!==undefined)required(typeof layer.asset_locked==='boolean','layer.asset_lockedはbooleanにしてください');
          if(layer.frame_aligned!==undefined)required(typeof layer.frame_aligned==='boolean','layer.frame_alignedはbooleanにしてください');
          if(layer.has_occlusion!==undefined)required(typeof layer.has_occlusion==='boolean','layer.has_occlusionはbooleanにしてください');
          if(layer.occlusion_restored!==undefined)required(typeof layer.occlusion_restored==='boolean','layer.occlusion_restoredはbooleanにしてください');
          if(layer.group_id!==undefined)required(typeof layer.group_id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(layer.group_id),'layer.group_idが不正です');
          if(layer.type==='character') {
            required(master.characters.some(c=>c.id===(layer.character_id??panel.visual?.character)),'layerの人物が見つかりません');
            required(['primary','manual'].includes(layer.source??'manual'),'layer.sourceはprimary / manualにしてください');
            if(layer.asset!==null&&layer.asset!==undefined)required(/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(layer.asset),'layer.assetは読み込み済みPNGにしてください');
            if(layer.asset_locked===true)required(Boolean(layer.asset)||(layer.source==='primary'&&Boolean(panel.asset?.file)),'再生成保護する人物レイヤーには素材ファイルが必要です');
            const t=layer.transform;required(t,'character layerにtransformが必要です');
          }
        }
      }

      // V-11: screen_text の検証
      if (panel.screen_text !== undefined) {
        usesV03 = true;
        required(Array.isArray(panel.screen_text) && panel.screen_text.length <= 20, 'screen_text は20件以内の配列にしてください');
        for (const st of panel.screen_text) {
          identifier(st.id);
          required(typeof st.text === 'string' && st.text.length <= 200, 'screen_text は200文字以内にしてください');
          required(['panel', 'scene'].includes(st.anchor), 'screen_text.anchor は panel / scene にしてください');
          if (st.anchor === 'scene') {
            required(panel.background?.type === 'scene3d', 'anchor: "scene" は scene3d のコマでのみ使用できます');
            required(Array.isArray(st.quad) && st.quad.length === 4, 'anchor: "scene" には4頂点の quad が必要です');
          } else {
            required(st.rect && finite(st.rect.x, -2, 2) && finite(st.rect.y, -2, 2) && finite(st.rect.w, .01, 2) && finite(st.rect.h, .01, 2), 'screen_text.rect の座標が範囲外です');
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
      if (!panel.no_figures) {
        if(panel.asset?.file)required(/^\/assets\/[a-zA-Z0-9_.-]+\.png$/.test(panel.asset.file),'asset.fileは読み込み済みPNGのパスが必要です');
        required(panel.asset&&['manual','generated'].includes(panel.asset.source)&&typeof panel.asset.locked==='boolean'&&(panel.asset.file===null||typeof panel.asset.file==='string'),'asset に source / locked / file が必要です');
        required(!panel.asset?.locked||panel.asset?.file,'ロックする素材ファイルが必要です');
      }
    }
  }

  // V-01: v0.3機能を使っているのに schema_version が 1.0 の場合は拒否
  if (usesV03 && master.schema_version === '1.0') {
    throw new Error('v0.3機能の使用には schema_version "1.1" が必要です');
  }

  return master;
}
