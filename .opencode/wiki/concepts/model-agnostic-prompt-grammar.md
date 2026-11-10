---
title: モデル非依存プロンプト文法（キャラLoRA用）
tags: [prompt-engineering, lora, character-sheet, portability, danbooru]
sourceRefs:
  - https://github.com/EnragedAntelope/comfyui-identity-forge
  - https://github.com/EnragedAntelope/dataset-deviser
  - https://huggingface.co/p1atdev/dart-v2-base
  - https://civitai.com/models/2638792/flux-kontext-pulid-detail-daemon-character-lora-dataset-generator-164-images
lastReviewed: 2026-11-10
---

# モデル非依存プロンプト文法（キャラLoRA用）

「モデルをあまり選ばずに、いろんな角度が取れるプロンプト」を作るには、**プロンプトを文字列ではなく構造で持つ**。
描画モデルが変わっても壊れないのは、この3点だけ。

## 1. 2層に分離する（正体 / 可変）

LoRA学習の成否は「キャプションに何を書くか」でほぼ決まる。ルールは1つ。

| 層 | 例 | キャプションに書く？ | プロンプトで指定する？ |
|---|---|---|---|
| **正体（identity）** | 髪型・髪色・瞳・体格・傷・固有の服 | **書かない**（trigger が学ぶ） | trigger で呼ぶ |
| **可変（variance）** | 角度・表情・ポーズ・衣装・背景・照明 | **書く** | 毎回書く |

Identity Forge はこれを `subject_text`（正体のみ）と `prompt_text`（ポーズ・情景込み）の2出力で表現している。
Dataset Deviser は「**Identity only**（角度ごとに服を変える）」と「**Signature costume**（服がキャラ）」を明示的に切り替える。

> 服を毎回同じにすると、LoRAは**衣装をキャラとして学習する**。
> 逆に服を毎回変えるなら、キャプションで服を**名指しする**必要がある。

## 2. 角度は「語彙」ではなく「数」で書く

曖昧語（`from side`, `dynamic angle`）はモデルごとに解釈がぶれる。移植性が高いのは明示的な度数。

```text
face turned 90 degrees left, true side profile, right ear fully visible
front view, eye-level shot, medium shot
back view, high-angle shot, wide shot
```

- 3軸で持つと破綻しにくい: **azimuth（front / 3/4 / side / back）× elevation（low / eye-level / high / overhead）× distance（close-up / medium / wide）**。
  Flux-2 Multi-Angles LoRA は 8×9×3=72 をこの形で定義している。**この3軸の語彙だけ借りる**のが、特定LoRAに縛られない使い方。
- 顔の同定を効かせたい角度は **正面〜30度**。45度を超えると face embedding 系（PuLID / InsightFace）の精度が落ちる。ターンアラウンドの「基準ショット」は正面に置く。
- `profile` `three-quarter` のような短い語はタグ系モデルでも通り、散文系モデルでも通る。**両方で通る語を選ぶ**のが移植性のコツ。

## 3. タグ層と散文層の両方を持ち、最後にレンダリングする

同じ仕様から2種類の文字列を出す。

```jsonc
// character.json — 中間表現（これを正本にする）
{
  "trigger": "yui_manga",
  "identity": ["long black hair", "sharp eyes", "tall", "scar on left cheek"],
  "variance": {
    "views":   ["front", "three-quarter left", "profile right", "back"],
    "shots":   ["full body", "upper body", "face close-up"],
    "expr":    ["neutral", "smile", "surprised", "serious"],
    "outfit":  ["school uniform", "casual hoodie", "winter coat"]
  },
  "style": ["monochrome", "greyscale", "screentone", "sharp lineart"]
}
```

- **タグ系**（Illustrious / NoobAI / Pony / Animagine）: カンマ区切り。順序は `quality → 人数 → キャラ → シリーズ → artist → general`。
- **散文系**（Flux / Qwen-Image / Krea）: 自然文。`style` は先頭の媒体記述に畳む。
- 変換は [[entities/prompt-generation-models|TIPO]] に投げてもよい（TIPOはタグ↔自然文の両方を扱える）。

**「モデルを選ばない」の実体はこれ。** プロンプトは常に `character.json` が正本で、モデル側はレンダラにすぎない。

## 4. 白黒を「スタイル」として固定するか「キャラ」に混ぜるか

白黒漫画用のキャラLoRAは、`monochrome, greyscale, screentone, sharp lineart` を**全キャプションの固定サフィックス**に置くか、
**別のスタイルLoRAに分離**するかを先に決める。混ぜるとキャラLoRAが画風ごと覚えてしまい、カラーで使えなくなる。
判断基準は [[concepts/manga-monochrome-lora-pipeline]]。

## 5. 破綻しやすい組み合わせを仕様側で禁止する

制約エンジン（Identity Forge）がやっていることを、自前の `character.json` でも最低限やる。

- マスク/フルスーツなのに表情を振らない
- 屋外ショットに「窓明かり」を入れない
- 手に物を持つポーズと「両手が自由」を同時に指定しない
- 巨体キャラを close-up だけで構成しない（スケールの比較対象が消える）

これは**プロンプト生成器のバリデーション**としてテストに落とせる（本リポジトリなら `tests/pipeline_test.py` 側）。
