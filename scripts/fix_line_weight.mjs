import fs from 'fs';

for (const configFile of ['config/local.json', 'config/builder.json']) {
  const cfg = JSON.parse(fs.readFileSync(configFile, 'utf8'));

  for (const cid of ['mio', 'emi', 'nagi']) {
    const wf = cfg.characters[cid].workflow;

    // 1. LoRA強度を 1.8 → 1.3 に落として線の太り・焼き付きを解消
    wf['8'].inputs.strength_model = 1.3;
    wf['8'].inputs.strength_clip = 1.0;

    // 2. CFGを 6.5 → 5.5 に落として線の膨張を抑制
    wf['5'].inputs.cfg = 5.5;

    // 3. ポジティブに細い線 (fine lineart, delicate lineart, thin lines) を追加
    let posText = wf['2'].inputs.text;
    if (!posText.includes('fine lineart')) {
      posText = posText.replace('clean manga ink lineart', 'fine lineart, delicate lineart, thin lines, clean manga ink lineart');
      wf['2'].inputs.text = posText;
    }

    // 4. ネガティブに太い線 (bold lines, thick lines, heavy lines, thick outlines, marker pen) を追加
    let negText = wf['3'].inputs.text;
    if (!negText.includes('bold lines')) {
      wf['3'].inputs.text = 'bold lines, thick lines, heavy lines, thick outlines, marker pen, ' + negText;
    }
  }

  fs.writeFileSync(configFile, JSON.stringify(cfg, null, 2), 'utf8');
}
console.log('Successfully updated line weight settings in local.json and builder.json!');
