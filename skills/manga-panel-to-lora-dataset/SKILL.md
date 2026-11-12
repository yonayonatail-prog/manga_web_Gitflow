---
name: manga-panel-to-lora-dataset
description: 完成した漫画のコマ画像（またはビルド済み前景アセット）と master/script.json から、キャラクター別のSDXL LoRA学習用データセット（images / caption / manifest.json / review.json / rejected）を生成・査定する。第1話などの採用コマから有効な教師データ枚数を計測し、不足アングル・表情を特定して manga-character-sheet（Gemini追加生成）や training/sdxl-lora.ipynb（Google Colab学習）へ橋渡しするときに使用する。
---

# manga-panel-to-lora-dataset Skill

漫画の採用コマ画像と `master/script.json` を入力とし、**LoRA学習そのものではなく、失敗しにくい高品質な教師データセットへの変換とカバレッジ査定（有効枚数・不足リストの算出）** を行うSkill。

## 設計原則（最優先ルール）

1. **コマ画像を無選別で全部入れない**
   - 漫画のコマは「斜め顔のアップ」に偏りやすく、吹き出し・枠線・効果線・他キャラの重なりが含まれる。
   - 演出上のノイズや低解像度画像をそのまま学習させると、LoRAが「キャラ固有の特徴」と「漫画演出・線のボケ」を混同して破綻する。
2. **正本（`master/script.json`）の不変性と来歴（Provenance）の完全追跡**
   - `master/script.json` は読み取り専用として扱い、絶対に書き換えない。
   - すべての抽出画像・除外画像について、元の `panel_id`、元画像SHA-256ハッシュ、切り抜き座標（BBox）、生成元/利用条件（`training_consent`）、採否理由を `manifest.json` に記録する。
3. **最初に「何枚の有効な教師データが得られるか」を定量査定する**
   - `review.json` にキャラ別の採用枚数と「角度 × ショットサイズ × 表情」のマトリクスを出力する。
   - これにより、**「Google Colabで今すぐ学習してよいか」「Gemini（`manga-character-sheet`）でどのアングルを何枚追加生成すべきか」** を学習前に判断できるようにする。

---

## ハードウェア前提と解像度ガードレール（RTX 5060 Ti 8GB / Colab 基準）

初めてのLoRA作成での失敗（線のボケ・過学習・VRAM不足によるクラッシュ）を防ぐため、以下の解像度・サイズの上下限を厳守する。

### 1. 教師データ画像（切り抜き後）の解像度上下限
- **推奨下限（合格ライン）**: **長辺 `512px` 以上**（短辺 `384px` 以上）
- **救済下限（条件付き合格）**: **長辺 `448px` 〜 `511px`**
  - ※ `384px` まで下げると、SDXL学習解像度（[`training/sdxl-lora.ipynb`](../../training/sdxl-lora.ipynb) の既定 `768px` または `1024px`）へ拡大された際にGペンの主線がボケてしまい、生成される絵の線が甘くなる原因になる。そのため **`448px` 未満は一律 `low_resolution` として `rejected/` へ送る**（`448px〜511px` は線の鮮明度スコアが高い場合のみ採用し、`review.json` で注意フラグを付ける）。
- **上限（リサイズキャップ）**: **長辺最大 `1024px`**
  - 切り抜き後の長辺が `1024px` を超える場合は、アスペクト比を維持したまま長辺 `1024px`（Lanczos補間）に縮小して書き出す。
  - **理由**:
    1. Studio のデータセットZIP上限（[`server/comfy-studio.mjs`](../../server/comfy-studio.mjs) の `256MB` 制限）を超えないため。
    2. Colab での Latent キャッシュ作成時のメモリスパイクを防ぐため。

### 2. ローカル推論環境（RTX 5060 Ti 8GB VRAM）との整合性
- **学習（Google Colab）**:
  - 切り抜き（SAM 2.1）・タグ付け（WD14）・学習（`sd-scripts`）は **Google Colab（T4 16GB / L4 24GB）** で実行する。
  - [`training/sdxl-lora.ipynb`](../../training/sdxl-lora.ipynb) の既定設定（`Animagine XL 4.0`, `RANK = 16`, `RESOLUTION = 768`）にそのまま接続できる形式で出力する。
- **作画推論（ローカル RTX 5060 Ti 8GB VRAM / ComfyUI）**:
  - 8GB VRAM 環境の ComfyUI で SDXL + LoRA（Rank 16, fp16）を安定稼働させるスイートスポットは **生成解像度 `512×768` 〜 `768×1024`（最大でも `832×1152`、batch_size=1）** である（[`workflows/character_animagine.api.json`](../../workflows/character_animagine.api.json) 準拠）。
  - 教師データ側も長辺 `512px〜1024px`（Colab学習時 `RESOLUTION = 768`）に揃えておくことで、ローカル 8GB VRAM で `768×1024` 出力した際に最も線の密度と再現度が高くなる。
  - ※ ローカルで複数ControlNetや高解像度Hires.fixを重ねて8GB VRAMを超える場合のみ、RunPod Serverless または Gemini 生成へのフォールバックを検討する。

---

## 工程①〜⑥ の処理定義と判定基準

```mermaid
flowchart TD
    S["入力: master/script.json + コマ画像 / build前景RGBA"] --> P1["① キャラ特定 & Provenance確認"]
    P1 --> P2["② 人物抽出 (既存前景RGBA または SAM 2.1)"]
    P2 --> P3{"③ 品質判定ゲート"}
    P3 -- "不合格 (解像度不足/顔欠損/被り)" --> REJ["rejected/ + manifest.json記録"]
    P3 -- "合格" --> P4["④ データ整理 & 3軸タグ付け"]
    P4 --> P5{"⑤ 重複除去 & バケット上限"}
    P5 -- "類似過多 / 同一構図4枚超" --> REJ
    P5 -- "採用" --> P6["⑥ 書き出し (images/ + manifest.json + review.json)"]
    P6 --> GAP{"有効枚数 >= 15枚 & 必須角度充足?"}
    GAP -- "不足あり" --> GEM["manga-character-sheet で不足角度のみGemini追加生成"]
    GAP -- "充足" --> COLAB["training/sdxl-lora.ipynb (Colab学習)"]
```

### 工程①：キャラ特定（ソース紐付け＆来歴ゲート）
1. **入力画像の優先解決**:
   - **第1優先（推奨）**: `build/` または `.manga/revisions/` にある **前景単体のRGBA PNG**（吹き出し・背景・枠線が合成される前のキャラクター単体レイヤー）。
   - **第2優先**: 完成コマ画像（または `panel.background.file` / `/assets/<panel_id>.png`）。
2. **キャラクターIDの対応付け**:
   - `master/script.json` の `panels[].visual.character` を参照し、`characters[].id`（例: `nao`, `aoi`, `maou`）と紐付ける。
   - コマ内に複数キャラが登場する場合（ト書き `direction` や検出人物数が2以上）は `multi_character_panel: true` としてマークし、単一キャラとして確実に分離できた場合のみ次工程へ進める。
3. **Provenance（出典・学習利用可否）の確認**:
   - 各画像の来歴情報（生成モデル、シード、手描き/AIの別、利用許諾 `training_consent`）を確認する。
   - `training_consent` が `"allow"` 以外（`"restricted"` または `"unknown"`）の画像は学習データから除外する（理由コード: `license_not_allowed`）。

### 工程②：人物抽出（SAM 2.1 切り抜き＆背景正規化）
1. **セグメンテーション**:
   - 前景RGBAが存在する場合はそのアルファマスクを利用する。
   - 完成コマ画像からの抽出時は、Colab GPU上で **Grounding DINO / YOLOv8 + SAM 2.1 (`sam2.1_hiera_large` または `sam2.1_t.pt`)** を用いて人物マスクを取得する（マスク信頼度 `< 0.70` は `low_segmentation_confidence` で除外）。
2. **背景の純白正規化とクロップ**:
   - 切り抜いた人物の背景は、漫画の背景トーンや効果線を完全に消去するため **純白（`#FFFFFF`）** で塗りつぶす。
   - 人物バウンディングボックスの周囲に **10%の余白（パディング）** を持たせてクロップし、長辺が `1024px` を超える場合は長辺 `1024px` にリサイズする。

### 工程③：品質判定（自動リジェクト基準）
以下のいずれか1つでも基準を満たさない画像は `images/` に入れず、`rejected/` に保存して `manifest.json` に理由コードを記録する。

| 検査項目 | 合格基準（採用条件） | リジェクト理由コード |
| :--- | :--- | :--- |
| **1. 解像度（サイズ）** | 切り抜き後の人物BBox長辺が **512px以上**（救済下限 **448px以上** かつ線画鮮明度合格）。448px未満は無条件除外 | `low_resolution` |
| **2. 顔検出・欠損** | `yolov8_animeface` 等で顔が1つ明確に検出（`conf >= 0.65`）され、目・輪郭が欠損していないこと（※ `back` アングル枠のみ顔未検出を許容） | `face_missing_or_unclear` |
| **3. 吹き出し・文字被り** | `script.json` の `dialogue[].balloon` 矩形および `sfx[]` との重なりが **顔領域 0% / 体領域 15%以下** かつ、マスク内部に吹き出しの白抜き欠けがないこと | `balloon_overlap` |
| **4. 枠線・画面端の途切れ** | 頭部（上端・左右端）がコマ枠で切り落とされていないこと（頭部見切れ率 **5%以下**。バストアップの下端切れは許容） | `severe_cropping` |
| **5. 他キャラ・効果線混入** | 他キャラの体・手や濃い集中線がマスク内に残っていないこと（他人物マスクとのIoU **10%以下**） | `character_occlusion` / `effect_noise` |

### 工程④：データ整理・タグ付け（3軸分類＋可変特徴の記述）
合格画像をキャラ別フォルダに振り分け、`script.json` の `visual` 属性（`shot`, `pose`, `expression`）と **WD14 Tagger v3** の推論結果を統合して以下の3軸に分類する。

1. **Angle（角度）**: `front`（正面） / `three_quarter`（斜め） / `side`（横顔・側面） / `back`（背面）
2. **Shot（サイズ）**: `close_up`（顔アップ） / `upper_body`（バストアップ〜腰） / `full_body`（全身）
3. **Expression（表情）**: `neutral`（通常・無表情） / `smile`（笑顔） / `serious_tense`（真剣・緊張・怒り） / `comic_surprised`（驚き・焦り・ギャグ顔）

### 工程⑤：重複除去（類似構図の間引き＆バケット上限）
1. **類似画像の統合（Near-Duplicate 除去）**:
   - 同一キャラ内で **pHash / dHash** および **CLIP / DINOv2 埋め込みのコサイン類似度** を計算する。
   - コサイン類似度 `>= 0.92`（またはハミング距離 `<= 6`）の類似ペアは、**「長辺解像度 × 顔検出信頼度」が最も高い1枚のみを採用**し、残りを `rejected/`（理由コード: `near_duplicate`）に移す。
2. **バケット上限キャップ（構図偏り防止）**:
   - 同一の「`Angle` × `Shot`」バケット（例: `three_quarter` × `close_up`）は **最大4枚まで** とする。
   - 5枚目以降は品質スコア順に間引き、`rejected/`（理由コード: `bucket_overflow`）に移す。
   - 特殊演出顔（デフォルメギャグ顔・激しい顔芸）は全体の **15%以下（最大2枚）** に制限し、通常頭身の顔が崩れるのを防ぐ。

### 工程⑥：kohya用書き出し & カバレッジ査定
1. **キャプション（`.txt`）の生成ルール**:
   - [`skills/manga-character-sheet`](../manga-character-sheet/SKILL.md) の2層ルールと完全互換にする。
   - **書かないもの（トリガーワードに学習させる固有特徴）**: 髪型、髪色、瞳、基本体型、固定の顔立ち。
   - **書くもの（可変要素＋画風サフィックス）**:
     ```text
     <trigger_word>, <angle_tag>, <shot_tag>, <expression_tag>, <pose_and_prop_tags>, <costume_variant_if_any>, monochrome, greyscale, screentone, sharp lineart, white background
     ```
2. **Studio / Colab 連携エクスポート**:
   - 正規出力先 `datasets/character_<id>/` に加え、`--sync-studio` 指定時は採用ペアを `build/characters/<id>/dataset/`（`001.png` + `001.txt`）にも同期する。これにより Studio の「ComfyUI・LoRA → Colab学習」ボタン（`/api/lora/dataset`）および [`training/sdxl-lora.ipynb`](../../training/sdxl-lora.ipynb) でそのまま読み込める。

---

## 出力ディレクトリ構造とファイル契約

```text
datasets/
  character_<id>/
    images/
      0001.png          # 採用画像（純白背景・長辺512〜1024px）
      0001.txt          # kohya用キャプション（trigger + 可変要素 + 画風サフィックス）
      0002.png
      0002.txt
    rejected/
      p001_02_nao.png   # 不採用・間引き画像（目視確認・手動復活できるように保持）
    manifest.json       # 全候補（採用・不採用両方）の出典・ハッシュ・BBox・判定理由
    review.json         # 有効枚数サマリ・角度×サイズ分布・不足アングル（Gemini追加生成リスト）
```

スキーマ定義ファイル：
- [`schema/manifest.schema.json`](./schema/manifest.schema.json)：`manifest.json` のJSONスキーマ
- [`schema/review.schema.json`](./schema/review.schema.json)：`review.json` のJSONスキーマ

---

## カバレッジ査定と Gemini 追加生成への接続基準（`review.json`）

工程⑥完了時、`review.json` の `readiness` フィールドで以下の3段階の判定を出す。

| 判定ステータス | 条件 | 推奨アクション |
| :--- | :--- | :--- |
| **`ready_for_training`** | 有効採用枚数が **15〜30枚** かつ、必須バケット（正面・斜め・側面の `upper_body`、および正面 `full_body`）がすべて1枚以上埋まっている | そのまま [`training/sdxl-lora.ipynb`](../../training/sdxl-lora.ipynb) で SDXL LoRA 学習を開始する |
| **`needs_augmentation`** | 有効採用枚数が **5〜14枚**、または特定アングル（横顔 `side`、全身 `full_body`、背面 `back` など）が欠落している | 下記の連携コマンドで、**最も綺麗に描けている採用コマ1枚を `--source` にして [`manga-character-sheet`](../manga-character-sheet/SKILL.md) の不足カット（`--only`）だけを追加生成**し、データセットにマージする |
| **`insufficient_source`** | 有効採用枚数が **4枚以下**（登場コマが少ないサブキャラ等） | コマからの抽出を主軸にせず、ベストな1コマを種画像にして [`manga-character-sheet`](../manga-character-sheet/SKILL.md) で三面図＋表情シート一式を生成してデータセット化する |

### 不足分の Gemini 追加生成コマンド連携例

`review.json` で例えば `character_aya` の「左右側面（`02-left`, `03-right`）・背面（`04-back`）」が不足と判定された場合、`images/0001.png`（ベストな正面コマ）を種にして不足分だけを Gemini で生成する：

```bash
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id aya \
  --source datasets/character_aya/images/0001.png --style mono \
  --only 02-left,03-right,04-back
```
