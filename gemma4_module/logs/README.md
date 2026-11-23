# QAログ仕様書（JSONL）

## 1. 形式とスキーマ
- フォーマット：**JSON Lines（`.jsonl`）**、UTF-8、1テスト実行＝1行。
- 厳密スキーマ：`gemma4_module/schemas/qa_log_entry.schema.json`（Draft 2020-12）。
- すべての行は書き出し前に `qa_runner.py` 内の `assert_log_entry_sanitized()` により、スキーマ適合とプライバシー検査の両方を通過することが強制される。

## 2. 必須フィールド一覧

| フィールド | 型 | 説明 |
|---|---|---|
| `test_id` | string | シナリオまたは実行テストの一意ID |
| `timestamp` | string (ISO 8601 UTC) | 実行時刻（例：`2026-11-23T00:00:00Z`） |
| `model` | string | 評価対象の生成モデルID（例：`google/gemma-4-31b-it`） |
| `provider` | string | 推論プロバイダー名（Mock実行時は `"mock"`、実API時は明示固定プロバイダー名） |
| `qa_model` | string \| null | 第2層QAに使用したモデルID（Mock時は `"mock:<model_id>"`） |
| `execution_mode` | `"mock"` \| `"live_api"` | 実行モード |
| `skill_version` | string (SemVer) | 使用した Gemma 4 Skill バージョン |
| `schema_version` | string (SemVer) | 使用した入出力契約 Schema バージョン |
| `pass_fail` | `"PASS"` \| `"FAIL"` \| `"WARN"` | 最終検収判定 |
| `error_code` | string \| null | 主エラーコード（合格・警告時は `null`） |
| `error_codes` | string[] | 検知された全エラーコード一覧（重複排除） |
| `evidence` | object[] | 検知根拠配列（`layer`, `code`, `severity`, `json_path`, `summary`, `is_deterministic_fact`, 任意の `confidence`, `criterion`） |
| `token_usage` | object | `prompt_tokens`, `completion_tokens`, `total_tokens`（Mock時はすべて `0`） |
| `estimated_cost` | object | `currency` (`"USD"`), `amount`, `pricing_source` |
| `layer_summary` | object | `layer1_status`, `layer2_status`, `layer2_advisory_only: true` |
| `artifact_refs` | object | `input_ref_id`, `input_sha256`, `output_ref_id`, `output_sha256` |

## 3. プライバシー・センシティブ情報非保存原則
1. **生成入力そのもの・センシティブな台本本文・台詞テキスト・プロンプト全文はログに保存しない**。
2. 代わりに `artifact_refs` へ **参照ID（相対パスやジョブID）と SHA-256 ハッシュ値** のみを記録し、追跡性を担保する。
3. 第2層 LLM が `evidence[].summary` に台詞の引用を含めた場合は `sanitize_evidence_summary()` により自動で `[REDACTED_DIALOGUE]` / `[REDACTED_TEXT]` へマスクし、さらに `assert_log_entry_sanitized()` で台詞部分文字列や APIキー（`sk-or-v1-...` / `Bearer ...`）の漏えいを検知した時点で書き出しを中断する。

## 4. 確定事実とLLM判定の分離
- **第1層（`layer1_deterministic`）**：`is_deterministic_fact: true`。コードによる確定的検証結果であり、`pass_fail` の唯一の決定権を持つ。
- **第2層（`layer2_semantic_llm`）**：`is_deterministic_fact: false` かつ `layer_summary.layer2_advisory_only: true`。LLMによる意味的評価は `layer_summary.layer2_status`（`PASS` / `WARN` / `FAIL`）と根拠を記録する参考情報であり、`pass_fail` を覆したり昇格させたりしない。

## 5. 主なエラーコード一覧

| エラーコード | 区分 | 内容 |
|---|---|---|
| `ERR_SCHEMA_INPUT_INVALID` | 第1層 | 入力JSON Schema違反 |
| `ERR_SCHEMA_OUTPUT_INVALID` | 第1層 | 出力JSON Schema違反（必須欠損・型不正等） |
| `ERR_OUTPUT_EMPTY` | 第1層 | モデル出力が空文字 |
| `ERR_OUTPUT_TRUNCATED` | 第1層 | 出力途中切れ（閉じ括弧不足または `finish_reason="length"`） |
| `ERR_JSON_SYNTAX_ERROR` | 第1層 | 不正JSON構文 |
| `ERR_OUTPUT_MARKDOWN_WRAPPED` | 第1層 | Markdownコードフェンス混入 |
| `ERR_SCENE_ID_MISMATCH` / `ERR_CHUNK_ID_MISMATCH` | 第1層 | シーンID・チャンクID不一致 |
| `ERR_PANEL_ID_MISMATCH` / `ERR_PANEL_ORDER_MISMATCH` / `ERR_PANEL_ID_DUPLICATE` | 第1層 | コマIDの過不足・順序不一致・重複 |
| `ERR_CHARACTER_ID_UNKNOWN` / `ERR_CHARACTER_ID_DUPLICATE` | 第1層 | 未登録キャラID参照・重複 |
| `ERR_REQUIRED_CHARACTER_MISSING` / `ERR_I2I_CHARACTER_MISMATCH` | 第1層 | 必須登場人物欠落・`visible_in_panel` と `i2i_prompts` の1対1不一致 |
| `ERR_PREVIS_CHARACTER_MISMATCH` | 第1層 | プリビズ固定人物の欠落または未許可人物追加 |
| `ERR_PREVIS_CAMERA_VIOLATION` | 第1層 | プリビズ固定カメラ制約（shot/angle）違反 |
| `ERR_PREVIS_SLOT_VIOLATION` | 第1層 | プリビズ空間スロット違反 |
| `ERR_PREVIS_REF_MISSING` | 第1層 | プリビズ参照IDまたは人物別 `reference_previs_id` 欠落 |
| `ERR_STATE_CHAIN_BROKEN` / `ERR_STATE_PANEL_SYNC` / `ERR_STATE_CHARACTER_MISSING` | 第1層 | チャンク間 `next_state` 受け渡し破綻・最終コマ不整合 |
| `ERR_STATE_UNEXPLAINED_JUMP` | 第1層 | 前チャンクからの根拠なき衣装・位置・所持品変化 |
| `ERR_SKILL_VERSION_MISMATCH` | 第1層 | Skillバージョン不一致 |
| `ERR_INPUT_CONTAINS_UNAPPROVED_RULE` / `ERR_UNAPPROVED_RULE_INJECTION` | 第1層 | 採用済み（`Approved` & `enabled: true`）以外のルール混入 |
| `ERR_I2I_PROMPT_CONTAMINATION` | 第1層 | 人物別I2Iプロンプトへの台詞・吹き出し・コマ枠・背景混入 |
| `ERR_SEMANTIC_REVIEW_FAILED` | 第2層 | LLM意味的検証で重大矛盾を検知（非確定・人間判断要） |

## 6. サンプル出力
- JSONLログ例：`gemma4_module/logs/sample_qa_run.jsonl`
- 不合格・警告レポート例：`gemma4_module/logs/sample_failure_report.md`
