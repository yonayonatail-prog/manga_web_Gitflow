#!/usr/bin/env node
/**
 * RunPod vLLM-Omni (Qwen-Image-Edit) 自動クライアント
 * Base64の変換・送受信・ポーリング・ファイル保存をすべて自動化します。
 */

import fs from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
function getArg(flag, defaultValue = null) {
  const idx = args.indexOf(flag);
  return idx !== -1 && args[idx + 1] ? args[idx + 1] : defaultValue;
}

const inputPath = getArg('--image');
const refPath = getArg('--ref');
const prompt = getArg('--prompt');
const outputPath = getArg('--output', 'build/qwen_output.png');
const apiKey = process.env.RUNPOD_API_KEY || getArg('--api-key');
const endpointId = process.env.RUNPOD_ENDPOINT_ID || getArg('--endpoint');

if (!inputPath || !prompt) {
  console.error(`
使用法: node scripts/qwen-edit.mjs --image <入力画像> --prompt <指示> [--ref <キャラシ>] [--output <出力先>]
`);
  process.exit(1);
}

if (!apiKey || !endpointId) {
  console.error('エラー: RUNPOD_API_KEY と RUNPOD_ENDPOINT_ID を環境変数または引数で指定してください。');
  process.exit(1);
}

function fileToBase64(filePath) {
  const buf = fs.readFileSync(filePath);
  return buf.toString('base64');
}

async function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function run() {
  console.log(`[Qwen-Edit] 入力画像を読み込み中: ${inputPath}`);
  const imageB64 = fileToBase64(inputPath);

  const openaiInput = {
    prompt: prompt,
    image_b64: imageB64,
    response_format: 'b64_json',
  };

  if (refPath) {
    console.log(`[Qwen-Edit] 参照画像（キャラシ）を追加: ${refPath}`);
    openaiInput.ref_image_b64 = fileToBase64(refPath);
  }

  const payload = {
    input: {
      openai_route: '/v1/images/edits',
      openai_input: openaiInput,
      extra_body: {
        num_inference_steps: 30,
        guidance_scale: 4.5,
      }
    }
  };

  const url = `https://api.runpod.ai/v2/${endpointId}/runsync`;
  console.log(`[Qwen-Edit] RunPod Serverless へ送信中 (${endpointId})...`);

  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${apiKey}`,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errText = await response.text();
    console.error(`[Qwen-Edit] API エラー (${response.status}):`, errText);
    process.exit(1);
  }

  let data = await response.json();
  const jobId = data.id;

  // キュー待ちや処理中の場合はポーリングで待機
  while (data.status === 'IN_QUEUE' || data.status === 'IN_PROGRESS') {
    console.log(`[Qwen-Edit] ジョブ進行中 (${data.status})... 5秒待機 (Job ID: ${jobId})`);
    await sleep(5000);

    const statusUrl = `https://api.runpod.ai/v2/${endpointId}/status/${jobId}`;
    const statusResp = await fetch(statusUrl, {
      headers: { 'Authorization': `Bearer ${apiKey}` },
    });
    if (statusResp.ok) {
      data = await statusResp.json();
    }
  }

  if (data.status !== 'COMPLETED') {
    console.error('[Qwen-Edit] 実行が失敗しました:', data);
    process.exit(1);
  }

  // レスポンスから Base64 データを抽出
  const b64Result = data.output?.data?.[0]?.b64_json 
                 || data.output?.image_base64 
                 || data.output?.result;

  if (!b64Result) {
    console.error('[Qwen-Edit] 画像データが見つかりませんでした:', data);
    process.exit(1);
  }

  const cleanB64 = b64Result.replace(/^data:image\/\w+;base64,/, '');
  const outBuf = Buffer.from(cleanB64, 'base64');

  fs.mkdirSync(path.dirname(outputPath), { recursive: true });
  fs.writeFileSync(outputPath, outBuf);

  console.log(`[Qwen-Edit] ✨ 完了！ 画像を保存しました: ${outputPath}`);
}

run().catch((err) => {
  console.error('[Qwen-Edit] 予期せぬエラー:', err);
  process.exit(1);
});
