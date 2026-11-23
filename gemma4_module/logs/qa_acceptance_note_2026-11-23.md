# 検収メモ: DeepSeek / GLM 実API QA 実行（読み取り専用検収）

- 検収日: 2026-11-23
- 対象: `live_qa_run_deepseek.jsonl`, `live_failure_report_deepseek.md`, `live_qa_run_glm.jsonl`, `live_failure_report_glm.md`
- 実行モード: `live_api` / skill 1.0.0 / schema 1.0.0
- 検収は読み取りのみ。既存ファイルは変更していない。

## 1. 判定サマリ（両モデル同一）

| 項目 | DeepSeek | GLM |
|---|---|---|
| 対象ケース | 13 | 13 |
| 第1層 PASS / FAIL | 4 / 9 | 4 / 9 |
| 第2層 実行 / SKIPPED | 4 / 9 | 4 / 9 |
| pass_fail WARN / FAIL / PASS | 3 / 10 / 0 | 3 / 10 / 0 |
| 期待値一致 OK / NG | 9 / 4 | 9 / 4 |

第1層 PASS は `valid_chunk01_previs`(L1) / `valid_chunk02_continuation`(L2) /
`valid_seq_chunk01_to_chunk02`(L3) / `warn_chunk02_semantic_drift`(L4)。
第1層 FAIL は invalid_01〜07（9件、L5–L13）。

## 2. ゲート機能

第1層 FAIL の9件はすべて `layer2_status: "SKIPPED"` かつ `token_usage` 全0。
第1層 PASS の4件のみ第2層が実API呼び出し（tokens>0）。ゲートは機能している。

## 3. トークン・費用

| | prompt | completion | total | cost(USD) |
|---|---|---|---|---|
| DeepSeek 合計 | 27049 | 3303 | 30352 | 0.005174 |
| GLM 合計 | 26678 | 3612 | 30290 | 0.005808 |

- 第2層実行4件あたり平均: DeepSeek 7588 tok / $0.0012935、GLM 7572.5 tok / $0.001452
- 最大: `valid_chunk01_previs` DeepSeek 8007 tok($0.00132) / GLM 8124 tok($0.001531)
- 単価は `pricing_source` ラベルのみで未記録。逆算推定は DeepSeek ≒ $0.14/M in・$0.42/M out、GLM ≒ $0.15/M in・$0.51/M out。

## 4. プライバシー

- 絶対パス・APIキー・Bearer・credentials のパターンは jsonl/md とも0件（README の記述を除く）。
- `artifact_refs` は `mocks/...` の相対パス＋SHA-256 のみ。`master/script.json` 参照なし。
- ただし evidence の `summary` に台詞本文を引用（例 `warn_chunk02` の『今の私ってことにしておこうか』）。
  README §3.1「台詞テキストは保存しない」に反する（対象はモック出力で正本ではない）。

## 5. 残課題（優先度順）

1. **P1**: `layer2_advisory_only: true` なのに第2層が `pass_fail` を WARN/FAIL へ昇格。
   `scenarios.json` の valid×3 期待 `PASS` に対し実測 `WARN`、`warn_chunk02` 期待 `WARN` に対し実測 `FAIL`。
   期待値側を実挙動に合わせるか、集約ルールを分離するか決定が必要。
2. **P2**: 期待値一致が部分集合判定。`invalid_03` は期待3コードに対し実測5コード
   (`ERR_REQUIRED_CHARACTER_MISSING`, `ERR_PREVIS_REF_MISSING` が余剰) でも OK。
   厳密集合比較＋ `scenarios.json` 同期。
3. **P3**: evidence summary の台詞引用をサニタイズ対象に含める（またはポリシー側で許容を明記）。
4. **P4**: 失敗レポートに token/費用の集計セクションが無い。追加推奨。
5. **P5**: `estimated_cost.pricing_source` がラベルのみ。単価を併記して再現性を確保。
6. **P6**: `invalid_03` は evidence 8件 / error_codes 5件で重複あり。evidence 重複排除を検討。
