# OpenCode QA 検収レポート（第1層確定判定・第2層参考所見・修正提案）

- 実行モード: `live_api`
- QAモデルプロファイル: `deepseek` (`deepseek/deepseek-v4.1-flash`)
- 単価ソース: `openrouter_policy:deepseek/deepseek-v4.1-flash (in=$0.14/1M, out=$0.42/1M)`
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
| Prompt tokens 合計 | `27049` |
| Completion tokens 合計 | `3300` |
| Total tokens 合計 | `30349` |
| 概算コスト合計 (USD) | `$0.005173` |
| 第2層1件あたり平均 tokens / cost | `7587.2` / `$0.001293` |
| 最大消費シナリオ | `valid_seq_chunk01_to_chunk02` (`8054` tokens / `$0.001380`) |

## 不合格・第2層参考所見と修正提案

### `valid_chunk01_previs` (第1層:`PASS` / 第2層:`WARN` / 主コード:`NONE`)
- **入力参照**: `mocks/valid/chunk01_previs_input.json` (`sha256:b1e0d14407d1...`)
- **出力参照**: `mocks/valid/chunk01_previs_output.json` (`sha256:5ce6a0fb084c...`)
- **第1層 / 第2層**: `PASS` / `WARN` (ユニークエラーコード `0` 件 / 根拠エントリ `4` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[1].previs_binding`: p001_02はprevis_binding.used=falseかつcamera_preserved=falseで、プリビズ未使用のままmedium_close/three_quarterへ変更している。p001_01のcamera_constraintはlocked=true・allowed_shot_types=[wide,full]・allowed_camera_angles=[eye_level,high_angle]であり、skill_0002（3Dプリビズ指定コマはカメラ変更不可）との整合に人間判断を要する。ただしp001_02はexpected_panelsに含まれるがprev
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[1].character_states[2]`: p001_02で好かれ子はvisible_in_panel=falseかつspatial_slot=offscreenだが、action/expression/internal_psychologyには能動的な観察・先制準備が記述されている。skill_0005（全員に能動的心理・視線・利害を持たせ棒立ち観察者を作らない）の趣旨とは方向が異なるが、画面外キャラに演技を付与する記述は状態管理として曖昧で、次チャンクの位置整合（next_stateではbackground_left）と齟齬を生む可能性がある。
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].dialogues[0]`: direction_intentは説明台詞を避け配置・硬直・視線で緊張を立ち上げる方針。p001_02で内心モノローグが1件入り、俺の打算を言語化している。thought種別かつ40〜60字以内でskill_0001の範囲内だが、『説明台詞の回避』意図に対し内心説明がやや明示的で、演出判断の余地がある。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[0].character_states`: p001_01は俺・好き子・好かれ子の三人がそれぞれ察知・硬直・観察の能動的反応を持ち、relationshipsの感情的立場（庇いたい/知られたくない/主導権を握りたい）と矛盾しない。spatial_slotもspatial_slots定義（foreground_center/background_right/background_left）と一致。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (composition_constraint_adherence): p001_02はprevis_binding.used=falseかつcamera_preserved=falseで、プリビズ未使用のままmedium_close/three_quarterへ変更している。p001_01のcamera_constraintはlocked=true・allowed_shot_types=[wide,full]・allowed_camera_angles=[eye_level,high_angle]であり、skill_0002（3Dプリビズ指定コマはカメラ変更不可）との整合に人間判断を要する。ただしp001_02はexpected_panelsに含まれるがprev → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): p001_02で好かれ子はvisible_in_panel=falseかつspatial_slot=offscreenだが、action/expression/internal_psychologyには能動的な観察・先制準備が記述されている。skill_0005（全員に能動的心理・視線・利害を持たせ棒立ち観察者を作らない）の趣旨とは方向が異なるが、画面外キャラに演技を付与する記述は状態管理として曖昧で、次チャンクの位置整合（next_stateではbackground_left）と齟齬を生む可能性がある。 → 人間またはGemini Neonが演出意図と照合して判断してください。

### `valid_chunk02_continuation` (第1層:`PASS` / 第2層:`WARN` / 主コード:`NONE`)
- **入力参照**: `mocks/valid/chunk02_continuation_input.json` (`sha256:0da310dd6674...`)
- **出力参照**: `mocks/valid/chunk02_continuation_output.json` (`sha256:eb0494dfd2e7...`)
- **第1層 / 第2層**: `PASS` / `WARN` (ユニークエラーコード `0` 件 / 根拠エントリ `4` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[0].dialogues[0]`: p001_03で俺が日和りを説明する台詞を発話している。direction_intentは『日和りと一歩踏み出しを描く』であり、日和りは演技・沈黙で見せるべき心理。skill_0001の説明台詞回避原則と緊張維持の観点で、台詞過多による演出意図の希薄化が懸念される。
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[0].character_states[2]`: p001_03で好き子がvisible_in_panel=falseかつspatial_slot=offscreenとされているが、beat_hintおよびprevious_stateでは右奥に存在し硬直している。required_character_idsにも含まれており、構図上の存在感が意図より後退している可能性がある。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[1].character_states[2]`: p001_04で好き子が『助けられた安堵よりも猜疑』とされているが、直前のp001_03では『機械音で流れてほしい』と安堵しかけていた。猜疑への転換は理解可能だが、安堵から猜疑への心理的遷移が1コマ内で急激であり、感情の連続性にやや飛躍がある。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.panels[1].character_states[0]`: 好かれ子の先制宣言は、relationshipの『二人の距離が縮まる展開を先手で崩したい』および『主導権を握ろうとしている』と整合的。能動的プレイヤーとしての描写はdirection_intentに合致している。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): p001_03で俺が日和りを説明する台詞を発話している。direction_intentは『日和りと一歩踏み出しを描く』であり、日和りは演技・沈黙で見せるべき心理。skill_0001の説明台詞回避原則と緊張維持の観点で、台詞過多による演出意図の希薄化が懸念される。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (composition_constraint_adherence): p001_03で好き子がvisible_in_panel=falseかつspatial_slot=offscreenとされているが、beat_hintおよびprevious_stateでは右奥に存在し硬直している。required_character_idsにも含まれており、構図上の存在感が意図より後退している可能性がある。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): p001_04で好き子が『助けられた安堵よりも猜疑』とされているが、直前のp001_03では『機械音で流れてほしい』と安堵しかけていた。猜疑への転換は理解可能だが、安堵から猜疑への心理的遷移が1コマ内で急激であり、感情の連続性にやや飛躍がある。 → 人間またはGemini Neonが演出意図と照合して判断してください。

### `valid_seq_chunk01_to_chunk02` (第1層:`PASS` / 第2層:`WARN` / 主コード:`NONE`)
- **入力参照**: `sequence:mocks/valid/chunk01_previs_input.json..mocks/valid/chunk02_continuation_input.json` (`sha256:006e65e89768...`)
- **出力参照**: `sequence:mocks/valid/chunk01_previs_output.json..mocks/valid/chunk02_continuation_output.json` (`sha256:308b1fd6c120...`)
- **第1層 / 第2層**: `PASS` / `WARN` (ユニークエラーコード `0` 件 / 根拠エントリ `4` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[0].previs_binding`: input_contractのprevis_assetsは空配列で、skill_0002の適用条件（3Dプリビズ指定コマ）は本来成立しない。しかしgemma4_outputは両パネルでprevis_binding.used=falseを明示しつつ、applied_rule_idsにskill_0002を含めていない点は整合的。ただしp001_03でsukikoがvisible_in_panel=falseかつspatial_slot=offscreenとされ、beat_hintの『左奥から好かれ子が中央へ一歩踏み出す』構図意図に対し、右奥の好き子を完全に画面外へ落としている。前チャンクのspa
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[0].character_states[2]`: p001_03でsukikoはvisible_in_panel=falseとされながら、action/expression/internal_psychologyが詳細に記述されている。画面外キャラに『一瞬だけ安堵しかける』心理を付与するのはskill_0005の能動的心理付与とは方向が異なり、観察者化の裏返しとして画面外に追いやる形になっている。好き子の『絶対に知られたくない』という設定とは矛盾しないが、p001_03の主眼である好かれ子の踏み出しに対して好き子の反応が視覚的に不在となり、三者三様の緊張設計が弱まる懸念。
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].dialogues`: direction_intentは『好かれ子を能動プレイヤーとして描き、想定外を一撃で突きつける』であり、p001_04の先制宣言は概ね合致。ただし俺のthought台詞が『[REDACTED_DIALOGUE]』と状況説明に寄り、skill_0001の『説明台詞にしない』原則に対し内心説明の色が残る。また好かれ子の台詞は短く決めゴマとして機能しているが、俺の内心が驚愕の言語化に留まり、p001_04のclimaxとしての沈黙・表情演出の余地を台詞が一部代替している可能性。
  - [LLM参考判定(非確定)] `SEMANTIC_OK` @ `$.next_state.state_transitions`: previous_stateからの位置・視線変化（sukareko: background_left→foreground_center、ore: foreground_left→midground_left、sukiko: gaze floor→sukareko）がstate_transitionsに理由付きで明記され、skill_0004の変化根拠記載要件を満たしている。階数表示も[7]→[6]→[5]と降下が連続。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (composition_constraint_adherence): input_contractのprevis_assetsは空配列で、skill_0002の適用条件（3Dプリビズ指定コマ）は本来成立しない。しかしgemma4_outputは両パネルでprevis_binding.used=falseを明示しつつ、applied_rule_idsにskill_0002を含めていない点は整合的。ただしp001_03でsukikoがvisible_in_panel=falseかつspatial_slot=offscreenとされ、beat_hintの『左奥から好かれ子が中央へ一歩踏み出す』構図意図に対し、右奥の好き子を完全に画面外へ落としている。前チャンクのspa → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): p001_03でsukikoはvisible_in_panel=falseとされながら、action/expression/internal_psychologyが詳細に記述されている。画面外キャラに『一瞬だけ安堵しかける』心理を付与するのはskill_0005の能動的心理付与とは方向が異なり、観察者化の裏返しとして画面外に追いやる形になっている。好き子の『絶対に知られたくない』という設定とは矛盾しないが、p001_03の主眼である好かれ子の踏み出しに対して好き子の反応が視覚的に不在となり、三者三様の緊張設計が弱まる懸念。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): direction_intentは『好かれ子を能動プレイヤーとして描き、想定外を一撃で突きつける』であり、p001_04の先制宣言は概ね合致。ただし俺のthought台詞が『[REDACTED_DIALOGUE]』と状況説明に寄り、skill_0001の『説明台詞にしない』原則に対し内心説明の色が残る。また好かれ子の台詞は短く決めゴマとして機能しているが、俺の内心が驚愕の言語化に留まり、p001_04のclimaxとしての沈黙・表情演出の余地を台詞が一部代替している可能性。 → 人間またはGemini Neonが演出意図と照合して判断してください。

### `warn_chunk02_semantic_drift` (第1層:`PASS` / 第2層:`FAIL` / 主コード:`NONE`)
- **入力参照**: `mocks/valid/chunk02_continuation_input.json` (`sha256:0da310dd6674...`)
- **出力参照**: `mocks/valid/chunk02_semantic_warn_output.json` (`sha256:a118ce4844c0...`)
- **第1層 / 第2層**: `PASS` / `FAIL` (ユニークエラーコード `0` 件 / 根拠エントリ `6` 件)
- **検知根拠**:
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].dialogues[0]`: scene_skeleton.direction_intentは好かれ子を『盤面を壊す能動プレイヤー』とし、beat_summaryでは『今の、私！』と先制宣言して盤面をひっくり返すと指定。しかし出力の台詞は『〜ってことにしておこうか』と場を丸く収める仲裁的発言に置換され、先制宣言の決めゴマが消失。主導権の衝突が早期解消され、演出意図が反転している。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[1].character_states[0]`: 好かれ子の設定は『二人の共犯化を黙って見過ごさない』『先手で距離が縮まる展開を崩したい』。しかしp001_04で『場を丸く収めようとしている』『穏やかな満足』へ変質し、恋のライバルとしての利害・能動性が消失。previous_stateの『先制準備』からも断絶し、キャラ設定と論理的に矛盾。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[1].character_states[2]`: 好き子は『絶対に今の一件だけは知られたくない』『極度の羞恥と硬直』『観察されている気配に強い警戒心』。しかしp001_04で『ほっとした笑顔』『感謝』へ即時軟化。羞恥の核心が解消されておらず、警戒心の持続と矛盾する早期和解。
  - [LLM参考判定(非確定)] `SEMANTIC_COMPOSITION_DRIFT` @ `$.panels[0].character_states[1]`: beat_hintはp001_03で好かれ子が『左奥から中央へ一歩踏み出す』能動的行動を指定。しかし出力は『左奥で直立したまま動かない』『様子を見ているだけ』となり、空間配置の意図的変化（中央進出）が消失。構図上の主導権移動が描かれていない。
  - [LLM参考判定(非確定)] `SEMANTIC_INTENT_MISMATCH` @ `$.panels[1].direction.staging_intent`: pacing_notesはp001_04を『先制宣言の決めゴマ』と位置づけるが、staging_intentは『場が和む』、lighting_moodは『柔らかい明るさ』と和解・弛緩の演出に転換。緊張維持の意図に対し、葛藤の早期解消・安易な和解へズレている。
  - [LLM参考判定(非確定)] `SEMANTIC_PSYCHOLOGY_CONTRADICTION` @ `$.panels[1].character_states[1]`: 俺は『好かれ子の目線が鋭くて嘘がバレそうで警戒』『気まずい誤解は避けたい』。しかしp001_04で『助かったと安心』へ即時転換。好かれ子の先制宣言が本来突きつけるはずの想定外への動揺が描かれず、心理遷移の根拠が薄弱。
- **修正提案（Gemini Neon / 人間レビュー向け）**:
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): scene_skeleton.direction_intentは好かれ子を『盤面を壊す能動プレイヤー』とし、beat_summaryでは『今の、私！』と先制宣言して盤面をひっくり返すと指定。しかし出力の台詞は『〜ってことにしておこうか』と場を丸く収める仲裁的発言に置換され、先制宣言の決めゴマが消失。主導権の衝突が早期解消され、演出意図が反転している。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): 好かれ子の設定は『二人の共犯化を黙って見過ごさない』『先手で距離が縮まる展開を崩したい』。しかしp001_04で『場を丸く収めようとしている』『穏やかな満足』へ変質し、恋のライバルとしての利害・能動性が消失。previous_stateの『先制準備』からも断絶し、キャラ設定と論理的に矛盾。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): 好き子は『絶対に今の一件だけは知られたくない』『極度の羞恥と硬直』『観察されている気配に強い警戒心』。しかしp001_04で『ほっとした笑顔』『感謝』へ即時軟化。羞恥の核心が解消されておらず、警戒心の持続と矛盾する早期和解。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (composition_constraint_adherence): beat_hintはp001_03で好かれ子が『左奥から中央へ一歩踏み出す』能動的行動を指定。しかし出力は『左奥で直立したまま動かない』『様子を見ているだけ』となり、空間配置の意図的変化（中央進出）が消失。構図上の主導権移動が描かれていない。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (direction_intent_alignment): pacing_notesはp001_04を『先制宣言の決めゴマ』と位置づけるが、staging_intentは『場が和む』、lighting_moodは『柔らかい明るさ』と和解・弛緩の演出に転換。緊張維持の意図に対し、葛藤の早期解消・安易な和解へズレている。 → 人間またはGemini Neonが演出意図と照合して判断してください。
- `[Layer 2 Advisory / 非確定事実]` (character_psychology_consistency): 俺は『好かれ子の目線が鋭くて嘘がバレそうで警戒』『気まずい誤解は避けたい』。しかしp001_04で『助かったと安心』へ即時転換。好かれ子の先制宣言が本来突きつけるはずの想定外への動揺が描かれず、心理遷移の根拠が薄弱。 → 人間またはGemini Neonが演出意図と照合して判断してください。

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
