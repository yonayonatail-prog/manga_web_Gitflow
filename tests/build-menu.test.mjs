import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { demoCut } from '../server/png.mjs';

const sample=JSON.parse(await readFile(new URL('../examples/master.json',import.meta.url),'utf8'));
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));

test('Studio build menu: validate, plan, isolated mock/comfy, logs and missing inputs',{timeout:120000},async()=>{
  const project=await mkdtemp(join(tmpdir(),'manga-build-menu-'));
  const port=19000+Math.floor(Math.random()*5000),base=`http://127.0.0.1:${port}`;
  const child=spawn(process.execPath,['server/index.mjs'],{env:{...process.env,PORT:String(port),MANGA_PROJECT_DIR:project},windowsHide:true,stdio:['ignore','pipe','pipe']});
  let output='',error='';child.stdout.on('data',chunk=>output+=chunk);child.stderr.on('data',chunk=>error+=chunk);
  async function request(path,data){
    const response=await fetch(base+path,{method:data===undefined?'GET':'POST',headers:data===undefined?{}:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
    const result=await response.json();return {status:response.status,ok:response.ok,body:result};
  }
  async function api(path,data){const result=await request(path,data);assert.equal(result.ok,true,result.body.error);return result.body;}
  async function start(operation,extra={}){
    const result=await request('/api/build',{operation,...extra});
    assert.equal(result.status,202,result.body.error);return result.body;
  }
  async function waitForOperation(operation){
    for(let index=0;index<240;index++){
      const state=await api('/api/state');
      if(!state.job.running){assert.equal(state.job.operation,operation,'unexpected operation');return state;}
      await pause(100);
    }
    throw new Error('Operation timeout: '+operation);
  }
  try {
    for(let index=0;index<200&&!output.includes('Studio:');index++){if(child.exitCode!==null)throw new Error(error||output);await pause(100);}
    assert.ok(output.includes('Studio:'),error||output);

    let state=await api('/api/state');
    const firstHead=state.head.id,historyLength=state.history.length;
    const masterBefore=await readFile(join(project,'master/script.json'),'utf8');
    assert.equal(state.plan.dirty_count,0);

    let started=await start('validate');
    assert.equal(started.operation,'validate');
    assert.equal(started.output,'build/qa-mock');
    state=await waitForOperation('validate');
    assert.equal(state.job.outcome,'success');
    assert.equal(state.job.exit_code,0);
    assert.match(state.job.result,/Valid master pack/);
    assert.equal(await readFile(join(project,'master/script.json'),'utf8'),masterBefore);

    started=await start('rebuild');
    assert.equal(started.operation,'rebuild');
    state=await waitForOperation('rebuild');
    assert.equal(state.job.outcome,'success');
    assert.equal(state.job.exit_code,0);
    assert.equal(state.job.panel,null);
    assert.equal(JSON.parse(await readFile(join(project,'build/build_manifest.json'),'utf8')).source_revision,firstHead);
    assert.equal(state.head.id,firstHead);
    assert.equal(state.history.length,historyLength);
    const buildManifestBefore=await readFile(join(project,'build/build_manifest.json'),'utf8');

    started=await start('plan');
    assert.equal(started.output,'build');
    state=await waitForOperation('plan');
    assert.equal(state.job.outcome,'success');
    assert.equal(state.job.exit_code,0);
    assert.ok(state.job.plan?.panels?.p001_01,'plan result must contain panel stages');
    assert.equal(typeof state.job.plan.dirty_count,'number');
    assert.equal(state.job.plan.dirty_count,state.plan.dirty_count,'plan must use the normal build manifest');

    started=await start('mock');
    assert.equal(started.output,'build/qa-mock');
    const duplicate=await request('/api/build',{operation:'mock'});
    assert.ok(duplicate.status>=400,'a concurrent build must be rejected');
    assert.ok(duplicate.body.error);
    state=await waitForOperation('mock');
    assert.equal(state.job.outcome,'success');
    assert.equal(state.job.exit_code,0);
    assert.equal(state.job.output,'build/qa-mock');
    assert.equal(state.job.mode,'mock');
    assert.equal(state.job.panel,null);
    const mockManifest=JSON.parse(await readFile(join(project,'build/qa-mock/build_manifest.json'),'utf8'));
    assert.equal(mockManifest.source_revision,firstHead);
    assert.equal(await readFile(join(project,'build/build_manifest.json'),'utf8'),buildManifestBefore,'mock output must stay isolated');
    assert.equal(state.head.id,firstHead);
    assert.equal(state.history.length,historyLength);
    assert.equal(await readFile(join(project,'master/script.json'),'utf8'),masterBefore);

    started=await start('plan');
    state=await waitForOperation('plan');
    assert.equal(state.job.plan.dirty_count,state.plan.dirty_count,'QA mock must not alter the normal build plan');

    let bad=await request('/api/build',{operation:'comfy'});
    assert.equal(bad.status,400);
    assert.match(bad.body.error,/コマID/);
    bad=await request('/api/build',{operation:'comfy',panel:'not_in_master'});
    assert.equal(bad.status,400);
    assert.match(bad.body.error,/正本にありません/);
    started=await start('comfy',{panel:'p001_01'});
    assert.equal(started.output,'build/qa-comfy');
    state=await waitForOperation('comfy');
    assert.equal(state.job.outcome,'rejected');
    assert.equal(state.job.exit_code,null);
    assert.equal(state.job.panel,'p001_01');
    assert.match(state.job.error,/config\/local\.json/);
    assert.equal(existsSync(join(project,'build/qa-comfy/build_manifest.json')),false);
    assert.equal(state.head.id,firstHead);
    assert.equal(state.history.length,historyLength);
    assert.equal(await readFile(join(project,'master/script.json'),'utf8'),masterBefore);

    const writeLocalConfig=overrides=>writeFile(join(project,'config/local.json'),JSON.stringify({mode:'comfy',comfy_url:'http://127.0.0.1:8188',planner:{enabled:false},workflows:{},characters:{},...overrides},null,2));
    const inlineWorkflow=node=>({workflow:node,bindings:{},outputs:{image:'1'}});
    await mkdir(join(project,'config'),{recursive:true});
    const comfyCases=[
      [{mode:'mock'},/mode: "comfy"/],
      [{comfy_url:'http://example.com:8188'},/ローカル/],
      [{planner:{enabled:true,api_base:'http://127.0.0.1:8080/v1',model:'local'}},/planner\.enabled/],
      [{workflows:{raw:inlineWorkflow({'1':{class_type:'KSampler',inputs:{api_key:'not-a-real-key'}}}),line:inlineWorkflow({'1':{class_type:'AnyLine',inputs:{}}}),segment:inlineWorkflow({'1':{class_type:'Sam3Segmentation',inputs:{}}})}},/外部API/]
    ];
    for(const [overrides,pattern] of comfyCases){
      await writeLocalConfig(overrides);
      started=await start('comfy',{panel:'p001_01'});
      assert.equal(started.output,'build/qa-comfy');
      state=await waitForOperation('comfy');
      assert.equal(state.job.outcome,'rejected');
      assert.equal(state.job.exit_code,null);
      assert.match(state.job.error,pattern);
      assert.equal(existsSync(join(project,'build/qa-comfy/build_manifest.json')),false,'Comfy must not start or fall back');
      assert.equal(await readFile(join(project,'master/script.json'),'utf8'),masterBefore);
    }

    let logs=await api('/api/logs?target=build');
    assert.equal(logs.state,'current');
    assert.ok(logs.event_count>0);
    assert.ok(logs.events.length>0);
    logs=await api('/api/logs?target=mock');
    assert.equal(logs.state,'current');
    assert.equal(logs.source_revision,firstHead);
    assert.equal(logs.head_revision,firstHead);
    logs=await api('/api/logs?target=comfy');
    assert.equal(logs.state,'missing');
    assert.equal(logs.log_exists,false);

    state=await api('/api/state');
    state.master.pages[0].panels[0].dialogue[0].text='ビルドメニューのログ確認用に変更';
    state=await api('/api/commit',{master:state.master,message:'ログのstale確認'});
    assert.equal(state.history.length,historyLength+1);
    logs=await api('/api/logs?target=mock');
    assert.equal(logs.state,'stale');
    assert.equal(logs.head_revision,state.head.id);
    assert.match(logs.stale_reason,/source_revision/);

    const assetName='manual_build_menu_test.png';
    await mkdir(join(project,'build/assets'),{recursive:true});
    const bytes=demoCut(sample.pages[0].panels[0]).image;
    await writeFile(join(project,'build/assets',assetName),bytes);
    state=await api('/api/state');
    state.master.pages[0].panels[1].asset={source:'manual',locked:true,file:'/assets/'+assetName};
    state=await api('/api/commit',{master:state.master,message:'ロック素材を追加'});
    const assetHead=state.head.id;
    await rm(join(project,'build/assets',assetName));
    await start('mock');
    state=await waitForOperation('mock');
    assert.equal(state.job.outcome,'rejected');
    assert.equal(state.job.exit_code,null);
    assert.match(state.job.error,/必要な素材が build\/assets にありません/);
    assert.equal(JSON.parse(await readFile(join(project,'build/qa-mock/build_manifest.json'),'utf8')).source_revision,firstHead);

    await writeFile(join(project,'build/assets',assetName),bytes);
    await start('mock');
    state=await waitForOperation('mock');
    assert.equal(state.job.outcome,'success');
    assert.equal(state.job.exit_code,0);
    assert.ok(existsSync(join(project,'build/qa-mock/assets',assetName)),'locked asset must be copied into the QA output');
    const finalManifest=JSON.parse(await readFile(join(project,'build/qa-mock/build_manifest.json'),'utf8'));
    assert.equal(finalManifest.source_revision,assetHead);
    assert.equal(state.head.id,assetHead);
    assert.equal(state.history.length,historyLength+2);

    logs=await api('/api/logs?target=mock');
    assert.equal(logs.state,'current');
    assert.equal(logs.source_revision,assetHead);
  } finally {
    child.kill();await new Promise(resolve=>{if(child.exitCode!==null)resolve();else child.once('exit',resolve);});
    await rm(project,{recursive:true,force:true});
  }
});

test('Studio starts and reports missing locked inputs instead of exiting',{timeout:60000},async()=>{
  const project=await mkdtemp(join(tmpdir(),'manga-missing-input-'));
  await mkdir(join(project,'master'),{recursive:true});
  const master=structuredClone(sample);
  master.pages[0].panels[0].asset={source:'manual',locked:true,file:'/assets/does_not_exist.png'};
  const source=JSON.stringify(master,null,2);
  await writeFile(join(project,'master/script.json'),source);
  const port=24000+Math.floor(Math.random()*5000),base=`http://127.0.0.1:${port}`;
  const child=spawn(process.execPath,['server/index.mjs'],{env:{...process.env,PORT:String(port),MANGA_PROJECT_DIR:project},windowsHide:true,stdio:['ignore','pipe','pipe']});
  let output='',error='';child.stdout.on('data',chunk=>output+=chunk);child.stderr.on('data',chunk=>error+=chunk);
  async function request(path,data){
    const response=await fetch(base+path,{method:data===undefined?'GET':'POST',headers:data===undefined?{}:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
    const result=await response.json();return {status:response.status,ok:response.ok,body:result};
  }
  async function api(path,data){const result=await request(path,data);assert.equal(result.ok,true,result.body.error);return result.body;}
  async function waitForOperation(operation){
    for(let index=0;index<200;index++){
      const state=await api('/api/state');
      if(!state.job.running){assert.equal(state.job.operation,operation);return state;}
      await pause(100);
    }
    throw new Error('Operation timeout: '+operation);
  }
  try {
    for(let index=0;index<200&&!output.includes('Studio:');index++){if(child.exitCode!==null)throw new Error(error||output);await pause(100);}
    assert.ok(output.includes('Studio:'),error||output);
    assert.match(output+error,/Initial demo build failed:/);
    let state=await api('/api/state');
    assert.ok(state.head?.id);
    const sourceAfterStartup=await readFile(join(project,'master/script.json'),'utf8');
    assert.match(state.job.error,/missing locked asset|ロックされた素材がありません|does_not_exist/);
    assert.ok(state.plan.dirty_count>0);
    const logs=await api('/api/logs?target=build');
    assert.equal(logs.manifest_exists,false);
    assert.ok(logs.error);
    const started=await request('/api/build',{operation:'mock'});
    assert.equal(started.status,202,started.body.error);
    state=await waitForOperation('mock');
    assert.equal(state.job.outcome,'rejected');
    assert.match(state.job.error,/必要な素材が build\/assets にありません/);
    assert.equal(await readFile(join(project,'master/script.json'),'utf8'),sourceAfterStartup);
  } finally {
    child.kill();await new Promise(resolve=>{if(child.exitCode!==null)resolve();else child.once('exit',resolve);});
    await rm(project,{recursive:true,force:true});
  }
});
