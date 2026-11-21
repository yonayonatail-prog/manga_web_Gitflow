import { readFile, writeFile, mkdir, copyFile } from 'node:fs/promises';
import { resolve, dirname, basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';
const root=resolve(dirname(fileURLToPath(import.meta.url)),'..');
export async function exportViewer(master,manifest,assetDir,output) {
  await mkdir(output,{recursive:true});await mkdir(join(output,'assets'),{recursive:true});
  const data=JSON.parse(JSON.stringify({master,manifest}));
  for(const page of data.master?.pages??[])for(const panel of page.panels??[])for(const d of panel.dialogue??[])delete d.direction_note;
  const assetNames=new Set();
  function convert(obj){if(!obj||typeof obj!=='object')return;for(const [k,v]of Object.entries(obj)){if(typeof v==='string'&&/^\/assets\/[\w.-]+\.(png|json)$/.test(v)){assetNames.add(basename(v));obj[k]='./assets/'+basename(v);}else if(v&&typeof v==='object')convert(v);}}
  convert(data);
  for(const name of assetNames){
    const src = join(assetDir,name);
    try {
      if(name.endsWith('.json')){
        const metadata=JSON.parse(await readFile(src,'utf8'));
        convert(metadata);
        await writeFile(join(output,'assets',name),JSON.stringify(metadata,null,2));
      } else {
        await copyFile(src,join(output,'assets',name));
      }
    } catch(e) {
      if(e.code !== 'ENOENT') throw e;
    }
  }
  await Promise.all([copyFile(join(root,'shared/reference-url.mjs'),join(output,'reference-url.mjs')),copyFile(join(root,'shared/reference-assets.mjs'),join(output,'reference-assets.mjs')),copyFile(join(root,'shared/panel-geometry.mjs'),join(output,'panel-geometry.mjs')),copyFile(join(root,'shared/balloon-svg.mjs'),join(output,'balloon-svg.mjs')),copyFile(join(root,'shared/background-presets.mjs'),join(output,'background-presets.mjs')),copyFile(join(root,'shared/renderer.mjs'),join(output,'renderer.mjs')),copyFile(join(root,'shared/interactive.mjs'),join(output,'interactive.mjs')),copyFile(join(root,'shared/model.mjs'),join(output,'model.mjs')),copyFile(join(root,'public/manga.css'),join(output,'manga.css'))]);
  // Inline data avoids an extra fetch and escapes HTML script terminators.
  const payload=JSON.stringify(data).replaceAll('<','\\u003c');
  const html=`<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title></title><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Dela+Gothic+One&family=Rampart+One&family=Reggae+One&family=RocknRoll+One&display=swap"><link rel="stylesheet" href="./manga.css"><style>body{margin:0;background:#f4f2ed;color:#252525;font-family:system-ui,sans-serif}.reader-toolbar{position:relative;background:#fffefaeb;backdrop-filter:blur(10px);padding:14px 20px;display:flex;flex-wrap:wrap;gap:12px;justify-content:center;align-items:center;z-index:20;border-bottom:1px solid #dedbd4}.reader-toolbar button,.reader-toolbar select{padding:8px 12px;border:1px solid #dad6ce;background:#fffefa;border-radius:6px;color:#333;cursor:pointer}.reader-toolbar button.active{color:#fff;background:#b65038;border-color:#b65038}.reader-toolbar a{color:#777;font-size:12px}</style></head><body data-renderer="static"><header class="reader-toolbar"><select id="locale" aria-label="言語"></select><button id="layout">縦読み</button><button id="motion">▶ 動きをプレビュー</button><button id="transcript">台詞を表示・コピー</button><button id="dl-strip" title="レビュー・赤入れ用に全ページ縦連結PNGを保存">縦連結PNG保存</button><button id="dl-pages" title="Kindle Unlimited / 入稿用に全ページ連番PNGをZIP保存">連番PNG(ZIP)</button><a href="./master.json" download>正本JSON</a></header><main id="reader"></main><script id="data" type="application/json">${payload}</script><script type="module">import{renderReader,renderPageToCanvas,renderVerticalStripToCanvas,canvasToBlob,buildStoredZip}from'./renderer.mjs';const{master,manifest}=JSON.parse(document.querySelector('#data').textContent);document.title=master.title;const select=document.querySelector('#locale'),motion=document.querySelector('#motion'),dlStrip=document.querySelector('#dl-strip'),dlPages=document.querySelector('#dl-pages');for(const lang of ['ja',...Object.keys(master.locales??{})]){const o=document.createElement('option');o.value=lang;o.textContent=lang==='ja'?'日本語':lang==='en'?'English':lang;select.append(o)}function saveBlob(blob,name){const u=URL.createObjectURL(blob),a=document.createElement('a');a.href=u;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),4000)}let cleanup,interactiveCleanup,interactive=false;async function startMotion(){interactiveCleanup?.();interactiveCleanup=null;if(!interactive)return;const{mountInteractive}=await import('./interactive.mjs');interactiveCleanup=await mountInteractive(document.querySelector('#reader'),master)}function draw(){interactiveCleanup?.();document.documentElement.lang=select.value;cleanup?.();cleanup=renderReader(document.querySelector('#reader'),master,manifest,{locale:select.value});startMotion()}select.onchange=draw;document.querySelector('#layout').onclick=()=>{document.body.classList.toggle('reader-scroll');draw()};motion.onclick=()=>{interactive=!interactive;document.body.dataset.renderer=interactive?'interactive':'static';motion.classList.toggle('active',interactive);motion.textContent=interactive?'■ 動きを停止':'▶ 動きをプレビュー';startMotion()};document.querySelector('#transcript').onclick=()=>{document.body.classList.toggle('show-transcript');draw()};dlStrip.onclick=async()=>{dlStrip.disabled=true;try{const c=await renderVerticalStripToCanvas(master,manifest,{locale:select.value,scale:2});saveBlob(await canvasToBlob(c),'manga_strip.png')}finally{dlStrip.disabled=false}};dlPages.onclick=async()=>{dlPages.disabled=true;try{const files={};for(let i=0;i<master.pages.length;i++){const c=await renderPageToCanvas(master,master.pages[i],manifest,{locale:select.value,scale:2});const b=await canvasToBlob(c);files['page_'+String(i+1).padStart(3,'0')+'.png']=new Uint8Array(await b.arrayBuffer())}saveBlob(new Blob([buildStoredZip(files)],{type:'application/zip'}),'manga_pages_png.zip')}finally{dlPages.disabled=false}};draw();</script></body></html>`;
  await Promise.all([writeFile(join(output,'index.html'),html),writeFile(join(output,'master.json'),JSON.stringify(master,null,2)),writeFile(join(output,'build_manifest.json'),JSON.stringify(manifest,null,2))]);
}
if(process.argv[1]&&resolve(process.argv[1])===fileURLToPath(import.meta.url)) {
  const [masterFile,manifestFile,output]=process.argv.slice(2);
  try{await exportViewer(JSON.parse(await readFile(masterFile,'utf8')),JSON.parse(await readFile(manifestFile,'utf8')),join(dirname(manifestFile),'assets'),output);}catch(error){console.error(error.message);process.exitCode=1;}
}
