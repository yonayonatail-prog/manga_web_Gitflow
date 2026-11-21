---
name: manga-compiler-sdxl-animagine
description: Compile canonical Japanese manga direction intent (master/script.json) into Animagine XL 4.0 + LoRA Danbooru/English visual plans (build/prompts/<panel_id>.json) without modifying the canonical source. Use when compiling stale/missing Japanese panels for SDXL ComfyUI builds or updating SDXL prompt rules from post-generation feedback.
---

# Manga Compiler: SDXL (Animagine XL 4.0 + LoRA)

正本（`master/script.json`）に書かれた**モデル非依存の日本語演出意図**を読み取り、ローカル ComfyUI の **Animagine XL 4.0 + キャラ LoRA** 向けに最適化された派生 JSON（`build/prompts/<panel_id>.json` / `schemas/visual-plan.schema.json` v2）へコンパイルするスキルです。

## 鉄則（絶対厳守）

1. **正本（`master/script.json`）を絶対に書き換えない**。出力先は常に `build/prompts/<panel_id>.json`。
2. **ロック済み素材（`asset.locked: true`）を壊さない**。`status` が `locked_skip` のコマは原則再コンパイル不要。
3. **前景キャラと背景を分離する**：
   - `visual_prompt`（人物前景用）には背景情景（`alley`, `classroom`, `night sky`, `rain` 等）や色漏れ要因を書かず、必ず白背景切り抜き前提（`white background, simple background, no background`）でまとめる。
   - 背景描写は `background_prompt` へ分離出力する（`no people, no humans, no text` を必ず付与）。
4. **影絵・文字・枠線の焼き込み防止**：
   - 禁止語：`silhouette`, `isolated subject silhouette`, `frozen comic silhouette`, `stark negative space` は使用禁止（真っ黒な影絵化の元になるため）。
   - 文字・吹き出し・コマ枠は `no text, no balloons, no panel borders`＋ネガティブプロンプトで徹底除外。

---

## コンパイル手順

### Step 1: 未コンパイル / stale コマの検出

```bash
python skills/manga-compiler-sdxl-animagine/scripts/compile_visual_plan.py status master/script.json --build build --config config/local.json
```

`missing` または `stale`（正本の日本語演出意図が更新されたコマ）を抽出します。

### Step 2: コマ入力・プロジェクト固有辞書の取得

```bash
python skills/manga-compiler-sdxl-animagine/scripts/compile_visual_plan.py inspect master/script.json --panel <panel_id> --build build --config config/local.json
```

もしプロジェクト側に `master/compiler_profiles/sdxl_animagine.json` があれば、キャラ ID ごとの LoRA トリガー・性別人数タグ・固有衣装タグ・推奨 LoRA パラメータが自動マージされます（Skill 本体は作品固有設定を抱えません）。

### Step 3: 日本語演出意図 → Animagine XL 英語プロンプトへの変換規約

1. **LoRA トリガー＆人数タグ（先頭）**：
   - キャラプロファイルに定義された `trigger` と `subject_tag`（例：`mio, 1boy`）を文頭に置く。定義がなければ `character.id` や人物属性から妥当な性別・人数タグ（`1boy` / `1girl`）を付与する。
2. **ショット・カメラ（`visual.shot`）**：
   - `references/compiler_rules.json` の `shot_tags` を基準に展開する（`wide` → `wide shot, full body` 等）。
3. **ポーズ・表情・追加視覚演出（日本語 → Danbooru/英語タグ）**：
   - `visual.pose`、`visual.expression`、`visual.prompt`、`direction`、`human_name_override.visual_prompt` を読み取り、SDXL (CLIP) が解釈しやすい具体的で簡潔な英語タグ／短句に翻訳する。
   - 過剰なステレオタイプ誘発語（極端な `parted bangs` や `black-rimmed glasses` 等）は避け、ネガティブ側で抑える。
   - 作品やキャラに矛盾する語（例：マスク着用中なのに「大きく開いた笑顔」等）は書かない。
4. **線画・モノクロ品質末尾タグ**：
   - `references/compiler_rules.json` の `default_positive_suffix` を末尾に配置する。
5. **ネガティブプロンプト**：
   - `default_negative_prompt` をベースに、必要ならキャラ・コマ固有の崩れ防止語（例：`extra fingers`, `center part`, `thick outlines`）を追加する。
6. **背景プロンプト（`background_prompt`）**：
   - `background.type === "image"` かつ `background.prompt` がある場合のみ、日本語の舞台描写を英語化し、`default_background_suffix`（`no people, no humans, no text` 等）を添えて出力する。
7. **`workflow_overrides`（任意）**：
   - ワークフロー側で `bindings` が対応するパラメータ（`cfg`, `steps`, `lora_name`, `denoise` 等）のみ任意指定する。**APIキー・トークン類は絶対に含めない**。

### Step 4: 検証して派生 JSON を書き出す

生成した JSON（`visual_prompt`, `negative_prompt`, `background_prompt`, `pose_hint`, `workflow_id`, `compiler_notes`, `workflow_overrides`）を渡し、`source_visual_hash` 付与＋禁止語・日本語残留チェックを通して保存します：

```bash
python skills/manga-compiler-sdxl-animagine/scripts/compile_visual_plan.py write master/script.json --panel <panel_id> --input compiled_panel.json --build build --config config/local.json
```

複数コマ一括の場合：

```bash
python skills/manga-compiler-sdxl-animagine/scripts/compile_visual_plan.py batch-write master/script.json --input compiled_bundle.json --build build --config config/local.json
```

---

## 生成後の修正フィードバックループ（Skill の育て方）

1. **演技・ポーズ・表情・カメラ・展開を変えたい** → **正本（日本語演出意図）**を編集し、Step 1 から再コンパイル。
2. **正本の意図は合っているが、絵の崩れ・太線・色漏れ・背景混入が起きた** → 正本は変えず、Studio または `build/prompts/<panel_id>.json` 側で `visual_prompt` / `negative_prompt` / `workflow_overrides` を試行修正し、有効だったルールを **`references/compiler_rules.json`**（汎用規約）、**`master/compiler_profiles/sdxl_animagine.json`**（作品/キャラ固有）、または **`workflows/`** へ還元する。
