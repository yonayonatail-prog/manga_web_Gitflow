---
title: プロンプト生成モデル（TIPO / DanTagGen / DART / タガー）
tags: [entity, prompt-generation, llm, danbooru, tagging, oss]
sourceRefs:
  - https://huggingface.co/p1atdev/dart-v2-base
  - https://huggingface.co/KBlueLeaf/DanTagGen-delta
  - https://github.com/KohakuBlueleaf/z-tipo-extension
  - https://huggingface.co/Camais03/camie-tagger
  - https://github.com/gaowanliang/TAG.OPS
  - https://github.com/corkborg/wd14-tagger-standalone
lastReviewed: 2026-11-10
---

# プロンプト生成モデル（TIPO / DanTagGen / DART / タガー）

画像ではなく**プロンプト文字列だけ**を生成する小型モデル群。ローカルで動き、出力はただの文字列なので**描画モデルを選ばない**。
ただし語彙が Danbooru なので、**効くのはタグ系チェックポイントだけ**。

## 生成系（テキスト → タグ）

| 名前 | 作者 | 入力 | 出力 | License | 備考 |
|---|---|---|---|---|---|
| **TIPO** | KBlueLeaf | タグ **or 自然文** | タグ + 自然文 | Apache-2.0 系 | DanTagGen の後継。`long blue hair` のような語順でも壊れない。**タグ↔散文の変換器としても使える** |
| **DanTagGen (DTG)** | KBlueLeaf | タグ | タグ | openrail / CC-BY-NC-SA | `quality / rating / artist / characters / copyrights / aspect ratio / target / general` の構造化入力 |
| **DART v2** | p1atdev (Plat) | タグ | タグ | Apache-2.0 | OPT系 → Mistral系。`<\|length:long\|>`、aspect ratio タグ。HF Spaces デモあり |

### 使いどころ

- **既存の短いプロンプトを膨らませる**（`1girl, solo` → 40タグ）。人手で書く手間を省くだけで、指示の代わりにはならない。
- **TIPO は双方向**なので、「散文 → タグ」の変換に使える。Identity Forge の `prompt_text` をタグ系モデルに挿すときの中継に最適。
- `tag_length` は very short(≈10) / short(≈20) / long(≈40) / very long(≈60)。**short〜long が実用的**。
- `ban_tags` で `watermark, signature, text` を除外しておく。

### ComfyUI 実装

- `KohakuBlueleaf/z-tipo-extension` — TIPO 本体 + Format + Single Operation
- `huchenlei/ComfyUI_DanTagGen` — DTG
- `nkchocoai/ComfyUI-Dart` — DART（v1 と v2 で Compose Prompt ノードが違うので混ぜない）
- `rookiestar28/ComfyUI-Danbooru-Tags-Upsampler` — DART を allowlist 3モデルに限定、revision 固定。**サプライチェーン的に一番堅い**

## タガー系（画像 → タグ）

学習データのキャプション付けに使う。**白黒の漫画コマでもそのまま動く**。

| 名前 | 語彙 | 強み | 弱み |
|---|---|---|---|
| **WD14**（SmilingWolf） | 中 | 定番・全ツールが認識・速い | general と character しか出さない（artist/copyright は捨てる） |
| **Camie Tagger v2**（Camais03） | **70,527** | artist / copyright / meta / year まで出る。希少キャラに強い | 重い・遅い |
| **PixAI Tagger**（v0.9/v1.0, MIT） | 13.5k | **作品名（franchise）の同定**が強い | 語彙は狭い |

- 推奨は **「Camie で本命、WD14 でクロスチェック」**。片方だけだと取りこぼす。
- Camie は `Balanced` をプロンプト用、`High Precision` を**データセットのキャプション用**に使う。
- バッチCLI: `corkborg/wd14-tagger-standalone`（WD14 と Camie の両対応）
- GUI: `gaowanliang/TAG.OPS`（ONNX, DirectML/CUDA/CPU、xxh3 ハッシュで再実行スキップ）

## 白黒漫画での注意

- タガーは**カラー前提で訓練されている**が、線画・モノクロでもタグは出る。`monochrome` `greyscale` `screentone` が付くかは閾値次第なので、**スタイルタグは固定サフィックスで足す**方が安定する。
- タガー出力をそのまま使うと `watermark` `signature` `artist name` が混入する。**artist タグは必ず落とす**（画風が著者名に張り付く）。
- 全ファイルが同一キャプションになっていないかチェックする（VLM/タガー破損の典型サイン）。

## 関連

- 生成したタグをどう構造化するか → [[concepts/model-agnostic-prompt-grammar]]
- データセット全体の組み方 → [[entities/dataset-deviser]]
- 白黒特有の落とし穴 → [[concepts/manga-monochrome-lora-pipeline]]
