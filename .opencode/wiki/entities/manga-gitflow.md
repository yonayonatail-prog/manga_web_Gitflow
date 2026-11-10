---
title: Manga Gitflow パイプライン概要
tags: [entity, overview, pipeline, architecture, constraints]
sourceRefs:
  - AGENTS.md
  - README.md
  - config/local.json
  - config/klein4.json
  - build.py
lastReviewed: 2026-11-10
---

# Manga Gitflow パイプライン概要

漫画制作パイプライン。**正本は `master/script.json`**、`build/` は捨てられる派生、`.manga/revisions/` はソースとビルドスナップショット。
Studio のコミットはリポジトリのGitとは独立した**不変のローカルソース改訂**。

## 鉄則（AGENTS.md 由来）

- **`master/script.json` を planner / ComfyUI に上書きさせない。**
- 生成する人物画に**セリフ・吹き出し・背景・コマ枠を入れない**。前景成果物は塗りRGBA PNG＋マスク＋provenance。
- **Locked アセットは視覚依存を持たず、再生成を生き残る**。
- 契約を変えるときは**共有バリデータと schema を同時に**更新する。
- **Python の依存グラフが build/cache を決める**: セリフだけの編集で画像を再生成しない、レイアウトだけの編集で planner / ComfyUI を呼ばない。
- `npm test` と `npm run check` を通す。**Mock mode は GPU / planner / ComfyUI / ネットワーク不要**。
- 実モードは「ノード・モデル欠落」「ジョブ失敗」を報告する。**黙って mock に落ちない**。
- **APIキーをソースJSON・Comfyワークフロー・manifestに書かない**。planner の資格情報は環境変数名で参照（`key_env`）。

## 実行構成

```text
master/script.json
   │ (依存ハッシュで差分判定)
   ├─▶ planner (OpenAI互換 /v1/chat/completions, optional) → build/prompts/
   ├─▶ ComfyUI API workflow (per character / per panel)
   │     bindings: { "visual_prompt": "4.text", "seed": "6.noise_seed",
   │                 "lora_name": "20.lora_name", "pose_image": "21.image" }
   └─▶ shared/renderer.mjs （縦書き・ルビ・禁則・figcaption）
```

## 実機で通っているモデル鎖

| config | 鎖 | 状態 |
|---|---|---|
| `config/local.json` | **Animagine XL 4.0 → AnyLine (manga_line) → SAM3** | 3コマ＋背景1枚を実機ビルド済み |
| `config/klein4.json` | **FLUX.2 klein 4B → AnyLine → SAM3** | 4B用 text encoder が無く**未検証** |

人物はモノクロ化 → AnyLine の線を元の塗りに合成 → SAM へ。線の太さは形態学フィルターで連続調整。

## キャラLoRA / ポーズの受け口（実装済み）

`panel.visual.parameters` に `{"lora_name": "yui.safetensors"}`、`panel.visual.references` に `{"pose_image": "/assets/pose_reference.png"}` を置くと、`bindings` 経由でワークフローへ流れる。参照PNGはビルドの `assets/`。**参照・パラメータ変更も依存ハッシュに含まれる**。
同梱のベースworkflow自体には LoRA/OpenPose は入っていない。

→ **欠けているのは上流の「キャラシート生成・角度/表情のプロンプト量産・キャプション」だけ。**
そこは [[concepts/manga-monochrome-lora-pipeline]] と [[sources/oss-character-lora-prompt-tools-2026]]。

## スキルの型

`skills/<name>/SKILL.md` + `prompts/` + `schema/` + `scripts/` + `tools/`。
例: `skills/manga-name`（VL でページ→セリフ）、`skills/manga-novel-to-script`、`skills/manga-gemini-generate`（`tools/gemini_gen.mjs`）。

新しいキャラLoRA用スキルを足すなら、この型に合わせて
`skills/<name>/schema/character-sheet.schema.json` を正本にし、プロンプト生成を純粋関数にする（mock で検証可能）。
