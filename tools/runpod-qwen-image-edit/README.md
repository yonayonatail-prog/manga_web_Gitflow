# RunPod Serverless: Qwen-Image-Edit Worker

Manga Gitflow のコマ画像編集・線画化・表情修正を行うための **Qwen-Image-Edit-2511** Serverless Worker です。

---

## 1. 特徴
* **オープンウェイトモデル (`Qwen/Qwen-Image-Edit-2511`)**: ナーフや規制のリスクなし
* **指示追従型の画像編集**: 自然言語（「線画化して」「表情を笑顔に変えて」「右手を上げて」等）で画像を修正
* **Serverless 従量課金**: アイドル時は0円。実行時のみ秒単位課金（RTX 4090 / A40 推奨）

---

## 2. Docker イメージのビルド & プッシュ

```bash
cd tools/runpod-qwen-image-edit

# Docker Hub や GHCR にログイン
docker login

# ビルド & プッシュ (例: your-username/runpod-qwen-image-edit:latest)
docker build -t your-username/runpod-qwen-image-edit:latest .
docker push your-username/runpod-qwen-image-edit:latest
```

---

## 3. RunPod Serverless Endpoint の作成手順

1. [RunPod Console](https://www.runpod.io/console/serverless) にログインし、**"Serverless" -> "New Endpoint"** をクリック。
2. **Container Image**: `your-username/runpod-qwen-image-edit:latest` を指定。
3. **GPU Type**:
   - 推奨: **RTX 4090 (24GB)** または **A40 (48GB)**
4. **Environment Variables (オプション)**:
   - `MODEL_ID`: `Qwen/Qwen-Image-Edit-2511` (デフォルト)
   - `QUANTIZE_4BIT`: `true` (4-bit量子化でVRAM消費を抑えたい場合)
5. **Scaling**:
   - `Min Workers`: `0` (使っていない時は課金ゼロ)
   - `Max Workers`: `2`〜`3`
   - `Idle Timeout`: `60` 秒（作業中は起動したままにしてコールドスタートを抑制）

---

## 4. API リクエストの仕様

### リクエスト (POST `https://api.runpod.ai/v2/{YOUR_ENDPOINT_ID}/runsync`)
Header: `Authorization: Bearer {YOUR_RUNPOD_API_KEY}`

```json
{
  "input": {
    "image": "https://example.com/character.png",
    "prompt": "Convert into clean Japanese monochrome manga lineart, white background",
    "negative_prompt": "color, photo, blurry",
    "num_inference_steps": 35,
    "true_cfg_scale": 4.0,
    "seed": 1234
  }
}
```
※ `image` には公開URLまたは `data:image/png;base64,...` / Base64文字列をそのまま渡せます。

### レスポンス
```json
{
  "status": "COMPLETED",
  "output": {
    "status": "success",
    "image_base64": "data:image/png;base64,...",
    "width": 1024,
    "height": 1024
  }
}
```

---

## 5. 公式・既成エンドポイントの選択肢

1. **Alibaba Cloud DashScope (公式マネージドAPI)**:
   - Alibaba Cloud の [DashScope / ModelStudio](https://dashscope.aliyun.com/) にて Qwen-VL / Qwen 画像系 API がホストされており、APIキーを発行すればインフラ管理なしですぐに使えます。
2. **RunPod Hub / Community Templates**:
   - RunPod の Serverless Hub に Qwen / vLLM / ComfyUI のテンプレートが存在するため、Explore からワンクリックでデプロイすることも可能です。
