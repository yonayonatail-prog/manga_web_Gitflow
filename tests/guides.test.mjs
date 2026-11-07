import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { BEGINNER_GUIDES, TECH_GUIDES, TUTORIAL_STEPS, createBrainstormPrompt, createPanelPrompt } from '../public/guides.mjs';

const sample=JSON.parse(await readFile(new URL('../examples/master.json',import.meta.url),'utf8'));

test('beginner guide covers the complete editing journey',()=>{
  assert.equal(TUTORIAL_STEPS.length,6);
  assert.deepEqual(BEGINNER_GUIDES.map(guide=>guide.id),['first-manga','brainstorm','script','images','dialogue','translate','read-export','advanced']);
  assert.ok(BEGINNER_GUIDES.every(guide=>guide.paragraphs.length>0));
});

test('technical guide documents source, dependencies, assets and real-mode operation',()=>{
  const ids=new Set(TECH_GUIDES.map(guide=>guide.id));
  for(const id of ['source','dependency-graph','asset-contract','schema','comfy','runpod','verification'])assert.ok(ids.has(id));
  const text=TECH_GUIDES.flatMap(guide=>guide.paragraphs).join('\n');
  assert.match(text,/master\/script\.json/);
  assert.match(text,/mock/);
  assert.match(text,/APIキー本体/);
});

test('external AI prompts preserve editable manga constraints',()=>{
  const brainstorm=createBrainstormPrompt(sample);
  assert.match(brainstorm,/1ページ4コマ/);
  assert.match(brainstorm,/結衣/);
  const panel=createPanelPrompt(sample,sample.pages[0],sample.pages[0].panels[1],'gemini');
  assert.match(panel,/Gemini/);
  assert.match(panel,/台詞、文字、ルビ、吹き出し/);
  assert.match(panel,/768×1024px/);
  assert.match(panel,/前のコマ/);
  assert.match(panel,/次のコマ/);
  assert.match(panel,/背景込み/);
  assert.match(panel,/JPEG／JPG/);
  assert.doesNotMatch(panel,/透過アルファチャンネル/);
  const detailed=createPanelPrompt(sample,sample.pages[0],sample.pages[0].panels[1],'detailed');
  assert.match(detailed,/透過アルファチャンネル/);
  assert.match(detailed,/PNG（RGBA）/);
  assert.match(detailed,/背景そのものは描かない/);
  const short=createPanelPrompt(sample,sample.pages[0],sample.pages[0].panels[0],'short');
  assert.match(short,/PNG（RGBA）/);
  assert.match(short,/JPEG／JPG/);
});

test('asset picker supports transparent layers and Gemini JPEG composites',async()=>{
  const html=await readFile(new URL('../public/index.html',import.meta.url),'utf8');
  const accept=html.match(/id="import-asset" accept="([^"]+)"/)?.[1]??'';
  for(const type of ['image/png','image/webp','image/gif','image/jpeg'])assert.match(accept,new RegExp(type));
});
