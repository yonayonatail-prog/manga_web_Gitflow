import fs from 'fs';
import path from 'path';

const apiKey = process.env.RUNPOD_API_KEY || '';
const endpointId = process.env.RUNPOD_ENDPOINT_ID || '';

if (!apiKey || !endpointId) {
  console.error('エラー: RUNPOD_API_KEY と RUNPOD_ENDPOINT_ID を環境変数で指定してください。');
  process.exit(1);
}

const args = process.argv.slice(2);
function getArg(flag, defaultValue = null) {
  const idx = args.indexOf(flag);
  return idx !== -1 && args[idx + 1] ? args[idx + 1] : defaultValue;
}

const inputPath = getArg('--image', 'examples/psd/ep1/ep01_p007_02.jpg');
const prompt = getArg('--prompt', 'unconscious limp body of young Japanese male student with glasses, slumped down against the severed base of sliced diagonal concrete utility pole on dark pavement, clean Japanese monochrome manga ink lineart, screentone');
const outputPath = getArg('--output', 'build/assets/p007_04_qwen.png');

async function sleep(ms) {
  return new Promise(r => setTimeout(r, ms));
}

async function main() {
  console.log(`[Qwen-Generate] 入力画像: ${inputPath}`);
  console.log(`[Qwen-Generate] プロンプト: ${prompt}`);
  console.log(`[Qwen-Generate] 出力先: ${outputPath}`);

  const imgBuf = fs.readFileSync(inputPath);
  const ext = path.extname(inputPath).replace('.', '').toLowerCase();
  const mime = ext === 'jpg' || ext === 'jpeg' ? 'image/jpeg' : 'image/png';
  const imgB64 = imgBuf.toString('base64');
  const dataUri = `data:${mime};base64,${imgB64}`;

  // handler.py 形式のペイロード
  const payloadHandler = {
    input: {
      image: dataUri,
      prompt: prompt,
      negative_prompt: 'color, photorealistic, 3d render, extra people, text, speech balloons, blurry, low quality',
      num_inference_steps: 30,
      true_cfg_scale: 4.0,
      seed: Math.floor(Math.random() * 1000000),
      // vllm-omni / openai 互換フィールドも念のため同封
      openai_route: '/v1/images/edits',
      openai_input: {
        prompt: prompt,
        image_b64: imgB64,
        response_format: 'b64_json'
      }
    }
  };

  const url = `https://api.runpod.ai/v2/${endpointId}/runsync`;
  console.log(`[Qwen-Generate] RunPod Serverless (${endpointId}) へリクエスト送信中...`);

  const resp = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${apiKey}`
    },
    body: JSON.stringify(payloadHandler)
  });

  if (!resp.ok) {
    const err = await resp.text();
    console.error(`[Qwen-Generate] APIエラー (${resp.status}):`, err);
    process.exit(1);
  }

  let data = await resp.json();
  console.log('[Qwen-Generate] 初期レスポンスステータス:', data.status, 'Job ID:', data.id);

  const jobId = data.id;
  while (data.status === 'IN_QUEUE' || data.status === 'IN_PROGRESS') {
    console.log(`[Qwen-Generate] 処理中 (${data.status})... 5秒待機`);
    await sleep(5000);
    const statusResp = await fetch(`https://api.runpod.ai/v2/${endpointId}/status/${jobId}`, {
      headers: { Authorization: `Bearer ${apiKey}` }
    });
    if (statusResp.ok) {
      data = await statusResp.json();
    }
  }

  console.log('[Qwen-Generate] 完了レスポンス:', JSON.stringify(data, null, 2));

  if (data.status !== 'COMPLETED') {
    console.error('[Qwen-Generate] ジョブが失敗しました:', data);
    process.exit(1);
  }

  const output = data.output;
  let b64 = null;
  if (typeof output === 'string' && output.startsWith('data:image')) {
    b64 = output;
  } else if (output?.image_base64) {
    b64 = output.image_base64;
  } else if (output?.data?.[0]?.b64_json) {
    b64 = output.data[0].b64_json;
  } else if (output?.result) {
    b64 = output.result;
  }

  if (!b64) {
    console.error('[Qwen-Generate] 画像データがレスポンスに含まれていません:', output);
    process.exit(1);
  }

  const cleanB64 = b64.replace(/^data:image\/\w+;base64,/, '');
  const outBuf = Buffer.from(cleanB64, 'base64');
  fs.mkdirSync(path.dirname(outputPath), { recursive: true });
  fs.writeFileSync(outputPath, outBuf);

  console.log(`✨ [Qwen-Generate] 成功！ 画像を保存しました: ${outputPath} (${outBuf.length} bytes)`);
}

main().catch(err => {
  console.error('[Qwen-Generate] エラー:', err);
  process.exit(1);
});
