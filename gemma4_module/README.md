# Gemma 4 漫画台本・演出・人物別作画プロンプト生成モジュール（Antigravity向け接続契約書）

本モジュール（`gemma4_module/`）は、スマホ完結型AI漫画制作パイプラインにおいて **Gemma 4（OpenRouter）** を台本生成・プリビズVision解析・演出・人物別I2I作画プロンプト生成エンジンとして安全に組み込むための **独立モジュール** である。

- 既存の MangaGitFlow 正本（`master/script.json`）・既存スキーマ（`schemas/`）・既存Pythonワーカー（`worker/`）・Sheets/AppSheet は一切変更していない。
- 外部API・GPU・ComfyUI・MangaGitFlow本体に依存せず、オフラインのMockテストで全契約を再現可能に検証できる。

---

## 1. ディレクトリ構成と納品物対応

| パス | 役割 |
|---|---|
| `skill/gemma4_manga_director_skill.md` | Gemma 4用システムSkill（入出力規則・Visionプリビズ制約・`next_state`継承・I2I前景隔離・採用済みルール限定） |
| `skill/skill_manifest.json` | 採用済みSkillルールとバージョン定義（Sheets `3_Skill_Gemma4` タブ互換） |
| `schemas/gemma4_input.schema.json` | 入力JSON Schema（Draft 2020-12） |
| `schemas/gemma4_output.schema.json` | 出力JSON Schema（Draft 2020-12、MangaGitFlow正本から独立した中間契約） |
| `schemas/qa_log_entry.schema.json` | QAログ（JSONL 1行）のJSON Schema |
| `config/openrouter_policy.json` | OpenRouterセキュリティ・データ保持・精度（BF16/FP8）・フォールバック禁止・費用/回数/タイムアウト制御ポリシー |
| `scripts/validate_gemma4.py` | 第1層：決定論的スキーマ＆整合性検証スクリプト（CLI / Python API） |
| `scripts/openrouter_client.py` | ガード付きOpenRouterクライアント（二重許可ゲート・プロバイダー能力検証・予算/リトライ制御） |
| `scripts/qa_runner.py` | OpenCode QA 2層検収ランナー（GLM / DeepSeek 切替・JSONLログ・費用集計レポート生成） |
| `scripts/gemma4_smoke.py` | Gemma 4 本体（`google/gemma-4-31b-it` / `Crusoe` `bf16`）一気通貫スモークテスト（Mock / 明示許可Live対応） |
| `mocks/scenarios.json` | 正常系3件・第2層警告系1件・異常系9件のテストマニフェスト |
| `mocks/valid/*` | 正常系Mockデータ（3Dプリビズ＋ラフ付きチャンク1、状態継承チャンク2、意味的警告サンプル） |
| `mocks/invalid/*` | 異常系Mockデータ（必須欠損、ID不整合、プリビズ違反、状態ワープ、途中切れ、不正JSON、コードフェンス混入、未採用ルール混入、I2Iプロンプト汚染） |
| `mocks/semantic_qa/mock_semantic_judgments.json` | 第2層LLM意味的検証の決定論的Mock応答 |
| `opencode_qa/gemma4-qa-agent.md` | OpenCode QAエージェント定義（許可/禁止操作・2層検収仕様） |
| `opencode_qa/opencode_qa_config.json` | GLM / DeepSeek モデルプロファイル切替・権限設定 |
| `opencode_qa/semantic_rubric.md` | モデル交換で仕様が変化しない第2層共通評価ルーブリック |
| `.opencode/agents/gemma4-qa.md` | OpenCodeワークスペース自動認識用エージェント定義 |
| `logs/README.md` | QAログ仕様書（JSONLフィールド定義・プライバシー非保存原則・エラーコード一覧） |
| `logs/sample_qa_run.jsonl` | 13シナリオ実実行によるQAログ出力例 |
| `logs/sample_failure_report.md` | 不合格・警告理由と修正提案レポート出力例 |
| `tests/test_gemma4_module.py` | オフライン自動テストスイート（`unittest`） |

---

## 2. 既存プロジェクトとの互換性調査結果

既存リポジトリ（読み取り専用で調査）の契約と、本モジュールの中間契約の対応関係を以下に整理する。

### 2.1 ID規約の互換性
- **調査対象**: `schemas/master.schema.json` (`#/$defs/id`)、`docs/prbz-workflow.md`
- **既存規約**:
  - MangaGitFlow 正本の全ID（`scene_id`, `panel_id`, `character_id`, `dialogue.id`, `sfx.id`）は `^[a-zA-Z0-9_-]{1,80}$`。
  - モバイルプリビズ連携（`docs/prbz-workflow.md`）の推奨コマIDは `p001_03` 形式。
- **本モジュールの設計**:
  - すべてのIDに同一の正規表現 `^[a-zA-Z0-9_-]{1,80}$` を採用し、サンプルも `p001_01`〜`p001_04` / `sc_elev_01` / `ore`・`sukiko`・`sukareko` と完全互換にした。

### 2.2 Sheets `3_Skill_Gemma4` タブとの互換性
- **調査対象**: `worker/sheets_client.py` (`TAB_SKILL_GEMMA4 = "3_Skill_Gemma4"`, `append_skill_candidate`)
- **既存列定義**:
  - `rule_id`, `enabled`, `approval_status` (`Candidate` / `Approved` / `Rejected`), `category`, `rule_body`, `target_skill` (`"Gemma4_Skill"`), `added_date`, `source_panel_id`, `source_job_id`
- **本モジュールの設計**:
  - `gemma4_input.schema.json` の `skill_context.approved_rules[]` は上記列をそのまま受け取れる構造とし、**スキーマレベルで `approval_status: "Approved"` かつ `enabled: true` のみを許可**する。
  - Antigravity は `3_Skill_Gemma4` から `approval_status == "Approved" and enabled is True` の行のみを `approved_rules` に詰め、それ以外の行の `rule_id` を `blocked_rule_ids` へ渡すだけで未採用ルール混入を機械的に防げる。

### 2.3 MangaGitFlow 正本・プリビズ・前景キャラ分離との互換性
| 本モジュール中間JSON | 既存MangaGitFlow / プリビズ側の対応先 | 変換責務 |
|---|---|---|
| `scene_id` | `scenes[].id` / `pages[].scene_id` | Antigravity |
| `panels[].panel_id` | `pages[].panels[].id` / `prbz依頼/<panel_id>` | Antigravity |
| `panels[].dialogues[].kind` | `dialogue[].type`（`monologue` は `thought` または `speech` へ演出方針に応じ変換） | Antigravity |
| `panels[].dialogues[].balloon_hint` | `dialogue[].balloon.shape`（既存12種のenumと完全一致） | Antigravity |
| `panels[].i2i_prompts[]` | 人物別 `layers[]`（`type: "character"`）＋ ComfyUI/外部I2Iジョブ入力（または `visual-plan.schema.json` への展開） | Antigravity |
| `panels[].previs_binding.previs_ref_ids` | `panel.reference_assets[]`（`role: "previs_all" / "previs_char"`） | Antigravity |
| `panels[].direction.background_direction` | `panel.background`（キャラ前景I2Iとは厳密分離） | Antigravity |
| `next_state` | チャンク間ワークフロー状態（MangaGitFlow正本には書き込まずAntigravityジョブ状態側で保持） | Antigravity |

> **前景アートワーク隔離原則（`AGENTS.md` 準拠）**:
> `i2i_prompts[]` は `isolation_constraints` の5項目（`no_dialogue`, `no_balloons`, `no_background`, `no_panel_border`, `single_character_foreground`）すべて `true` を必須とし、`validate_gemma4.py` が肯定プロンプトへの吹き出し・台詞・コマ枠・背景語彙の混入を自動拒否する。

---

## 3. Antigravity からの接続（実装済みワーカーブリッジ）

Antigravity の Python ワーカー統合は [worker/gemma4_bridge.py](file:///c:/works/manga_web_Gitflow/worker/gemma4_bridge.py) および [worker/job_runner.py](file:///c:/works/manga_web_Gitflow/worker/job_runner.py)（トリガー `TRIGGER_RUN_GEMMA4 = "RUN_GEMMA4"`）に実装済みである。**正本 `master/script.json` への直接書き込みは禁止**であり、既存の `worker/mgf_bridge.py`（Working Draft HTTP API）経由でのみ反映する。

### 3.1 処理フロー
1. **Working Draft 事前競合検査（`JobRunner._preflight_draft_free`）**:
   - 未確定の Working Draft が存在する場合は Gemma 4 API を呼ばず `DRAFT_CONFLICT` で安全停止する。
2. **入力構築（`build_gemma4_input_from_master` / `extract_skill_context`）**:
   - `master`（シーン・人物・対象コマ）、`1_Queue` のプリビズ画像、`Gemma4StateStore`（`.manga/gemma4_state.json`）の前チャンク `next_state`、および Sheets `3_Skill_Gemma4` から **`approval_status == "Approved"` かつ `enabled == True` のみ**を抽出（未承認ルールは `blocked_rule_ids` へ隔離）し、`validate_input_contract` で事前検証する。
3. **Gemma 4 呼び出し（`MockGemma4DirectorClient` / `LiveGemma4DirectorClient`）**:
   - 既定はオフライン決定論的 Mock（GPU・ネットワーク不要）。`--gemma4-live` 指定時は `GuardedOpenRouterClient`（`google/gemma-4-31b-it` / `Crusoe` `bf16` / `zdr: true`、二重許可ゲート必須、Mockフォールバックなし）でプリビズ画像をマルチモーダル添付して呼び出す。
4. **第1層 決定論的検証（必須ゲート）**:
   - `validate_pair` および前チャンク連結時は `validate_chunk_sequence` を実行し、失敗時は `ERR_VALIDATION_ERROR` で停止（Working Draft へは一切書き込まず、`.manga/gemma4_qa_logs.jsonl` にハッシュ参照ログのみ記録）。
5. **正本変換 ＆ 差分ビルド（`apply_gemma4_output_to_master`）**:
   - 検証通過済みの中間JSONを Working Draft HTTP API 経由でコミットし（ロック済み `panel.asset` は保持）、コミット成功後にのみ `.manga/gemma4_state.json` へ `next_state` を永続化して対象コマを差分ビルドする。

### 3.2 Python API 呼び出し例
```python
from gemma4_module.scripts.validate_gemma4 import (
    validate_input_contract,
    validate_pair,
    validate_chunk_sequence,
)

# 1) 入力契約検証
input_errors = validate_input_contract(input_payload)
assert not input_errors, input_errors

# 2) Gemma 4 生出力テキストの検証
res = validate_pair(input_payload, raw_response_text, finish_reason="stop")
if not res.passed:
    raise RuntimeError(f"Gemma 4 output rejected: {res.primary_error_code}")

# 3) チャンク連結検証（chunk N -> chunk N+1）
seq_res = validate_chunk_sequence([(in_chunk1, out_chunk1), (in_chunk2, out_chunk2)])
assert seq_res.passed
```

---

## 4. テスト実行方法と期待結果

外部API・GPU・MangaGitFlow本体は一切不要（Python 3.10+ および `jsonschema` のみ）。

### 4.1 自動ユニットテスト（全検証・ガード・モデル切替耐性）
```powershell
python -m unittest discover -s gemma4_module/tests -v
```
- **期待結果**: 全テストケース（決定論的検証、チャンク連結、GLM/DeepSeekモデル不変性、ログプライバシー保護、OpenRouter二重許可ゲート・ZDR/精度検証・費用/回数/リトライ制限）が `OK` で終了コード `0`。

### 4.2 OpenCode QA 2層テストスイート（Mockモード）
```powershell
# GLMプロファイルで実行
python gemma4_module/scripts/qa_runner.py --mode mock --qa-model glm --log-out gemma4_module/logs/sample_qa_run.jsonl --report-out gemma4_module/logs/sample_failure_report.md

# DeepSeekプロファイルへ交換して同一仕様で実行
python gemma4_module/scripts/qa_runner.py --mode mock --qa-model deepseek
```
- **期待結果**:
  - 13シナリオすべて `[MATCH]`、`all_expectations_matched=True`、終了コード `0`。
  - 第1層（決定論的合否）：正常系3件＋第2層検収系1件＝`PASS`、異常系9件＝`FAIL`（すべて厳密一致の `error_code` を返却）。
  - 第2層（非確定参考所見）：第2層検収系1件が `WARN` または `FAIL` として意味的矛盾を検知。
  - GLM / DeepSeek 切替時に判定・エラーコード・スキーマ契約が一切変化しないこと。
  - 出力された JSONL の全行が `qa_log_entry.schema.json` に適合し、生台本本文・引用台詞・APIキーを含まないこと。

### 4.3 単体ファイルの決定論的検証 CLI
```powershell
# 正常系（終了コード 0）
python gemma4_module/scripts/validate_gemma4.py --input gemma4_module/mocks/valid/chunk01_previs_input.json --output gemma4_module/mocks/valid/chunk01_previs_output.json

# 異常系・途中切れ生出力（終了コード 1 / ERR_OUTPUT_TRUNCATED）
python gemma4_module/scripts/validate_gemma4.py --input gemma4_module/mocks/valid/chunk01_previs_input.json --output gemma4_module/mocks/invalid/err_truncated_output.raw.txt --raw
```

### 4.4 明示的に許可された OpenRouter 実APIテスト（既定無効）
実APIテストは既定で完全にブロックされる。実行するには **CLIフラグと環境変数の二重許可** および環境変数経由の APIキーが必要。
```powershell
$env:OPENROUTER_API_KEY = "<your-openrouter-key>"
$env:GEMMA4_ALLOW_LIVE_API = "1"

# (A) 第2層 QA（DeepSeek / GLM）実API検収
python gemma4_module/scripts/qa_runner.py --mode live_api --allow-live-api --qa-model deepseek --log-out gemma4_module/logs/live_qa_run_deepseek.jsonl --report-out gemma4_module/logs/live_failure_report_deepseek.md

# (B) Gemma 4 本体（google/gemma-4-31b-it / Crusoe bf16）生成 + 第1層検証スモークテスト
python gemma4_module/scripts/gemma4_smoke.py --mode live_api --allow-live-api --save-output gemma4_module/logs/live_gemma4_output.json --save-summary gemma4_module/logs/live_gemma4_smoke_summary.json
```
- プリビズ画像を添付して Vision スモークを行う場合は `--image ref_p001_01_all=path/to/previs.png`（複数指定可）を付与する。
- 二重許可または `OPENROUTER_API_KEY` が欠けている場合、Mock へフォールバックせず即座に `ERR_LIVE_API_DENIED` / `ERR_API_KEY_MISSING` で停止する。

---

## 5. セキュリティ・データ保持・精度・費用管理

すべて `config/openrouter_policy.json` および `scripts/openrouter_client.py` で強制される。

- **APIキー管理**: `OPENROUTER_API_KEY` 環境変数名のみ参照。ソースJSON・Skill・ポリシー・ログへ直書きしない。
- **プロバイダー固定＆フォールバック禁止**: OpenRouter リクエストに `provider.order = [指定プロバイダー]`、`provider.allow_fallbacks = false`、`provider.require_parameters = true` を必ず付与。
- **データ保持条件**: `provider.data_collection = "deny"` および `provider.zdr = true` を設定。ZDR非対応プロバイダー（例：`Google AI Studio`）への送信は実行前チェック（`ERR_PROVIDER_POLICY_VIOLATION`）で拒否する。
- **精度要件（BF16 / FP8）**: モデル定義の `required_quantization` がプロバイダーの `supported_quantizations` に含まれることを送信前に検証し、リクエストの `provider.quantizations` に明示指定する。
- **費用・回数・タイムアウト・リトライ上限**:
  - `max_calls_per_run = 5`
  - `max_estimated_cost_usd = 0.25`
  - `timeout_seconds = 45`
  - `max_retries = 1`（429/502/503/504 のみ最大1回リトライ。4xx・タイムアウト・予算超過時は即時停止）

---

## 6. 仕様にない挙動を補った仮定一覧（Assumptions）

本実装では、指示文で細部が未指定だった箇所について以下の仮定を置いた。運用要件に合わせて変更する場合は `gemma4_module/` 内の契約ファイルを明示的に改訂すること。

1. **モデルID・単価・プロバイダー照合（OpenRouter公開カタログ確認済み）**:
   - `config/openrouter_policy.json` のモデルおよびプロバイダー（`google/gemma-4-31b-it` / `Crusoe` `bf16`、`z-ai/glm-5.3-flash` / `Parasail` `fp8`、`deepseek/deepseek-v4.1-flash` / `DeepInfra` `fp8`）は OpenRouter の `/api/v1/endpoints/zdr` および `/endpoints` と照合して設定している。単価や配信状態は変動し得るため、実運用時は定期的に再照合すること。
2. **異常系壊れJSONフィクスチャの拡張子**:
   - リポジトリの既存 `npm run check` (`scripts/check.mjs`) が全 `.json` ファイルに `JSON.parse` を実行するため、途中切れJSON・不正構文JSON・Markdown囲み出力の異常系テストデータは `.raw.txt` 拡張子で配置している（既存チェックとの完全共存）。
3. **第1層と第2層の判定統合ルール**:
   - 第1層（決定論的検証）が `FAIL` の場合は第2層を `SKIPPED` とし、第2層が第1層の `FAIL` を覆せない設計とした。また、第2層の `WARN` は最終判定 `WARN` として人間確認へエスカレーションする。
4. **`state_transitions` の追跡対象フィールド**:
   - `previous_state` → `next_state` 間で根拠なしの突然変化をエラー（`ERR_STATE_UNEXPLAINED_JUMP`）とする必須追跡対象を `position`, `outfit_state`, `props_held` の3項目とした（`emotion` や `gaze_target` はコマ間での自然な心理推移が多いため任意記録）。
5. **OpenCode エージェント配置場所**:
   - 既存リポジトリに `.opencode/` ディレクトリが存在するため、モジュール内の正本定義（`gemma4_module/opencode_qa/gemma4-qa-agent.md`）に加えて、OpenCode が自動検出しやすい `.opencode/agents/gemma4-qa.md` も同期配置した。
