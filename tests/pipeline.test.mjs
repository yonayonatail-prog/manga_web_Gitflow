import { computePanelGeometry } from '../shared/panel-geometry.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { crc32, inspectPNG, demoCut } from '../server/png.mjs';
import { zip } from '../server/zip.mjs';
import { textTokens, verticalColumns } from '../shared/renderer.mjs';
import { validateMaster, stageInput, panelLayers, staticEffect, LAYOUTS } from '../shared/model.mjs';
import { readFile } from 'node:fs/promises';
const sample=JSON.parse(await readFile(new URL('../examples/master.json',import.meta.url),'utf8'));
test('Python pipeline: partial rebuild, locked assets, authoring, failures, source integrity',()=>{
  const bundled=process.env.USERPROFILE&&join(process.env.USERPROFILE,'.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe');
  const python=process.env.PYTHON??(bundled&&existsSync(bundled)?bundled:process.platform==='win32'?'python':'python3');
  const result=spawnSync(python,['tests/pipeline_test.py'],{encoding:'utf8',env:{...process.env,PYTHONIOENCODING:'utf-8'}});
  assert.equal(result.status,0,result.stderr+'\n'+result.stdout);console.log(result.stderr.trim());
});
test('RGBA fixture and PNG header carry transparency',()=>{
  const cut=demoCut(sample.pages[0].panels[0]);assert.deepEqual(inspectPNG(cut.image),{width:480,height:640,color:6});
});
test('ZIP export writes valid CRC and directory offsets',()=>{
  const content=Buffer.from('manga'),archive=zip({'master.json':content});
  assert.equal(archive.readUInt32LE(0),0x04034b50);assert.equal(archive.readUInt32LE(14),crc32(content));
  const offset=archive.readUInt32LE(archive.length-6);assert.equal(archive.readUInt32LE(offset),0x02014b50);
});
test('Vertical layout preserves ruby and avoids forbidden line starts',()=>{
  const tokens=textTokens('｜結衣《ゆい》、ねえ。');assert.deepEqual(tokens[0],{text:'結衣',ruby:'ゆい'});
  const columns=verticalColumns(textTokens('あいう、えお。'),3);assert.equal(columns[0].map(t=>t.text).join(''),'あいう、');assert.equal(columns[1][0].text,'え');
});
test('Composite panel image is a validated background dependency',()=>{
  const master=structuredClone(sample),page=master.pages[0],panel=page.panels[0];
  panel.background={type:'image',file:'/assets/gemini_complete.png',composite:true};
  assert.doesNotThrow(()=>validateMaster(master));
  assert.equal(stageInput(master,page,panel,'background',{}).background.composite,true);
  const invalid=structuredClone(master);delete invalid.pages[0].panels[0].background.file;
  assert.throws(()=>validateMaster(invalid),/完成コマ画像/);
});
test('Layer documents, motion, effects, balloon tails and translated SFX remain optional',()=>{
  const legacy=structuredClone(sample),page=legacy.pages[0],panel=page.panels[0];
  assert.equal(panelLayers(panel).filter(layer=>layer.type==='character').length,1);
  assert.equal(staticEffect(panel),'none');
  assert.ok(LAYOUTS['2_columns']);assert.ok(LAYOUTS['3_columns']);
  panel.layers=[
    {id:'background',type:'background'},
    {id:'character_primary',type:'character',character_id:'yui',source:'primary',asset:null,transform:{x:.52,y:-.22,scale:1.15,flip:false}},
    {id:'character_ren',type:'character',character_id:'ren',source:'manual',asset:'/assets/ren_extra.png',transform:{x:.25,y:0,scale:.9,flip:true}}
  ];
  panel.motion=[{id:'motion_breath',target:'character_primary',preset:'breathing',duration:2400,loop:true}];
  panel.effects=[{id:'effect_focus',preset:'focus',intensity:.7,center:{x:.4,y:.6}},{id:'effect_dust',preset:'dust',intensity:.3,center:{x:.5,y:.5}}];
  panel.dialogue[0].balloon.tail={x:.45,y:.75};
  panel.sfx=[{id:'sfx_don',text:'ドン',image:null,x:.05,y:.12,w:.3,h:.2,rotation:-8,font_family:'rock',color:'#222'}];
  legacy.locales??={};legacy.locales.en??={};legacy.locales.en.sfx_don='BOOM';
  assert.doesNotThrow(()=>validateMaster(legacy));
  assert.deepEqual(stageInput(legacy,page,panel,'web',{}),{motion:panel.motion,effects:panel.effects});
  assert.equal(stageInput(legacy,page,panel,'text',{}).locales.en.sfx_don,'BOOM');
});
test('Wide column layouts collapse to ordered single-column panels on phones',async()=>{
  const css=await readFile(new URL('../public/manga.css',import.meta.url),'utf8');
  assert.deepEqual(LAYOUTS['2_columns'].slots.map(slot=>slot.x),[.51,0]);
  assert.deepEqual(LAYOUTS['3_columns'].slots.map(slot=>slot.x),[.68,.34,0]);
  assert.match(css,/@media\(max-width:600px\).*\.manga-reader \.manga-page:not\(\.manga-composition\)\{[^}]*display:grid/s);
  assert.match(css,/@media\(max-width:600px\).*\.manga-reader \.manga-page:not\(\.manga-composition\) \.manga-panel\{[^}]*position:relative;[^}]*width:100%!important/s);
});

test('composition clips diagonal and nested panels with a perpendicular gutter',()=>{
  const leaf=panel_id=>({t:'leaf',panel_id});
  const tree={t:'split',dir:'h',a:.25,b:.75,c:[leaf('top'),{t:'split',dir:'v',a:.5,b:.5,c:[leaf('left'),leaf('right')]}]};
  const composition={tree,gutter_px:10};
  const size={width:200,height:200}, ids=['right','top','left'];
  const copy=structuredClone(composition);
  const result=computePanelGeometry(composition,size,ids);
  assert.deepEqual(composition,copy);
  const top=result.get('top').points;
  assert.ok(top.some(([x,y])=>x===0 && Math.abs(y-(50-5*Math.hypot(1,.5)))<1e-8));
  const {bounds:left}=result.get('left'), {bounds:right}=result.get('right');
  assert.equal(right.x-left.x-left.w,10);
  assert.throws(()=>computePanelGeometry(composition,size,['top','left','unknown']));
  assert.throws(()=>computePanelGeometry(composition,size,['top','left','left']));
  assert.throws(()=>computePanelGeometry({...composition,gutter_px:999},size,ids));
  assert.throws(()=>computePanelGeometry({...composition,tree:{...tree,a:2}},size,ids));
});
