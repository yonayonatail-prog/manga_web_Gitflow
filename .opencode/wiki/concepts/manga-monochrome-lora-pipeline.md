---
title: 白黒漫画キャラLoRAの学習パイプライン
tags: [manga, monochrome, lora, training, screentone, lineart, gotcha]
sourceRefs:
  - https://github.com/atmikshetty/manga-finetuning
  - https://huggingface.co/Kokobayaw/PanelPainter-Project
  - https://github.com/Mukosame/Anime2Sketch
  - https://github.com/ashukae/ComfyUI-MangaScreen
  - https://github.com/mantra-inc/structure-preserving-manga-editing
  - https://github.com/ljsabc/MangaLineExtraction_PyTorch
lastReviewed: 2026-11-10
---

# 白黒漫画キャラLoRAの学習パイプライン

カラーのキャラLoRAと違い、白黒漫画には**線・ベタ・網点**という3値しかない。
この制約がデータセット作成と学習の両方に効いてくる。

## ステージ構成

```text
漫画ページ(自作)
   │ ① コマ切り出し + セリフ白塗り + 重複排除
   ▼
コマ画像
   │ ② 線画正規化（線を揃える / ベタを分離）
   ▼
正規化コマ
   │ ③ 同一キャラのショット選定（正面・斜め・横・後ろ・表情）
   ▼
参照セット ──▶ ④ プロンプト量産（角度/表情）──▶ ⑤ 生成で水増し
   │                                              │
   └──────────── ⑥ キャプション ◀────────────────┘
                        │
                        ▼
                  ⑦ kohya / musubi / OneTrainer
                        │
                        ▼
                  ⑧ 固定seedで検証
```

**①〜⑧は独立したツールでよい。** 1本でやるOSSは無い（[[sources/oss-character-lora-prompt-tools-2026]]）。

## ① コマ切り出し・文字消し・重複排除

- **manga-finetuning**（atmikshetty）がこの工程をCLIで持つ: パネル抽出、セリフ白塗り、**dHash による重複排除**、trigger キャプション、**character camera captions**、Kohya ラッパー、artifact manifest。dataset/weights は同梱せず権利を分離する設計。
- セリフ白塗りは「吹き出しを白で塗る」だけでなく、**背景の線を壊さない**ことが重要。線を保ったまま文字だけ消すなら `structure-preserving-manga-editing` の text-removal（Manga109-s で再現手順あり）。
- dHash 重複排除は必須。同じコマの連番や、ほぼ同一の差分が混ざると LoRA がそのポーズに過学習する。

## ② 線画正規化

- **AnyLine**（本リポジトリ採用済み・`manga_line`）、**MangaLineExtraction**（SIGGRAPH 2017, MIT）、**Anime2Sketch**（MIT）、**AniLines**（MIT）。
- 目的は「画風のばらつき（線の太さ・スクリーントーン密度）」を揃えること。**線を抽出してから別のトーンで塗り直す**と、学習データの線質が統一される。
- 本リポジトリは既に `人物をモノクロ化 → AnyLine の線を元の塗りに合成 → SAM` という順序で通している（`README.md` L79）。この順序はキャラLoRAの前処理にもそのまま流用できる。

## ③ ショット選定の最低ライン

| 項目 | 目安 |
|---|---|
| 枚数 | 15〜30（同一キャラ・同一画風） |
| 角度 | front / 3-4 / profile / back を最低1枚ずつ |
| 表情 | neutral / smile / 怒り / 驚き |
| 距離 | face close-up / upper body / full body |
| 除外 | ベタが潰れたコマ、網点がモアレたコマ、別人混在のコマ |

**正面〜30度を必ず入れる。** 45度を超えると顔の同定が効きにくい（[[concepts/model-agnostic-prompt-grammar]]）。

## ④⑤ 水増し（生成で角度を足す）

- 手持ちのコマだけでは角度が足りないので、**参照1枚 → 多角度**を生成で補う。
- 生成側の選択肢は [[entities/dataset-deviser]]（24 shots）か [[entities/comfyui-identity-forge]]（Turnaround 6 / Expression 6-10）。
- 構図はプロンプトで祈らず **OpenPose 骨格で固定**する（Cozy Pose Body Reference の8角度など）。テキストで「40度左へ」は効かない。

## ⑥ キャプション

- **タグ系ベース**（Animagine / Illustrious / NoobAI / Pony）: `monochrome, greyscale, screentone, sharp lineart` を固定サフィックスにし、可変要素（角度・表情・衣装）を列挙。正体は書かない。
- **散文系ベース**（Flux / Qwen）: 自然文。`dataset-deviser` の `--caption-style prose`。
- キャプションの健全性チェック（空・短すぎ・trigger欠落・**全ファイル同一**）を必ず回す。全同一はキャプショナが壊れたサイン。

## ⑦⑧ 学習と検証の注意

- **グレースケール化したカラーページで学習しない。** PanelPainter v1 は「カラーページを単純にデサチュレートした7,000枚」で学習して失敗し、v2 で「本物の線画」方式に作り直している。**実線画と合成グレーは別分布**。
- **Offset Noise は白黒で効く。** 真っ白・真っ黒に振り切れた画像は学習されにくいので、Offset Noise で緩和する（OneTrainer 系の知見）。
- **網点はキャラではなく画風。** スクリーントーンのテクスチャまでキャラLoRAに覚えさせると、ベタ表現のコマで破綻する。分離したいならスタイルLoRAに置く。
- **検証は固定seed**で。`dataset-deviser` は毎epoch同じ8プロンプトを同seedで描いて checkpoint 比較用のスコアシートを出す。
- 学習率・dim はカラーと同様（dim 8〜16、15〜30枚なら10〜15 epoch が起点）。

## このリポジトリとの関係

- 生成側は `Animagine XL 4.0 → AnyLine → SAM3` が実機確認済み（`config/local.json`）。**キャラLoRAはこの系に挿す**のが最短で、語彙も Danbooru タグで揃う。
- `bindings` に `lora_name` / `pose_image` の受け口がある（`README.md` L97-104）ので、学習済みLoRAとポーズ参照は既に流し込める。
- 未実装なのは「③〜⑥（ショット選定・プロンプト量産・キャプション）」の上流。ここをスキル化するのが次の一手。
- Mock mode は GPU / planner / ComfyUI / ネットワーク不要で通す必要がある（`AGENTS.md`）。**プロンプト生成層は純粋関数として切り出せば mock で検証できる**。
