import { validateMaster } from '../shared/model.mjs';
let source=''; for await(const part of process.stdin)source+=part;
try {validateMaster(JSON.parse(source));} catch(error){console.error(error.message);process.exitCode=1;}
