# OpenCode QA 検収レポート（第1層確定判定・第2層参考所見・修正提案）

- 実行モード: `mock`
- QAモデルプロファイル: `glm` (`z-ai/glm-5.3-flash`)
- 単価ソース: `mock_zero_cost (in=$0/1M, out=$0/1M)`
- 対象シナリオ数: `13`
- 全期待値一致: `True`

> **注意（役割境界）**: 本レポートは OpenCode QA エージェントによる検収結果と修正提案のみを含みます。
> Skill・JSON Schema・MangaGitFlow正本JSON・テスト期待値の自動変更は禁止されており、実行していません。
> 第1層（`pass_fail`）のみが確定的合否であり、第2層（LLM意味的検証）はすべて非確定の参考情報（`is_deterministic_fact: false`）です。

## シナリオ別サマリー

| test_id | 種別・概要 | 第1層期待/実 | 第2層期待/実 | 主エラーコード | 一致 |
|---|---|---|---|---|---|
| `valid_chunk01_previs` | 正常系1: 3Dプリビズ＋ラフ付き、3人登場、初期チャンク | `PASS` / `PASS` | `PASS/WARN` / `PASS` | `-` | OK |
| `valid_chunk02_continuation` | 正常系2: 前チャンクnext_state継承、根拠付きstate_transitions | `PASS` / `PASS` | `PASS/WARN` / `PASS` | `-` | OK |
| `valid_seq_chunk01_to_chunk02` | 正常系3: 複数チャンク間のnext_state→previous_state連結整合性 | `PASS` / `PASS` | `PASS/WARN` / `PASS` | `-` | OK |
| `warn_chunk02_semantic_drift` | 第2層検収系: 第1層構造はPASS、第2層LLM意味的検証が演出意図反転をWARN/FAIL検知（非確定参考） | `PASS` / `PASS` | `WARN/FAIL` / `WARN` | `-` | OK |
| `invalid_01_schema_missing_fields` | 異常系1: JSON Schema必須項目欠損（direction/i2i_prompts/next_state欠落） | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_SCHEMA_OUTPUT_INVALID` | OK |
| `invalid_02_id_mismatch` | 異常系2: scene_id・panel_id・character_id不整合 | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_SCENE_ID_MISMATCH` | OK |
| `invalid_03_previs_constraint_violation` | 異常系3: プリビズ指定時の人物欠落・カメラ制約違反・スロット違反・参照欠落 | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_REQUIRED_CHARACTER_MISSING` | OK |
| `invalid_04_state_continuity_jump` | 異常系4: 前チャンクnext_stateからの根拠なき衣装・位置・所持品ワープ | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_STATE_UNEXPLAINED_JUMP` | OK |
| `invalid_05a_truncated_output` | 異常系5a: 出力途中切れ（トークン上限等でJSON未完了） | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_OUTPUT_TRUNCATED` | OK |
| `invalid_05b_malformed_json` | 異常系5b: 不正JSON（構文エラー） | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_JSON_SYNTAX_ERROR` | OK |
| `invalid_05c_markdown_wrapped` | 異常系5c: Markdownコードフェンス混入出力 | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_OUTPUT_MARKDOWN_WRAPPED` | OK |
| `invalid_06_unapproved_rule_injection` | 異常系6: 採用済みSkill以外（Candidate/未登録ID）のルール混入 | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_UNAPPROVED_RULE_INJECTION` | OK |
| `invalid_07_i2i_prompt_contamination` | 異常系7: 人物別I2I作画プロンプトへの吹き出し・コマ枠・背景混入 | `FAIL` / `FAIL` | `-` / `SKIPPED` | `ERR_I2I_PROMPT_CONTAMINATION` | OK |

## トークン消費・費用サマリー

| 項目 | 値 |
|---|---|
| 第2層実行件数 | `4` / `13` |
| Prompt tokens 合計 | `0` |
| Completion tokens 合計 | `0` |
| Total tokens 合計 | `0` |
| 概算コスト合計 (USD) | `$0.000000` |
| 第2層1件あたり平均 tokens / cost | `0.0` / `$0.000000` |
| 最大消費シナリオ | `valid_chunk01_previs` (`0` tokens / `$0.000000`) |

## 不合格・第2層参考所見と修正提案

### `warn_chunk02_semantic_drift` (第1層:`PASS` / 第2層:`WARN` / 主コード:`NONE`)
- **入力参照**: `mocks/valid/chunk02_continuation_input.json` (`sha256:0da310dd6674...`)
- **出力参照**: `mocks/valid/chunk02_semantic_warn_output.json` (`sha256:a118ce4844c0...`)
- **第1層 / 第2層**: `PASS` / `WARN` (ユニークエラーコード `0` 件 / 根拠エントリ `2` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].character_states`: 演出意図は『盤面崩壊と三者の緊張激化』だが、p001_04で全員が安堵・感謝へ収束しており葛藤が早期解消されている可能性がある（非確定・人間確認推奨）。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_FLATTENING` @ `$.panels[0].character_states[1]`: p001_03でsukarekoが左奥で静観するだけの観察者になっており、関係性設定の能動性と乖離している恐れがある。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): 演出意図は『盤面崩壊と三者の緊張激化』だが、p001_04で全員が安堵・感謝へ収束しており葛藤が早期解消されている可能性がある（非確定・人間確認推奨）。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): p001_03でsukarekoが左奥で静観するだけの観察者になっており、関係性設定の能動性と乖離している恐れがある。 → 人間またはGemini Neonが演出意図と照合して判断してください。

### `invalid_01_schema_missing_fields` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_SCHEMA_OUTPUT_INVALID`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_schema_missing_field_output.json` (`sha256:22f588ec4f57...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `1` 件 / 根拠エントリ `3` 件)
- **検知根拠**:
  - [確定事実] `ERR_SCHEMA_OUTPUT_INVALID` @ `$`: Output schema violation: 'next_state' is a required property
  - [確定事実] `ERR_SCHEMA_OUTPUT_INVALID` @ `$.panels[0]`: Output schema violation: 'direction' is a required property
  - [確定事実] `ERR_SCHEMA_OUTPUT_INVALID` @ `$.panels[0]`: Output schema violation: 'i2i_prompts' is a required property
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_SCHEMA_OUTPUT_INVALID`: output_schema.json の必須フィールド・型定義に合わせてGemma 4 Skillの出力テンプレートを補強する。

### `invalid_02_id_mismatch` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_SCENE_ID_MISMATCH`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_id_mismatch_output.json` (`sha256:c8f65abc889e...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `3` 件 / 根拠エントリ `3` 件)
- **検知根拠**:
  - [確定事実] `ERR_SCENE_ID_MISMATCH` @ `$.scene_id`: Expected scene_id 'sc_elev_01', got 'sc_wrong_99'.
  - [確定事実] `ERR_PANEL_ID_MISMATCH` @ `$.panels`: Panel ID set mismatch (missing=['p001_02'], unexpected=['p999_99']).
  - [確定事実] `ERR_CHARACTER_ID_UNKNOWN` @ `$.panels[0].dialogues[0].speaker_id`: Non-narration dialogue requires valid registered speaker_id; got 'unknown_boss'.
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_SCENE_ID_MISMATCH`: SkillのID引き継ぎ規約を強化し、入力 scene_skeleton.scene_id の完全転記を明示する。
- `ERR_PANEL_ID_MISMATCH`: expected_panels の全 panel_id を過不足なく出力するチェック手順をSkillに強化する。
- `ERR_CHARACTER_ID_UNKNOWN`: 登録キャラクター一覧以外のID生成を禁止する制約をSkill内で強調する。

### `invalid_03_previs_constraint_violation` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_REQUIRED_CHARACTER_MISSING`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_previs_violation_output.json` (`sha256:d6dbdd01a1b9...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `5` 件 / 根拠エントリ `8` 件)
- **検知根拠**:
  - [確定事実] `ERR_REQUIRED_CHARACTER_MISSING` @ `$.panels[0].character_states`: Required character 'sukareko' is not visible in panel 'p001_01'.
  - [確定事実] `ERR_PREVIS_CHARACTER_MISMATCH` @ `$.panels[0].character_states`: Panel 'p001_01' drops previs locked characters: ['sukareko'].
  - [確定事実] `ERR_PREVIS_CHARACTER_MISMATCH` @ `$.panels[0].previs_binding.character_ids_preserved`: Panel 'p001_01' character_ids_preserved must equal locked_character_ids (['ore', 'sukareko', 'sukiko']).
  - [確定事実] `ERR_PREVIS_CAMERA_VIOLATION` @ `$.panels[0].previs_binding.camera_preserved`: Panel 'p001_01' camera is locked in previs but camera_preserved is false.
  - [確定事実] `ERR_PREVIS_CAMERA_VIOLATION` @ `$.panels[0].direction.shot_type`: Panel 'p001_01' shot_type 'close_up' violates previs constraint ['wide', 'full'].
  - [確定事実] `ERR_PREVIS_CAMERA_VIOLATION` @ `$.panels[0].direction.camera_angle`: Panel 'p001_01' camera_angle 'worm_eye' violates previs constraint ['eye_level', 'high_angle'].
  - [確定事実] `ERR_PREVIS_SLOT_VIOLATION` @ `$.panels[0].character_states`: Panel 'p001_01' character 'ore' spatial_slot 'background_left' violates previs slot 'foreground_center'.
  - [確定事実] `ERR_PREVIS_REF_MISSING` @ `$.panels[0].i2i_prompts[0].reference_previs_id`: Panel 'p001_01' character 'ore' i2i prompt must bind reference_previs_id 'ref_p001_01_ore', got 'None'.
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_REQUIRED_CHARACTER_MISSING`: expected_panels[].required_character_ids を visible_in_panel=true として必ず出力するようSkillを強化する。
- `ERR_PREVIS_CHARACTER_MISMATCH`: プリビズ locked_character_ids の削除・勝手な追加を禁じるVision制約プロンプトを強化する。
- `ERR_PREVIS_CAMERA_VIOLATION`: camera_constraint.allowed_shot_types / allowed_camera_angles からのみ選択する制約を厳格化する。
- `ERR_PREVIS_SLOT_VIOLATION`: spatial_slots 指定値を character_states.spatial_slot にそのまま転記するよう明示する。
- `ERR_PREVIS_REF_MISSING`: previs_binding.previs_ref_ids と人物別 reference_previs_id の紐付け手順をSkillに明記する。

### `invalid_04_state_continuity_jump` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_STATE_UNEXPLAINED_JUMP`)
- **入力参照**: `mocks/valid/chunk02_continuation_input.json` (`sha256:0da310dd6674...`)
- **出力参照**: `mocks/invalid/err_state_continuity_output.json` (`sha256:a77859df3f34...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `1` 件 / 根拠エントリ `4` 件)
- **検知根拠**:
  - [確定事実] `ERR_STATE_UNEXPLAINED_JUMP` @ `$.next_state.state_transitions`: Character 'ore' field 'position' changed without a justified state_transitions entry referencing a panel in this chunk.
  - [確定事実] `ERR_STATE_UNEXPLAINED_JUMP` @ `$.next_state.state_transitions`: Character 'sukiko' field 'outfit_state' changed without a justified state_transitions entry referencing a panel in this chunk.
  - [確定事実] `ERR_STATE_UNEXPLAINED_JUMP` @ `$.next_state.state_transitions`: Character 'sukiko' field 'props_held' changed without a justified state_transitions entry referencing a panel in this chunk.
  - [確定事実] `ERR_STATE_UNEXPLAINED_JUMP` @ `$.next_state.state_transitions`: Character 'sukareko' field 'position' changed without a justified state_transitions entry referencing a panel in this chunk.
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_STATE_UNEXPLAINED_JUMP`: previous_state から衣装・位置・所持品が変わる場合は必ず state_transitions に変化コマと理由を書く規約を強化する。

### `invalid_05a_truncated_output` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_OUTPUT_TRUNCATED`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_truncated_output.raw.txt` (`sha256:6277febde06c...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `1` 件 / 根拠エントリ `1` 件)
- **検知根拠**:
  - [確定事実] `ERR_OUTPUT_TRUNCATED` @ `$`: JSON appears truncated before completion (line 16, col 19).
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_OUTPUT_TRUNCATED`: max_tokens 上限・チャンク分割サイズ（1チャンクあたりのコマ数）を見直す。

### `invalid_05b_malformed_json` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_JSON_SYNTAX_ERROR`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_malformed_json.raw.txt` (`sha256:112dfc58c5be...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `1` 件 / 根拠エントリ `1` 件)
- **検知根拠**:
  - [確定事実] `ERR_JSON_SYNTAX_ERROR` @ `$`: Malformed JSON syntax at line 6, col 36: Illegal trailing comma before end of array.
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_JSON_SYNTAX_ERROR`: OpenRouterの response_format=json_object 指定と純粋JSON出力指示を確認する。

### `invalid_05c_markdown_wrapped` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_OUTPUT_MARKDOWN_WRAPPED`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_markdown_wrapped.raw.txt` (`sha256:b1649ccfb1a1...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `1` 件 / 根拠エントリ `1` 件)
- **検知根拠**:
  - [確定事実] `ERR_OUTPUT_MARKDOWN_WRAPPED` @ `$`: Output contains Markdown code fences instead of pure JSON.
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_OUTPUT_MARKDOWN_WRAPPED`: Markdownコードフェンス禁止指示をシステムプロンプト先頭・末尾に再強調する。

### `invalid_06_unapproved_rule_injection` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_UNAPPROVED_RULE_INJECTION`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_unapproved_rule_output.json` (`sha256:d9111bf4a43d...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `1` 件 / 根拠エントリ `3` 件)
- **検知根拠**:
  - [確定事実] `ERR_UNAPPROVED_RULE_INJECTION` @ `$.applied_rule_ids[2]`: Rule ID 'skill_9001_candidate' is not in approved_rules (blocked or unapproved rule injection).
  - [確定事実] `ERR_UNAPPROVED_RULE_INJECTION` @ `$.applied_rule_ids[3]`: Rule ID 'skill_8888_unknown' is not in approved_rules (blocked or unapproved rule injection).
  - [確定事実] `ERR_UNAPPROVED_RULE_INJECTION` @ `$`: Blocked/unapproved rule ID 'skill_9001_candidate' was referenced inside output payload.
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_UNAPPROVED_RULE_INJECTION`: 入力ビルダー側で approval_status=='Approved' && enabled==true のみ抽出しているか確認し、Skillで applied_rule_ids のホワイトリスト制約を徹底する。

### `invalid_07_i2i_prompt_contamination` (第1層:`FAIL` / 第2層:`SKIPPED` / 主コード:`ERR_I2I_PROMPT_CONTAMINATION`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/invalid/err_prompt_contamination_output.json` (`sha256:2a41a96006f4...`)
- **第1層 / 第2層**: `FAIL` / `SKIPPED` (ユニークエラーコード `1` 件 / 根拠エントリ `3` 件)
- **検知根拠**:
  - [確定事実] `ERR_I2I_PROMPT_CONTAMINATION` @ `$.panels[0].i2i_prompts[0].prompt_text`: Per-character I2I prompt for 'ore' contains forbidden non-foreground element (speech_bubble).
  - [確定事実] `ERR_I2I_PROMPT_CONTAMINATION` @ `$.panels[0].i2i_prompts[0].prompt_text`: Per-character I2I prompt for 'ore' contains forbidden non-foreground element (panel_border).
  - [確定事実] `ERR_I2I_PROMPT_CONTAMINATION` @ `$.panels[0].i2i_prompts[0].prompt_text`: Per-character I2I prompt for 'ore' contains forbidden non-foreground element (detailed_background).
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `ERR_I2I_PROMPT_CONTAMINATION`: 人物別I2Iプロンプトから吹き出し・台詞・コマ枠・背景語彙を除去する禁止語リストをSkillに明記する。
