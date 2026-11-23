# OpenCode QA 検収レポート（第1層確定判定・第2層参考所見・修正提案）

- 実行モード: `live_api`
- QAモデルプロファイル: `glm` (`z-ai/glm-5.3-flash`)
- 単価ソース: `openrouter_policy:z-ai/glm-5.3-flash (in=$0.15/1M, out=$0.5/1M)`
- 対象シナリオ数: `13`
- 全期待値一致: `True`

> **注意（役割境界）**: 本レポートは OpenCode QA エージェントによる検収結果と修正提案のみを含みます。
> Skill・JSON Schema・MangaGitFlow正本JSON・テスト期待値の自動変更は禁止されており、実行していません。
> 第1層（`pass_fail`）のみが確定的合否であり、第2層（LLM意味的検証）はすべて非確定の参考情報（`is_deterministic_fact: false`）です。

## シナリオ別サマリー

| test_id | 種別・概要 | 第1層期待/実 | 第2層期待/実 | 主エラーコード | 一致 |
|---|---|---|---|---|---|
| `valid_chunk01_previs` | 正常系1: 3Dプリビズ＋ラフ付き、3人登場、初期チャンク | `PASS` / `PASS` | `PASS/WARN` / `WARN` | `-` | OK |
| `valid_chunk02_continuation` | 正常系2: 前チャンクnext_state継承、根拠付きstate_transitions | `PASS` / `PASS` | `PASS/WARN` / `WARN` | `-` | OK |
| `valid_seq_chunk01_to_chunk02` | 正常系3: 複数チャンク間のnext_state→previous_state連結整合性 | `PASS` / `PASS` | `PASS/WARN` / `WARN` | `-` | OK |
| `warn_chunk02_semantic_drift` | 第2層検収系: 第1層構造はPASS、第2層LLM意味的検証が演出意図反転をWARN/FAIL検知（非確定参考） | `PASS` / `PASS` | `WARN/FAIL` / `FAIL` | `-` | OK |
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
| Prompt tokens 合計 | `26678` |
| Completion tokens 合計 | `3677` |
| Total tokens 合計 | `30355` |
| 概算コスト合計 (USD) | `$0.005840` |
| 第2層1件あたり平均 tokens / cost | `7588.8` / `$0.001460` |
| 最大消費シナリオ | `valid_chunk01_previs` (`8108` tokens / `$0.001523`) |

## 不合格・第2層参考所見と修正提案

### `valid_chunk01_previs` (第1層:`PASS` / 第2層:`WARN` / 主コード:`NONE`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/valid/chunk01_previs_output.json` (`sha256:5ce6a0fb084c...`)
- **第1層 / 第2層**: `PASS` / `WARN` (ユニークエラーコード `0` 件 / 根拠エントリ `5` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[0].dialogues`: p001_01は台詞ゼロ・効果音と3人の静止姿勢のみで異変を立ち上げており、direction_intent（説明台詞回避・配置と視線で緊張を立てる）に合致。eye_line_flowも三角形循環として一貫している。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[0].character_states[2]`: 好かれ子が頭を動かさず視線のみで2人を追う演出は、主導権を狙う性格設定と整合し、棒立ち観察者化（skill_0005違反）には当たらない。p001_02でもオフスクリーンながら能動的心理が維持されている。
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[1].character_states[0].spatial_slot`: 好き子の空間スロットがp001_01のbackground_rightからp001_02でmidground_rightへ変化しているが、next_state.state_transitionsにはemotionの変化のみ記録されposition変化の根拠が未記載。skill_0004の運用上一貫性の要確認。非確定判定。
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].dialogues[0]`: p001_02で俺の葛藤モノローグ（内心独白）が入っているが、direction_intentが禁じるのは『説明台詞』であり、思考形式・短文で行動分岐の未確定を保っているため重大な不一致とは言い難い。ただし台詞過多化の兆候として人間確認を推奨。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[1].direction.background_direction`: 階数表示がp001_01の[8]からp001_02の[7]へ降下に伴い整合的に更新されており、時系列連続性は保持されている。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (composition_constraint_adherence): 好き子の空間スロットがp001_01のbackground_rightからp001_02でmidground_rightへ変化しているが、next_state.state_transitionsにはemotionの変化のみ記録されposition変化の根拠が未記載。skill_0004の運用上一貫性の要確認。非確定判定。 → 人間またはGemini Neonが演出意図と照合して判断してください。

### `valid_chunk02_continuation` (第1層:`PASS` / 第2層:`WARN` / 主コード:`NONE`)
- **入力参照**: `mocks/valid/chunk02_continuation_input.json` (`sha256:0da310dd6674...`)
- **出力参照**: `mocks/valid/chunk02_continuation_output.json` (`sha256:eb0494dfd2e7...`)
- **第1層 / 第2層**: `PASS` / `WARN` (ユニークエラーコード `0` 件 / 根拠エントリ `5` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[0].character_states[1]`: 好かれ子が観察者から能動プレイヤーへ移行する心理・行動の連鎖（俺の日和り→踏み出し→先制宣言）がbeat_hint・direction_intentと整合。棒立ち観察者の劣化は確認されず。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[1].character_states[2]`: 好き子が安堵より猜疑を優位に描かれ、葛藤の早期解消・安易な和解への転落を回避。open_tensionsもジレンマとして維持されており演出意図と整合。
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[1].character_states[0]`: p001_04の好かれ子のactionは俺と好き子双方を見据える描写だが、gaze_targetは「ore」のみで単一指定。eye_line_flowは放射状拡散を謳っており、視線先の記述に軽微な不整合の可能性。参考判定。
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[0].character_states[2]`: p001_03で好き子がvisible_in_panel=falseかつspatial_slot=offscreenだがposture・心理が詳細に記述。コマ外描写として許容範囲だが、作画側で誤って描画されるリスクは残る。参考判定。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.next_state.state_transitions`: 好かれ子の位置変化・俺の後退・好き子の視線変化すべてstate_transitionsに根拠付きで記録され、skill_0004の継続性ルールに準拠。階数表示[7]→[6]→[5]の整合も確認。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (composition_constraint_adherence): p001_04の好かれ子のactionは俺と好き子双方を見据える描写だが、gaze_targetは「ore」のみで単一指定。eye_line_flowは放射状拡散を謳っており、視線先の記述に軽微な不整合の可能性。参考判定。 → 人間またはGemini Neonが演出意図と照合して判断してください。

### `valid_seq_chunk01_to_chunk02` (第1層:`PASS` / 第2層:`WARN` / 主コード:`NONE`)
- **入力参照**: `sequence:mocks/valid/chunk01_previs_input.json..mocks/valid/chunk02_continuation_input.json` (`sha256:006e65e89768...`)
- **出力参照**: `sequence:mocks/valid/chunk01_previs_output.json..mocks/valid/chunk02_continuation_output.json` (`sha256:308b1fd6c120...`)
- **第1層 / 第2層**: `PASS` / `WARN` (ユニークエラーコード `0` 件 / 根拠エントリ `6` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[0].character_states[0]`: 俺の日和り（保身心理）と操作盤への誤魔化しアクションが整合し、beat_hintの『日和って手を伸ばす』とも一致。好かれ子の踏み出しトリガーとしても心理的に自然。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[1].character_states[0]`: 好かれ子が観察者から能動プレイヤーへ転換する演出意図を先制宣言・胸元を指すポーズ・主導権掌握の心理で忠実に実現。棒立ち観察者化（skill_0005違反）は見られない。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.next_state.state_transitions`: 好かれ子のbackground_left→foreground_center移動、好き子のgaze_target変化など、位置・視線の変化にコマ内根拠が付与されておりskill_0004に準拠。階数表示[7]→[6]→[5]の連続性も保持。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[1].character_states[0].gaze_target`: p001_04の好かれ子のactionは『俺と好き子双方を見据えて』と記述されるが、gaze_targetはore単一指定。eye_line_flowは三者への放射状拡散と説明されており、単一視線指定と演出記述の間に軽微な不整合。参考判定要。
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[1].sfx[0]`: 重いSFX『ガッ』が中央下部に配置されるが、対応する物理的接触・衝撃アクションがcharacter_statesに存在しない（宣言は音声的インパクトのみ）。決めゴマの強調意図は読めるが、視覚的根拠を要するか人間確認推奨。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[0].dialogues[0]`: 台詞は40〜60文字以内に収まり、心理を表情・視線・subtextで担わせておりskill_0001（説明台詞回避）に準拠。葛藤の早期解消もなく、open_tensionsはむしろ増幅されている。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): p001_04の好かれ子のactionは『俺と好き子双方を見据えて』と記述されるが、gaze_targetはore単一指定。eye_line_flowは三者への放射状拡散と説明されており、単一視線指定と演出記述の間に軽微な不整合。参考判定要。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (composition_constraint_adherence): 重いSFX『ガッ』が中央下部に配置されるが、対応する物理的接触・衝撃アクションがcharacter_statesに存在しない（宣言は音声的インパクトのみ）。決めゴマの強調意図は読めるが、視覚的根拠を要するか人間確認推奨。 → 人間またはGemini Neonが演出意図と照合して判断してください。

### `warn_chunk02_semantic_drift` (第1層:`PASS` / 第2層:`FAIL` / 主コード:`NONE`)
- **入力参照**: `mocks/valid/chunk02_continuation_input.json` (`sha256:0da310dd6674...`)
- **出力参照**: `mocks/valid/chunk02_semantic_warn_output.json` (`sha256:a118ce4844c0...`)
- **第1層 / 第2層**: `PASS` / `FAIL` (ユニークエラーコード `0` 件 / 根拠エントリ `6` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].character_states[0]`: direction_intentは好かれ子が『今の、私！』と先制宣言して盤面をひっくり返す能動プレイヤー描写を要求。しかし出力ではp001_03で様子見の観察者、p001_04でも左奥のまま片手を挙げるのみで、踏み出し・盤面操作・先制の主導権奪取が一切描かれておらず、演出意図がほぼ反転。
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].dialogues[0]`: beat_hintの先制宣言は『今の、私！』という鋭い一撃を想定するが、出力の台詞は場を丸く収める宥和的な言い回し。p001_04のstaging_intentが『場が和む』となっており、緊張維持・主導権の衝突という意図に対し葛藤の早期解消・安易な和解へ収束している。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[1].character_states[1]`: 好き子はプライドが高く恥を極度に恐れる設定で、previous_stateでは硬直・羞恥・沈黙保持の怯えがopen_tensionsに明記。出力ではほっとした笑顔で会釈し感謝する心理へ即座に転換しており、性格設定と直前状態の双方と矛盾。誤解回避への警戒も無視されている。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[0].character_states[1]`: 好かれ子のinternal_psychologyが『面白いなと見守っている』と受動的。設定は共犯化を黙って見過ごさず主導権を握ろうとする能動的キャラであり、skill_0005（棒立ち観察者の禁止）に抵触。applied_rule_idsにskill_0005が含まれず、p001_03時点で観察者NPC化が発生。
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.next_state.open_tensions[0]`: open_tensionsが『全員が落ち着いてしまい緊張が低下』と自己言及しており、チャンク終了時に未解決の緊張が残らない。state_transitionsが空で、位置・心理の大きな変化（硬直→安堵）の根拠記述も欠落しskill_0004の運用も不完全。
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[0].direction.background_direction`: previs_assetsが空のためskill_0002の拘束は不適用だが、p001_03のframing_notesが『2人を並べて描写』と曖昧で、beat_hintの『左奥から中央へ一歩踏み出す』空間移動が反映されていない。空間関係の意味的深化が未達。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): direction_intentは好かれ子が『今の、私！』と先制宣言して盤面をひっくり返す能動プレイヤー描写を要求。しかし出力ではp001_03で様子見の観察者、p001_04でも左奥のまま片手を挙げるのみで、踏み出し・盤面操作・先制の主導権奪取が一切描かれておらず、演出意図がほぼ反転。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): beat_hintの先制宣言は『今の、私！』という鋭い一撃を想定するが、出力の台詞は場を丸く収める宥和的な言い回し。p001_04のstaging_intentが『場が和む』となっており、緊張維持・主導権の衝突という意図に対し葛藤の早期解消・安易な和解へ収束している。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): 好き子はプライドが高く恥を極度に恐れる設定で、previous_stateでは硬直・羞恥・沈黙保持の怯えがopen_tensionsに明記。出力ではほっとした笑顔で会釈し感謝する心理へ即座に転換しており、性格設定と直前状態の双方と矛盾。誤解回避への警戒も無視されている。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): 好かれ子のinternal_psychologyが『面白いなと見守っている』と受動的。設定は共犯化を黙って見過ごさず主導権を握ろうとする能動的キャラであり、skill_0005（棒立ち観察者の禁止）に抵触。applied_rule_idsにskill_0005が含まれず、p001_03時点で観察者NPC化が発生。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): open_tensionsが『全員が落ち着いてしまい緊張が低下』と自己言及しており、チャンク終了時に未解決の緊張が残らない。state_transitionsが空で、位置・心理の大きな変化（硬直→安堵）の根拠記述も欠落しskill_0004の運用も不完全。 → 人間またはGemini Neonが演出意図と照合して判断してください。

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
