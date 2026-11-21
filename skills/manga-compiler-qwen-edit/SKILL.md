---
name: manga-compiler-qwen-edit
description: Compile canonical Japanese manga direction intent (master.json) into safe English prompts for Qwen-Image-Edit (RunPod vLLM-Omni) without modifying the canonical source. Enforces strict character-sheet text stripping, monochrome/no-color guards, direction isolation, and single-character pose conversion for Test A.
---

# Manga Compiler: Qwen-Image-Edit (RunPod vLLM-Omni)

正本（`master.json`）の日本語演出意図を読み取り、`Qwen/Qwen-Image-Edit-2511`（RunPod vLLM-Omni `/v1/images/edits`）向けの安全化された派生計画 JSON（`build/prompts/qwen_edit/<panel_id>.json`）へコンパイルするスキルです。

## 4つの自動防衛ルール（人力ゼロ品質担保）

1. **`panel.direction` の完全遮断（他者文脈の混入防止）**:
   - `panel.direction` には他人の動作や前後の物語文脈（「袖を握る好かれ子の手を見た瞬間〜」等）が含まれるため、作画プロンプトの生成元に使ってはならない。
   - 必ず **`visual.shot` / `visual.pose` / `visual.expression`** と **`background.prompt`** のみを参照してコンパイルする。

2. **完全英語化 ＋ キャラシ文字・矢印・多面図の除去強制**:
   - 元のキャラ設定シートに日本語注釈や矢印が入っている場合、プロンプトに日本語が残ると文字再描画を誘発する。
   - `visual_prompt`・`negative_prompt`・`background_prompt` からは日本語（ひらがな・カタカナ・漢字）を完全排除し、先頭にキャラシ文字・矢印・多面図レイアウトの無視・除去指示を必須配置する。

3. **色・赤面・LED表示の遮断 ＋ 決定論的グレースケール安全網**:
   - 「真っ赤」「赤面」「7F表示」等は `negative_prompt: "color"` を貫通して部分着色を起こす。
   - 赤面表現は必ず **`monochrome black-and-white manga diagonal ink hatching lines across cheeks`** にコンパイルし、階数表示・LED数値は作画プロンプトから除外する（文字は `screen_text` / `sfx` レイヤーの責務）。
   - 「口元に手を当てて咳払い」等の曖昧語には `empty hands, NO handkerchief, NO tissue` の不在制約を添える。
   - さらに生成後のパイプライン側で必ず RGB 彩度差 `0` のグレースケール正規化を掛ける。

4. **モード別ポーズ変換（Test A 単体モード vs Test B/C 複数参照モード）**:
   - **Test A（`test_a_single` モード：キャラシ1枚のみ参照）**: 他者の身体や衣服への直接接触（「俺の袖を掴む」等）は腕増殖・破綻の原因になるため、画面手前外へ向かう単体ジェスチャー（例: `reaching one arm toward the foreground edge as if stopping someone off-screen, no other person visible`）へ自動変換する。
   - **Test B（`test_b_previs` モード：Image 1 キャラシ ＋ Image 2 3Dプリビズ参照）**: `raw_item.previs_image`（または正本 `pose_control.composite_previs`）を指定すると、プロンプトに Image 1（キャラ同一性）／Image 2（構図・カメラ・ポーズ追従）の役割分離を組み込み、RunPod の `/v1/chat/completions` マルチモーダル `image_url` 配列経由で送信する（`/v1/images/edits` の `ref_image_b64` は vLLM-Omni で無視されるため使用しない）。
   - **Test C（`test_c_multi` モード：複数キャラシ参照・プリビズなし／あり両対応）**: `raw_item.characters`（例: `["sukareko", "ore"]` や3人配列）を指定すると、各キャラの同一性分離指示と接触許容ルールでコンパイルし、`workflow_overrides.reference_characters` 経由で `/v1/chat/completions` に順番通りの複数 `image_url` を送信する。

## 使い方

```bash
# 未コンパイル・stale コマの確認
python skills/manga-compiler-qwen-edit/scripts/compile_qwen_plan.py status master.json --build build

# コンパイル済みプラン（JSON配列または単一JSON）の検証＆書き出し
python skills/manga-compiler-qwen-edit/scripts/compile_qwen_plan.py batch-write master.json --input compiled_qwen.json --build build

# 検証済みプランを使った RunPod 生成 ＋ 通しビューア出力（Test B は --previs-map も併用可）
python scripts/qwen_runpod_pipeline.py master.json --build build --sheets sheets.json --export-viewer
```
