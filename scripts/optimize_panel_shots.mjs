import fs from 'fs';

const scriptPath = 'master/script.json';
const data = JSON.parse(fs.readFileSync(scriptPath, 'utf8'));

let updatedPanels = 0;

for (const page of data.pages || []) {
  for (const panel of page.panels || []) {
    if (!panel.visual) continue;

    // 1. 生成解像度を人物描画に最適な 768x1024 に統一
    panel.visual.width = 768;
    panel.visual.height = 1024;

    // 2. wide shot を人物を大きく捉える full body shot に変換
    if (panel.visual.shot === 'wide') {
      panel.visual.shot = 'full_body';
    }

    // 3. プロンプト内の wide shot / wide 単語を full body に置換
    if (panel.visual.prompt) {
      panel.visual.prompt = panel.visual.prompt
        .replace(/\bwide shot\b/gi, 'full body shot')
        .replace(/\bwide\b/gi, 'full body')
        .replace(/sharp lineart/gi, 'fine lineart, delicate lineart, thin lines');
    }

    updatedPanels++;
  }
}

fs.writeFileSync(scriptPath, JSON.stringify(data, null, 2), 'utf8');
console.log(`Successfully optimized ${updatedPanels} panels to 768x1024 full body/portrait framing!`);
