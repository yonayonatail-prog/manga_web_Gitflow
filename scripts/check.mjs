import { readdir, readFile } from 'node:fs/promises';
import { resolve, join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { validateMaster } from '../shared/model.mjs';
const root=resolve(dirname(fileURLToPath(import.meta.url)),'..');
let count=0;
async function check(dir){for(const entry of await readdir(dir,{withFileTypes:true})){if(['build','.manga','.git','node_modules','__pycache__','workspace'].includes(entry.name))continue;const file=join(dir,entry.name);if(entry.isDirectory())await check(file);else if(entry.name.endsWith('.mjs')){const result=spawnSync(process.execPath,['--check',file],{encoding:'utf8'});if(result.status)throw new Error(result.stderr);count++;}else if(entry.name.endsWith('.json')){JSON.parse(await readFile(file,'utf8'));count++;}}}
try{await check(root);for(const file of ['examples/master.json','examples/live/master.json','master/script.json'])validateMaster(JSON.parse(await readFile(join(root,file),'utf8')));console.log(`Checked ${count} JavaScript/JSON files and 3 source packs.`);}catch(error){console.error(error.message);process.exitCode=1;}
