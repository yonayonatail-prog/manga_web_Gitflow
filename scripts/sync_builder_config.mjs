import fs from 'fs';

const local = JSON.parse(fs.readFileSync('config/local.json', 'utf8'));

for (const cid of ['mio', 'emi', 'nagi']) {
  const charSpec = local.characters[cid];
  const wf = charSpec.workflow;
  
  // ノード8を LoraLoader (MODEL + CLIP) に設定
  wf['8'] = {
    class_type: 'LoraLoader',
    inputs: {
      model: ['1', 0],
      clip: ['1', 1],
      lora_name: cid + '_sdxl_v1.safetensors',
      strength_model: 1.8,
      strength_clip: 1.0
    }
  };
  
  // ノード2 (positive CLIPTextEncode) を LoRA の CLIP に接続
  wf['2'].inputs.clip = ['8', 1];
  
  // ノード3 (negative CLIPTextEncode) を LoRA の CLIP に接続
  wf['3'].inputs.clip = ['8', 1];
  
  // KSampler の model を LoRA の MODEL に接続
  wf['5'].inputs.model = ['8', 0];
}

fs.writeFileSync('config/local.json', JSON.stringify(local, null, 2), 'utf8');
fs.writeFileSync('config/builder.json', JSON.stringify(local, null, 2), 'utf8');
console.log('Successfully updated config/local.json and config/builder.json with full LoraLoader connections!');
