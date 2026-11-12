import fs from 'fs';

const scriptPath = 'master/script.json';
const data = JSON.parse(fs.readFileSync(scriptPath, 'utf8'));

// 1. キャラクター定義のプロンプトを神設定に更新
const charDefs = {
  mio: 'mio, 1boy, natural short dark hair, bangs, glasses, casual spring jacket over t-shirt, open shirt, black undershirt, long pants, expressive eyes, fine lineart, delicate lineart, thin lines, clean manga ink lineart, monochrome, screentone, white background, masterpiece, best quality',
  emi: 'emi, 1girl, young woman, slim silhouette, dark shoulder-length hair, stylish vintage-modern dress coat, expressive eyes, fine lineart, delicate lineart, thin lines, clean manga ink lineart, monochrome, screentone, white background, masterpiece, best quality',
  nagi: 'nagi, 1boy, androgynous handsome young man, administrative official, neat dark hair, sharp composed features, weary eyes, minimalist contemporary dark official coat, fine lineart, delicate lineart, thin lines, clean manga ink lineart, monochrome, screentone, white background, masterpiece, best quality'
};

for (const char of data.characters || []) {
  if (charDefs[char.id]) {
    char.prompt = charDefs[char.id];
  }
}

// 2. 全コマの visual を最適化（768x1024, full body, 神プロンプト）
let updatedCount = 0;
for (const page of data.pages || []) {
  for (const panel of page.panels || []) {
    if (!panel.visual) continue;

    // 解像度を 768x1024 に
    panel.visual.width = 768;
    panel.visual.height = 1024;

    const charId = panel.visual.character;
    let shot = panel.visual.shot || 'full_body';
    if (shot === 'wide') shot = 'full_body';
    panel.visual.shot = shot;

    const pose = (panel.visual.pose || '').replace(/frozen comic silhouette/gi, 'frozen comic pose');
    panel.visual.pose = pose;
    const expr = panel.visual.expression || '';

    // キャラごとの基本トリガー
    let charPrefix = '';
    if (charId === 'mio') {
      charPrefix = 'mio, 1boy, natural short dark hair, bangs, glasses, casual spring jacket over t-shirt, open shirt, black undershirt, long pants, expressive eyes';
    } else if (charId === 'emi') {
      charPrefix = 'emi, 1girl, young woman, dark shoulder-length hair, stylish vintage-modern dress coat, expressive eyes';
    } else if (charId === 'nagi') {
      charPrefix = 'nagi, 1boy, androgynous young man, neat dark hair, dark official coat, expressive eyes';
    } else if (charId) {
      charPrefix = `${charId}, clean manga character`;
    }

    const elements = [
      charPrefix,
      shot === 'full_body' ? 'full body shot' : `${shot} shot`,
      pose,
      expr,
      'fine lineart, delicate lineart, thin lines, clean manga ink lineart, monochrome, screentone, white background, masterpiece, best quality, no text, no balloons, no panel borders'
    ].filter(Boolean);

    panel.visual.prompt = elements.join(', ');
    updatedCount++;
  }
}

// 3. style.visual のクリーンアップ
if (data.style && data.style.visual) {
  data.style.visual = data.style.visual.replace(/stark negative space,?/gi, 'clean composition,');
}

fs.writeFileSync(scriptPath, JSON.stringify(data, null, 2), 'utf8');
console.log(`Successfully updated ${updatedCount} panels with clean 768x1024 full body prompts!`);
