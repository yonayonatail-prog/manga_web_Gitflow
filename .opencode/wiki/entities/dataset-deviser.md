---
title: Dataset Deviser
tags: [entity, oss, lora, dataset, captioning, character-sheet]
sourceRefs:
  - https://github.com/EnragedAntelope/dataset-deviser
lastReviewed: 2026-11-10
---

# Dataset Deviser

**参照1枚 → 学習可能なLoRAデータセット**（キャラ24ショット / コンセプト18ショット / スタイルは手持ち画像）まで作る、MIT ライセンスのローカルWeb UI + CLI。
作者は ComfyUI Identity Forge と同じ EnragedAntelope。

- Repo: `EnragedAntelope/dataset-deviser`
- 必要: Python 3.10〜3.13、`setup.bat` / `setup.sh` → `start.bat` → `http://127.0.0.1:7861`
- **学習は一切起動しない**（configを生成するだけ）。テレメトリなし。

## 5ステージ

```text
① Preprocess → ② Generate & curate → ③ Caption → ④ Export → ⑤ Train config
```

各ステージは**単体で任意のフォルダに対して実行できる**（`cli.py preprocess|caption|export|build|lint|doctor`）。これが乗り換えコストの低さに直結する。

| ステージ | Local | Cloud |
|---|---|---|
| ① 復元/拡大 | ComfyUI models or Lanczos | — |
| ① 被写体分離 | 内蔵 SAM3 / ComfyUI SAM3 | — |
| ② ショット生成 | ComfyUI: Qwen-Image 2.1 | Gemini (Nano Banana) |
| ③ キャプション | Qwen3-VL-8B, JoyCaption, WD tagger, Z3D, LM Studio/Ollama/OpenAI互換 | Gemini Flash, Groq |
| ④ Export | 常にローカル（zip / HF publish 可） | — |
| ⑤ Train config | ai-toolkit / kohya sd-scripts / musubi-tuner / Fizgig | — |

## キャプション形式の切り替え（重要）

```bash
python cli.py caption ./folder --trigger yui --caption-style tags   # Danbooru tags
python cli.py caption ./folder --trigger yui                        # prose (default)
```

- **Prose** — Flux / Krea / Qwen-Image / 新しい text encoder 向け
- **Danbooru tags** — SDXL / Illustrious / NoobAI 系
- **e621 tags** — Pony / furry

`--captioner wd-eva02` のように**タガーを直接指定**すると、VLMの言い換えではなく画像から canonical なタグを読む。
`--drop-tags "watermark, signature"`、固定 prefix/suffix（Pony の `score_9` など）、閾値調整あり。

## キャラLoRAの2大失敗を既定で潰している

1. **同じ服 → 衣装をキャラとして学習**。既定の Identity policy = *Identity only* が角度ごとに服を変え、キャプションで服を名指しする。*Signature costume* にすると服を固定しキャプションから外す。
2. **小物の複写**。参照のリュックが全ショットに現れて「リュック＝キャラ」になる。①で分離し、`Objects to remove` に持ち物を書く。

## 画風の制御（白黒漫画での使い方）

`Shot style` の既定は **Match the reference image**（絵を入れれば絵が出る）。
他に photographic / anime・manga / Western comic / digital illustration / traditional painting / 3D render / **ink line art** / **Custom**。

```bash
python cli.py generate ./prepped/refs --name yui --shot-style anime
python cli.py generate ./prepped/refs --name yui --shot-style custom --shot-style-text "a woodcut print"
```

白黒漫画なら `--shot-style anime` か `ink line art`、網点まで寄せたいなら `custom "japanese monochrome manga, screentone"`。
**Shot style を変えるとショット計画が再構築され、手編集したプロンプトは消える**（先にスタイルを決める）。

## 出力

- フラットな `NN.png` + `NN.txt`、`metadata.json` / `metadata.jsonl`、任意で `.zip` / HF publish
- trainer config（Flux / SDXL / Qwen-Image / Krea / Pony …）
- `validation/` に検証プロンプト・ガイド・スコアシート（毎epoch同seedで8枚比較）

## 使うときの注意

- 生成エンジンは Qwen-Image 2.1 か Gemini。**既存の Animagine パイプラインに差し替えるなら ②だけ自前にする**のが現実的（③〜⑤はそのまま使える）。
- ローカルUIは `127.0.0.1` バインド・認証なし。ポート転送しない。
- SAM3 は HF で gated（`facebook/sam3`、ライセンス同意＋read token、約3.4GB）。

## 関連

- プロンプト仕様の持ち方は [[concepts/model-agnostic-prompt-grammar]]
- 白黒特有の前処理は [[concepts/manga-monochrome-lora-pipeline]]
- 角度だけをプロンプトで量産する軽量版は [[entities/comfyui-identity-forge]]
- 全体の位置づけは [[sources/oss-character-lora-prompt-tools-2026]]
