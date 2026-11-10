---
name: manga-novel-to-script
description: 小説・あらすじ・プロット本文を、日本語中心の漫画台本 JSON (novel-script.schema.json) に翻案・検証し、後段の manga-script-pack へ渡すための前段スキル。
---

# manga-novel-to-script

小説データしかなく漫画台本がない場合に、**前段として日本語の漫画台本（時間・物語設計図）を作る**スキルです。

## 役割分担（重要）

- **このスキルが担当すること（物語・日本語ト書き）**:
  - ページごとの `context_before`（前段までの状況）と `story_position`（物語上の位置・引き）
  - コマごとの `story_role`、サイズ感（`large`/`medium`/`small`）、日本語の情景・人物表情・動作（`visual_jp`）
  - 日本語セリフ・モノローグ・ナレーション・SFX、および `direction_intent`（演出意図）・任意の吹き出し演出ヒント（`balloon_shape_hint` 11種 / `tail_style_hint` 5種）
- **このスキルがやらないこと（後段 `skills/manga-script-pack` に任せる）**:
  - コマの `[x, y, w, h]` 精密座標や `composition.tree`
  - フキダシの空間座標・詳細幾何
  - 画像生成用の英語プロンプト（`visual.prompt`）・`seed`・`line`/`segment` 設定

---

## 実行フロー（リポジトリルートから）

### 1. （任意）過去の参考漫画パターン／作風スキルを明示的に参照

`skills/manga-name` で抽出した任意の `patterns.yaml` がある場合、または特定の作風スキル（例: シュールギャグ・会話劇用の `skills/manga-style-surreal-gag/`）を**意図的に上乗せしたい場合のみ**、明示的に指定して構造候補を参照します。**未指定時は特定作風に偏らない中立な台本設計を行います。**

```bash
# 独自に抽出した patterns.yaml を引く場合
python skills/manga-novel-to-script/scripts/script_tools.py suggest-patterns path/to/patterns.yaml --beat inciting

# 作風スキル（例: surreal-gag）を明示的に上乗せする場合のみ --style を指定
python skills/manga-novel-to-script/scripts/script_tools.py suggest-patterns --style surreal-gag --beat escalation
```

### 2. 小説から日本語台本 JSON を作成

`prompts/novel-to-script.md` を用いて `schema/novel-script.schema.json` 準拠の JSON（例: `build/novel_script.json`）を生成します。

### 3. バリデーション & 変換

```bash
# 台本 JSON の検証（認知負荷の目安などは ADVISORY として警告のみ出し、絶対ルール化しない）
python skills/manga-novel-to-script/scripts/script_tools.py validate build/novel_script.json

# 人間確認用 Markdown の出力（任意）
python skills/manga-novel-to-script/scripts/script_tools.py render-md build/novel_script.json --out build/novel_script.md

# 後段 manga-script-pack 用の Manga Gitflow 互換骨格 master.json を出力
python skills/manga-novel-to-script/scripts/script_tools.py to-master-skeleton build/novel_script.json --out build/master_skeleton.json
```

### 4. 後段 `skills/manga-script-pack` へ渡す

生成された `master_skeleton.json`（または `novel_script.json`）を `skills/manga-script-pack/SKILL.md` の手順に渡し、`composition` や `visual.prompt`（英語プロンプト）・フキダシ配置を整えて `master/script.json` として完成させます。
その後は Studio 上の人間修正＋`direction_note` から `scripts/extract_knowledge.mjs` で継続的に知見を吸い上げられます。
