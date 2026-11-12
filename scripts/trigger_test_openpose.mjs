import http from 'http';

async function main() {
  const histRes = await new Promise((resolve) => {
    http.get('http://127.0.0.1:8188/history?max_items=1', (res) => {
      let d = '';
      res.on('data', c => d += c);
      res.on('end', () => resolve(JSON.parse(d)));
    });
  });

  const keys = Object.keys(histRes);
  const lastKey = keys[keys.length - 1];
  const prompt = histRes[lastKey].prompt[2];

  // 00005 の「軽いタッチ・クリーンな線画・髪のツヤ」を復元したプロンプト
  prompt['3'].inputs.text = 'mio, 1boy, natural short dark hair, bangs, glasses, casual spring jacket over t-shirt, open shirt, black undershirt, long pants, expressive eyes, clean manga ink lineart, monochrome, screentone, sharp lineart, white background, masterpiece, best quality';

  // コマプロンプト
  prompt['12'].inputs.text = 'looking at viewer, serious expression, sitting, legs crossed';

  // ネガティブ（重たいリアル影、緑などのカラー、センター分け、極太メガネを抑制）
  prompt['4'].inputs.text = 'colored, green clothes, chromatic, colorful, center part, parted bangs, exposed forehead, thick frame glasses, round glasses, anime eyes, big eyes, sparkling eyes, shoujo manga, bishounen, 3d, realistic, photorealistic, heavy shadows, hatching, worst quality, low quality, normal quality, text, speech balloons, watermark, extra people, blurry, panel borders';

  // 00005 と同じ LoRA強度 1.8 / ControlNet 0.95
  prompt['2'].inputs.strength_model = 1.8;
  prompt['11'].inputs.strength = 0.95;

  // ランダムシード
  prompt['6'].inputs.seed = Math.floor(Math.random() * 1000000000000000);

  const payload = JSON.stringify({ prompt });

  const postReq = http.request('http://127.0.0.1:8188/prompt', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Content-Length': Buffer.byteLength(payload)
    }
  }, (res) => {
    let b = '';
    res.on('data', c => b += c);
    res.on('end', () => {
      console.log('ComfyUI Response:', b);
    });
  });

  postReq.write(payload);
  postReq.end();
}

main().catch(console.error);
