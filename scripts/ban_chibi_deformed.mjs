import fs from 'fs';

const antiChibiNegative = 'chibi, deformed, sd, cartoon, caricature, stylized anatomy, oversized head, big head, gag manga style, comedic exaggeration, funny face, goofy expression, ';

// 1. config/local.json と config/builder.json のネガティブに追加
for (const cfgFile of ['config/local.json', 'config/builder.json']) {
  const cfg = JSON.parse(fs.readFileSync(cfgFile, 'utf8'));

  for (const cid of ['mio', 'emi', 'nagi']) {
    const wf = cfg.characters[cid].workflow;
    // ネガティブにデフォルメ禁止を追加
    let negText = wf['3'].inputs.text;
    if (!negText.includes('chibi')) {
      wf['3'].inputs.text = antiChibiNegative + negText;
    }
    // ポジティブに青年漫画のリアル等身を追加
    let posText = wf['2'].inputs.text;
    if (!posText.includes('realistic proportions')) {
      wf['2'].inputs.text = posText.replace('expressive eyes', 'expressive eyes, realistic proportions, accurate anatomy, seinen manga anatomy, slender build');
    }
  }

  // workflows.raw にも適用
  if (cfg.workflows && cfg.workflows.raw) {
    let rawNeg = cfg.workflows.raw.workflow['3']?.inputs?.text;
    if (rawNeg && !rawNeg.includes('chibi')) {
      cfg.workflows.raw.workflow['3'].inputs.text = antiChibiNegative + rawNeg;
    }
  }

  fs.writeFileSync(cfgFile, JSON.stringify(cfg, null, 2), 'utf8');
}

// 2. master/script.json のプロンプトにもリアル等身タグを追加
const scriptPath = 'master/script.json';
const script = JSON.parse(fs.readFileSync(scriptPath, 'utf8'));

for (const char of script.characters || []) {
  if (['mio', 'emi', 'nagi'].includes(char.id) && !char.prompt.includes('realistic proportions')) {
    char.prompt = char.prompt.replace('expressive eyes', 'expressive eyes, realistic proportions, accurate anatomy, seinen manga anatomy, slender build');
  }
}

for (const page of script.pages || []) {
  for (const panel of page.panels || []) {
    if (panel.visual?.prompt && !panel.visual.prompt.includes('realistic proportions')) {
      panel.visual.prompt = panel.visual.prompt.replace('fine lineart', 'realistic proportions, accurate anatomy, seinen manga anatomy, slender build, fine lineart');
    }
  }
}

fs.writeFileSync(scriptPath, JSON.stringify(script, null, 2), 'utf8');

// 3. workflows/character_animagine.api.json と openpose ワークフローにも適用
const animWfPath = 'workflows/character_animagine.api.json';
if (fs.existsSync(animWfPath)) {
  const animWf = JSON.parse(fs.readFileSync(animWfPath, 'utf8'));
  if (animWf['3']?.inputs?.text && !animWf['3'].inputs.text.includes('chibi')) {
    animWf['3'].inputs.text = antiChibiNegative + animWf['3'].inputs.text;
  }
  fs.writeFileSync(animWfPath, JSON.stringify(animWf, null, 2), 'utf8');
}

const openposeWfPath = 'workflows/manga_character_openpose_workflow.json';
if (fs.existsSync(openposeWfPath)) {
  const opWf = JSON.parse(fs.readFileSync(openposeWfPath, 'utf8'));
  for (const node of opWf.nodes || []) {
    if (node.title?.includes('ネガティブ') && !node.widgets_values[0].includes('chibi')) {
      node.widgets_values[0] = antiChibiNegative + node.widgets_values[0];
    }
    if (node.title?.includes('固定プロンプト') && !node.widgets_values[0].includes('realistic proportions')) {
      node.widgets_values[0] = node.widgets_values[0].replace('expressive eyes', 'expressive eyes, realistic proportions, accurate anatomy, seinen manga anatomy, slender build');
    }
  }
  fs.writeFileSync(openposeWfPath, JSON.stringify(opWf, null, 2), 'utf8');
}

console.log('Successfully eliminated chibi/deformed and reinforced seinen manga anatomy across all configs and workflows!');
