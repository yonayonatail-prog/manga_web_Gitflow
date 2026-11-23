---
title: gemma4_module QA 検証モジュール
tags: [gemma4, qa, testing, mock, validation]
sourceRefs:
  - gemma4_module/scripts/qa_runner.py
  - gemma4_module/scripts/validate_gemma4.py
  - gemma4_module/scripts/openrouter_client.py
  - gemma4_module/tests/test_gemma4_module.py
  - gemma4_module/mocks/scenarios.json
lastReviewed: 2026-11-23
---
# gemma4_module QA 検証モジュール

Gemma4 漫画台本・演出・人物別 I2I プロンプト生成の出力を検収するための独立モジュール。
`master/script.json` には一切書き込まず、生成物の契約適合性だけを判定する。

## 2層検証モデル

| 層 | 実装 | 性質 |
|---|---|---|
| Layer 1 | `validate_gemma4.py` | 決定論的・完全オフライン。スキーマ／ID整合／previs制約／状態連続性／出力健全性 |
| Layer 2 | `qa_runner.py` の semantic 判定 | 意味ドリフト検出。mock では記録再生、live_api では OpenRouter 経由 |

Layer 1 が FAIL のシナリオは Layer 2 を `SKIPPED` にし、**Layer 2 が Layer 1 の FAIL を覆すことはない**
(`qa_runner.py` L322 `should_run_l2 = (layer1_status == "PASS") and ...`、L330-332)。

## 13シナリオ

`gemma4_module/mocks/scenarios.json` に定義。

- 正常系 3件: `valid_chunk01_previs` / `valid_chunk02_continuation` / `valid_seq_chunk01_to_chunk02`
- 警告系 1件: `warn_chunk02_semantic_drift`（Layer 2 のみで WARN）
- 異常系 9件: schema欠落 / ID不一致 / previs制約違反 / 状態跳躍 /  truncation / 不正JSON / markdownラップ / 未承認ルール混入 / I2Iプロンプト汚染

## オフライン性

mock モードは GPU・ネットワーク・実 LLM を一切要求しない。

- `mode == "mock"` では `GuardedOpenRouterClient` を生成しない (`qa_runner.py` L241-245)
- Layer 2 mock は `mocks/semantic_qa/mock_semantic_judgments.json` を引くだけ
- `urllib` は `openrouter_client._default_http_transport()` のみで使用、mock 経路から到達不能
- 課金は `pricing_source = "mock_zero_cost"` / `cost_usd = 0.0` 固定
- 依存は標準ライブラリのみ（torch/cuda/onnx なし）

## 実行コマンド

```
python -m unittest discover -s gemma4_module/tests -v
python gemma4_module/scripts/qa_runner.py --mode mock --qa-model glm
```

終了コードは `all_expectations_matched` に連動 (`qa_runner.py` L531)。

## 既知の注意点

- **期待値判定は厳密集合比較に是正済み**: 旧実装の部分集合判定
  (`all(code in error_codes for code in expected)`) は `set(error_codes) == set(expected_error_codes)`
  に置換された (`qa_runner.py` L520 付近、`# P2 fix`)。`invalid_03` は期待5件 / 実測5件で一致するよう
  `scenarios.json` 側も同期済み。余剰コードが増えれば今は NG になる。
- **mock Layer 2 は意味検証ではない**: 記録済み判定の再生なので、緑＝契約・配線の健全性のみ。
  意味検証の実効性は `--mode live_api --allow-live-api` の別枠で担保する。
- **既定でログを残さない**: `--log-out` / `--report-out` は既定 `None`。監査証跡が必要なら明示指定。

## P1–P5 是正の反映状況（2026-11-23 検収）

`logs/qa_acceptance_note_2026-11-23.md` の残課題に対する実装・実測の対応。

| # | 課題 | 実装 | 実測での確認 |
|---|---|---|---|
| P1 | `layer2_advisory_only: true` なのに Layer 2 が `pass_fail` を WARN/FAIL へ昇格 | `qa_runner.py` L465 `# P1 fix` — `pass_fail` は `layer1_status` のみで決定 | 両モデル 13 件で `pass_fail == layer1_status`、`pass_fail` に WARN は 0 件。Layer 2 の WARN 3 / FAIL 1 は `layer_summary.layer2_status` に退避 |
| P2 | 期待値一致が部分集合判定 | `set(error_codes) == set(expected)` の厳密比較＋`scenarios.json` 同期 | 13/13 シナリオで `codes` 一致、`全期待値一致: True`（旧 9 OK / 4 NG から改善） |
| P3 | evidence summary の台詞引用が未サニタイズ | `sanitize_evidence_summary()` — 12字以上の snippet と 8字以上の dialogue core を `[REDACTED_DIALOGUE]` 化 | 長い台詞（`今の私ってことにしておこうか` 等）は伏字化。ただし後述の残存あり |
| P4 | 失敗レポートに費用集計が無い | `render_failure_report()` に「トークン消費・費用サマリー」節 | 両レポートに合計 tokens / 概算コスト / Layer 2 1件あたり平均 / 最大消費シナリオを出力 |
| P5 | `pricing_source` がラベルのみ | `_format_pricing_source()` が単価を併記 | `openrouter_policy:deepseek/deepseek-v4.1-flash (in=$0.14/1M, out=$0.42/1M)` 等 |

### 残存ギャップ

- **P3 の短台詞**: dialogue core は 8 字以上、sensitive snippet は 12 字以上が条件のため、
  5 字の台詞 `今の、私！` は伏字化も `assert_log_entry_sanitized` の検知もすり抜ける。
  同文字列は入力 `beat_summary` の引用としても現れるため、伏字化は方針判断が必要。
- **P3 の言い換え引用**: モデルが `〜ってことにしておこうか` のように先頭を省略すると
  部分文字列一致を外れる（原文そのものの漏洩ではない）。
- **P5 のスモーク側未適用**: `gemma4_smoke.py` の summary は `estimated_cost_usd` のみを記録し
  `pricing_source` を持たない。費用の再現性は QA ランナー側だけ担保されている。
- **P6（未対応）**: `invalid_04` は evidence 4 件に対しユニーク `(code, json_path)` が 1 件など重複が残る。


関連: [[concepts/qa-verification-guardrails]]
