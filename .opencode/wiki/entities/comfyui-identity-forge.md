---
title: ComfyUI Identity Forge（Turnaround / Expression Sheet）
tags: [entity, comfyui, node, prompt-generation, character-sheet, turnaround, mit]
sourceRefs:
  - https://github.com/EnragedAntelope/comfyui-identity-forge
  - https://comfy.icu/node/IdentityForgeTurnaround
lastReviewed: 2026-11-10
---

# ComfyUI Identity Forge（Turnaround / Expression Sheet）

**ドロップダウンから一貫性のあるキャラ記述を作り、角度・表情ごとのプロンプトを「リスト」で吐く** ComfyUI ノード群。MIT、Python依存なし。

これが「プロンプト生成OSS」としての本命。**画像を出さず文字列を出すだけ**なので、描画モデルを問わない。

## ノード構成

| ノード | 役割 |
|---|---|
| **Identity Forge** | 制約エンジン付きの項目群 → `prompt_text`（散文）/ `prompt_json`（解決済み仕様）/ `subject_text`（人物＋衣装のみ） |
| **Archetype / Cosplayer / Creature / Modifier** | 見た目のプリセット。`upstream` で鎖状に連結でき、Identity Forge に近い方が勝つ |
| **Turnaround** | `prompt_json` を受け、front / three-quarter / profile / back の**プロンプトのリスト**を出力 |
| **Expression Sheet** | 同一人物で表情ごとに1枚（Basic 6 / Full 10 / Smiles 3） |
| **Outfit Sheet** | 同一人物を服だけ変えて（Range 6 / Everyday 4 / 全部） |
| **Age Progression** | 同一人物の年齢変化 |
| **Vault Save / Load** | 生成キャラをサムネ付きで保存・再呼び出し |

## なぜ「モデル非依存」と言えるか

- Turnaround の出力は `prompt`（**1ビューにつき1本の文字列リスト**）と `view_label`（`1-front`, `2-three-quarter-left`, …）。
- `prompt` を `CLIPTextEncode` に繋ぎ、`view_label` を Save Image の `filename_prefix` に繋ぐと、**1回のキューで全角度が回ってディスクに整列**する。
- つまり「角度展開」はプロンプト生成で完結し、描画は Animagine でも Illustrious でも Flux でもよい。
- 設計上、**Turnaround はカメラだけ動かす**。キャラと情景は Identity Forge 側で固定されるので、角度ごとに別人になる事故が起きない（自動インクリメントの index widget だと上流が randomize のとき6角度6人になる、と明記されている）。

### 正直な限界

README 自身が「これは **prompt-level consistency** であり、pixel-level の同一性保持ではない」と書いている。
diffusion は直前に描いたものを記憶しないので、角度間の顔のドリフトは残る。**そこはLoRAで埋める**のが前提の設計。

## 白黒漫画での使い方

- `prompt_text` は**自然文**。Danbooru タグ語彙のモデル（Animagine / Illustrious）にそのまま入れても効きが鈍いので、
  タグ系に挿すときは [[entities/prompt-generation-models|TIPO]] でタグ化するか、`character.json` を自前で持って2層レンダリングする（[[concepts/model-agnostic-prompt-grammar]]）。
- 白黒に寄せるなら、Stylebook（同作者の描画記述パック）を後段に繋ぐか、プロンプト末尾に `monochrome, greyscale, screentone, sharp lineart` を固定で足す。
- マスク/フルスーツのキャラは顔・髪・表情が自動で落ちる。`Unmask` で頭を出す。

## 組み込みの制約エンジン（自前実装の参考になる）

README に列挙されている禁止則は、そのまま**プロンプト生成器のバリデーション仕様**として流用できる。

- 屋内に「空からの光」を出さない / 屋外に「窓明かり」を出さない
- 手に物を持つポーズと「両手が自由」を両立させない
- 巨体キャラは close-up だけにしない（比較対象が消えて巨体に見えない）
- コートは寒いときだけ、夏には出さない
- 衣装が既にネックレスを名指ししていたら、追加で jewelry を足さない

## 導入

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/EnragedAntelope/comfyui-identity-forge
```

Python依存なし。ComfyUI Manager からも入る。

## 関連

- データセット丸ごと作るなら [[entities/dataset-deviser]]
- 角度を骨格で固定するなら Cozy Pose Body Reference / VNCCS Pose Studio（[[sources/oss-character-lora-prompt-tools-2026]]）
