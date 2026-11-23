---
title: Wiki Log
tags: [log]
sourceRefs: []
lastReviewed: 2026-11-23
---

# Log

## [2026-11-23] ingest | gemma4_module QA 検証結果
`python -m unittest discover -s gemma4_module/tests -v` → 13 tests OK。
`python gemma4_module/scripts/qa_runner.py --mode mock --qa-model glm` → 13/13 期待値一致。
判明した知見を [[entities/gemma4-qa-module]] と [[concepts/qa-verification-guardrails]] に記録。
`invalid_03` の期待値3件 vs 実測5件（部分集合判定で MATCH）は要設計判断として保留。

## [2026-11-23] verify | P1-P5 是正の実測検収（DeepSeek / GLM 実API + Gemma4 スモーク）
`live_qa_run_{deepseek,glm}.jsonl` と各 failure report、`live_gemma4_smoke_summary.json` を検収。
P1: `pass_fail` は Layer 1 のみで決定（13件で一致、WARN 0件、Layer 2 の WARN3/FAIL1 は layer2_status に退避）。
P2: 厳密集合比較 + scenarios.json 同期により 13/13 一致（旧 9 OK / 4 NG から改善）。
P3: 長台詞は伏字化済みだが 5 字の `今の、私！` とモデル側の言い換え引用は残存。
P4: 両レポートに費用サマリー節あり。P5: pricing_source に in/out 単価を併記。
Gemma4 本体スモークは live_api / google/gemma-4-31b-it / Crusoe bf16、passed=true、12719 tok / $0.002612、
raw_output_sha256 が保存出力と一致。`master/script.json` は未変更（gemma4_module は全ファイル未追跡）。
詳細は [[entities/gemma4-qa-module]] に追記。
