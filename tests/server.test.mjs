import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { demoCut } from '../server/png.mjs';
import { readFile } from 'node:fs/promises';
const sample=JSON.parse(await readFile(new URL('../examples/master.json',import.meta.url),'utf8'));
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
test('Studio: durable commits, partial rebuild, asset locking, ZIP export and restore',{timeout:30000},async()=>{
  const project=await mkdtemp(join(tmpdir(),'manga-studio-'));
  const port=18000+Math.floor(Math.random()*10000),base=`http://127.0.0.1:${port}`;
  const child=spawn(process.execPath,['server/index.mjs'],{env:{...process.env,PORT:String(port),MANGA_PROJECT_DIR:project},windowsHide:true,stdio:['ignore','pipe','pipe']});
  let output='',error='';child.stdout.on('data',b=>output+=b);child.stderr.on('data',b=>error+=b);
  async function api(path,data){const res=await fetch(base+path,{method:data===undefined?'GET':'POST',headers:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});const result=await res.json();assert.equal(res.ok,true,result.error);return result;}
  async function build(data={}){await api('/api/build',data);for(let i=0;i<150;i++){await pause(100);const state=await api('/api/state');if(!state.job.running){assert.equal(state.job.error,null);return state;}}throw new Error('Build timeout');}
  try {
    for(let i=0;i<150&&!output.includes('Studio:');i++){if(child.exitCode!==null)throw new Error(error||output);await pause(100);}
    assert.ok(output.includes('Studio:'),error||output);
    let state=await api('/api/state');assert.equal(state.plan.dirty_count,0);
    const firstHead=state.head.id,firstCut=state.manifest.panels.p001_03.stages.segment.file;
    state.master.pages[0].panels[2].dialogue[0].text='わたし、ずっと好きでした。';
    state=await api('/api/commit',{master:state.master,message:'台詞の修正'});
    assert.equal(state.history.length,2);
    assert.equal(state.plan.dirty_count,2);
    state=await build({panel:'p001_03'});
    assert.equal(state.manifest.panels.p001_03.stages.segment.file,firstCut);
    assert.equal(state.plan.dirty_count,0);
    const archive=await fetch(base+'/api/export');assert.equal(archive.headers.get('content-type'),'application/zip');
    assert.equal(Buffer.from(await archive.arrayBuffer()).readUInt32LE(0),0x04034b50);
    const upload=await fetch(base+'/api/asset',{method:'POST',headers:{'Content-Type':'image/png'},body:demoCut(sample.pages[0].panels[0]).image});
    assert.equal(upload.ok,true);const asset=await upload.json();
    state.master.pages[0].panels[0].asset={source:'manual',locked:true,file:asset.file};
    state=await api('/api/commit',{master:state.master,message:'手修正カットを確定'});
    state=await build({panel:'p001_01',from:'raw',force:true});
    assert.equal(state.manifest.panels.p001_01.stages.segment.file,asset.file);
    assert.equal(state.plan.panels.p001_01.raw.status,'skipped');
    state=await api('/api/restore',{id:firstHead});
    assert.equal(state.history.length,4);assert.equal(state.head.parent,state.history[1].id);
    assert.equal(state.master.pages[0].panels[2].dialogue[0].text,sample.pages[0].panels[2].dialogue[0].text);
    assert.equal(state.plan.dirty_count,0);
    assert.equal(state.manifest.panels.p001_03.stages.segment.file,firstCut);
  } finally {
    child.kill();await new Promise(resolve=>{if(child.exitCode!==null)resolve();else child.once('exit',resolve);});
    await rm(project,{recursive:true,force:true});
  }
});
