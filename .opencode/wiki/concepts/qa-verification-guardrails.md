---
title: QA 検収ガードレール（変更禁止と権限分離）
tags: [qa, process, permissions, safety]
sourceRefs:
  - .opencode/agents/gemma4-qa.md
  - AGENTS.md
lastReviewed: 2026-11-23
---

# QA 検収ガードレール

検収専用エージェントが「直してしまう」ことを構造的に防ぐための設計。

## 権限による禁止（`.opencode/agents/gemma4-qa.md`）

`gemma4-qa` は読み取り専用＋ログ出力のみ許可:

```
bash: "*" => deny
  allow: python gemma4_module/scripts/validate_gemma4.py*
  allow: python gemma4_module/scripts/qa_runner.py*
  allow: python -m unittest discover -s gemma4_module/tests*
edit: deny
write: gemma4_module/logs/** のみ
```

結果として Skill 定義・Schema・`master/script.json` の変更は**構造的に不可能**。
テストが赤でも勝手に直せないので、報告と修正の責務が分離される。

## 副作用としての制約

`git status` / `git diff` も deny されるため、**「変更なし証明」は親セッションが代行**する必要がある。
親側での確認手順:

1. `git status --porcelain` — 想定外の差分がないか
2. `gemma4_module` 配下の mtime 走査（`__pycache__/*.pyc` の更新のみが正常）
3. `master/script.json` の mtime が動いていないこと

## 検収時の運用

- 証跡を残したい場合は `--log-out` / `--report-out` / `--fixed-timestamp` を明示指定
- mock 緑は「契約・配線の健全性」の証明であって、意味品質の証明ではない
- 期待値そのものを書き換えたくなったら、それは検収ではなく**仕様変更**として起票する

関連: [[entities/gemma4-qa-module]]
