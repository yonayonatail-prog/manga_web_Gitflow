---
title: 漫画キャラLoRA向け「プロンプト生成」OSS 調査（2026-11）
tags: [lora, character-sheet, prompt-generation, manga, monochrome, oss, survey]
sourceRefs:
  - https://github.com/EnragedAntelope/dataset-deviser
  - https://github.com/EnragedAntelope/comfyui-identity-forge
  - https://github.com/RishiDesai/CharForge
  - https://github.com/atmikshetty/manga-finetuning
  - https://huggingface.co/p1atdev/dart-v2-base
  - https://huggingface.co/Camais03/camie-tagger
  - https://github.com/AHEKOT/ComfyUI_VNCCS_Utils
  - https://github.com/cozymantis/pose-generator-comfyui-node
  - https://github.com/Mukosame/Anime2Sketch
  - https://github.com/ashukae/ComfyUI-MangaScreen
lastReviewed: 2026-11-10
---

# 漫画キャラLoRA向け「プロンプト生成」OSS 調査（2026-11）

## 結論（先に）

**「漫画の数ページ → 白黒キャラシート → 多角度プロンプト → LoRA」を1本で完結させるOSSは、2026年11月時点で存在しない。**
存在するのは、役割ごとに分割された部品であり、実務的には次の3層に分かれる。

| 層 | 役割 | 代表OSS | モデル非依存度 |
|---|---|---|---|
| ① プロンプト生成層 | キャラ仕様 → 角度/表情ごとのプロンプト文字列 | [[entities/comfyui-identity-forge\|Identity Forge Turnaround]]、[[entities/prompt-generation-models\|TIPO / DART / DanTagGen]] | **高い**（文字列を出すだけ） |
| ② データセット生成層 | 参照1枚 → 24枚のショット計画 + キャプション + 学習config | [[entities/dataset-deviser\|Dataset Deviser]]、CharForge | 中（生成エンジンは要選択） |
| ③ 漫画白黒の前処理層 | コマ切り出し・文字消し・線画正規化・網点 | manga-finetuning、AnyLine / MangaLine、MangaScreen | **高い**（画像処理） |

「モデルをあまり選ばない」という要求に対しては、**①を文字列（プロンプト）で受ける**のが正解。
②や③は画像を出すのでモデルに縛られるが、①は `prompt_json` / タグ列 / 散文のどれでも吐けるため、
Animagine・Illustrious・NoobAI・Flux・Qwen のどれにでも流し込める。
設計指針は [[concepts/model-agnostic-prompt-grammar]] にまとめた。

> 注: 本ページはWeb検索と公開READMEに基づく。各リポジトリの実地ビルド・実生成は未検証。

## 統合型（「参照1枚 → LoRAデータセット」まで行くもの）

| ツール | 形態 | 角度展開 | キャプション | ベースモデル依存 | License |
|---|---|---|---|---|---|
| **Dataset Deviser** | ローカルWeb UI + CLI | character 24 shots（角度・ポーズ・表情・現場） | prose / Danbooru tags / e621 tags / WD / Z3D | 生成は Qwen-Image 2.1（local）or Gemini（cloud）。**出力は trainer 非依存**（ai-toolkit / kohya / musubi / Fizgig） | MIT |
| **CharForge** | Python CLI | character sheet + 表情 + 照明 + PuLID | LoRACaptioner（自動） | **Flux.1-dev 固定** | 要確認 |
| **manga-studio** | FastAPI + ComfyUI | `--charsheet` で参照シート生成 | キャラ別 trigger レジストリ | SDXL / Illustrious / NoobAI 系 | 要確認 |

- **Dataset Deviser** が要求に最も近い。理由は (a) キャプション形式をモデル系に合わせて切り替えられる、(b) `--shot-style anime` / `ink line art` / `custom "halftone dots"` で**白黒漫画の画風に寄せられる**、(c) 「同じ服ばかりだと衣装をキャラとして学習してしまう」「小物が全ショットに複写される」という2大失敗を既定で潰している。
- **CharForge** は Flux 前提なので、白黒漫画の線画スタイルには合いにくい。
- 生成エンジンが Qwen-Image / Gemini である点は注意。**「プロンプト計画」と「描画」が分離できるか**が乗り換えコストを決める。

## プロンプト生成だけをやるもの（＝モデル非依存）

### 角度・表情のプロンプトを機械的に量産する

- **ComfyUI Identity Forge / Turnaround** — キャラを `prompt_json`（解決済みの仕様）として持ち、Turnaround ノードが front / three-quarter / profile / back の**プロンプトのリスト**を出力する。1回のキューで全角度が回り、`view_label` を Save Image の filename_prefix に繋ぐと `1-front` `2-three-quarter-left` の連番でディスクに並ぶ。**描画モデルを問わない**のが最大の利点。Expression Sheet（6/10表情）、Outfit Sheet、Age Progression も同じ仕組み。
- **Identity Forge 本体** — 制約エンジン付きのドロップダウン群から自然言語の人物記述を組み立てる。`subject_text`（人物＋衣装のみ、ポーズ・背景なし）を切り出す出力があるので、**キャラLoRAの正体記述**としてそのまま使える。

### タグ言語でプロンプトを増幅する（Danbooru系モデル向け）

- **TIPO**（KBlueLeaf, `z-tipo-extension`）— タグと自然言語の両方を扱える小型LLM。**後継の DanTagGen より入力に寛容**で、「long blue hair」のような語順でも壊れない。
- **DanTagGen (DTG)** / **DART v2**（p1atdev, Apache-2.0）— タグ列の補完。ComfyUI では `ComfyUI-DanTagGen` / `ComfyUI-Dart` / `ComfyUI-Danbooru-Tags-Upsampler` から使える。
- いずれも**出力は単なる文字列**なので、モデル選択とは独立。ただし語彙が Danbooru なので、**Illustrious / NoobAI / Pony / Animagine 系でしか意味を持たない**（Flux / Qwen 系は散文エンコーダ）。

### 既存コマからキャラのタグを起こす

- **Camie Tagger v2**（ONNX, 70,527タグ, artist/copyright も出る）/ **WD14**（定番・全ツールが認識）/ **PixAI Tagger**（作品名同定が強い）。
- 白黒の漫画コマでもそのままタグ付けできる。**WD14 は general/character しか出さない**ため、artist やシリーズが必要なら Camie を併用する。

## 角度を「画像側」で固定するもの（プロンプトが苦手な部分の代替）

テキストで「カメラを40度左へ」と書いても、元ポーズのコピーか硬い近似にしかならない（Fisher Pose の指摘）。
角度の担保は**骨格・3Dを入力にする**方が確実で、こちらは ControlNet 側が吸収するため**モデル非依存度が高い**。

- **Cozy Pose Body Reference** — 8角度（0〜315度, 45度刻み）の手描き OpenPose 骨格PNGを返すだけのノード。推論ゼロ。**全パネルの骨格を同一人物に揃えられる**のがターンアラウンドの要。
- **VNCCS Pose Studio** — 3Dマネキン＋カメラ＋ライティング＋ポーズライブラリ。最大4キャラ、マルチポーズのシート出力。
- **Fisher Pose**（Qwen-Image 2.1 用）/ **Blender + ComfyUI-CUP** — 3Dからの完全な orthographic 制御。ただしベースモデルかBlender工程に縛られる。

## 漫画白黒に特化した前処理

- **manga-finetuning**（atmikshetty）— **コマ抽出、セリフ白塗り、dHash 重複排除、trigger キャプション、character camera captions、Kohya ラッパー**。まさに「漫画ページ → 学習データ」の側。dataset/weights は同梱しない設計で、権利管理を分離している。
- **AnyLine / MangaLineExtraction**（SIGGRAPH 2017, MIT）/ **Anime2Sketch**（MIT）/ **AniLines** — 線画抽出。本リポジトリは既に AnyLine（`manga_line`）を採用済み（`config/local.json`）。
- **ComfyUI-MangaScreen**（MIT）— 線を保ったまま平坦化＋実網点＋ベタ＋コマ枠。`Manga-Lite` は編集モデル不要。
- **structure-preserving-manga-editing**（mantra-inc）— 文字消しと網点合成を Qwen Image Edit / FLUX Kontext で。Manga109-s での再現手順つき。

白黒学習の落とし穴は [[concepts/manga-monochrome-lora-pipeline]] に分離した。

## このリポジトリへの接続点

- 既に `bindings` で `lora_name` / `pose_image` をコマ生成へ流せる（`README.md` L97-104）。つまり**キャラLoRAとポーズ参照の受け口は実装済み**で、欠けているのは「シート生成とプロンプト量産」の上流だけ。
- 既存の生成系は `Animagine XL 4.0 → AnyLine → SAM3`（`config/local.json`）。**キャラLoRAは Animagine 系（Danbooruタグ語彙）に挿す**のが最短。
- したがって第一候補は「**Dataset Deviser の shot plan + Danbooru caption を、生成だけ既存ワークフローに差し替える**」、第二候補は「**Identity Forge Turnaround のプロンプト列を `panel.visual.parameters` に流す**」。
- スキルとして包むなら `skills/manga-gemini-generate` と同じ「SKILL.md + tools/ + 出力契約」の型に合わせる。

## 見送ったもの / 注意

- **Flux-2 Multi-Angles LoRA**（72 poses）、**Qwen-Edit Multiple-angles**、**CharacterSheet (TripleView/QuadView)**、**MiniMax H3 系**（H3-Character-Sheet-Designer / Muse-CharacterSheet-H3）は強力だが**ベースモデル固定**。「モデルを選ばない」という要求とは逆向きなので、角度の基準を作る用途に限定するのがよい。
- H3-Character-Sheet-Designer は「JSON配置＋自然文プロンプトを作るだけのノード」で、生成は Core ノード。**プロンプト生成層の実装例**としては参考になる（日本語プロンプトは通りにくく英語推奨、との報告あり）。
