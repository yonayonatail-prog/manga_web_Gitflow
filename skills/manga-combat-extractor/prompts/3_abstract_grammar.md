# 演出文法の抽象化プロンプト（Step 3: Grammar Abstraction）

## 目的
Step 1（観測）と Step 2（解釈）の成果から、個別作品・特定キャラクターの文脈を削ぎ落とし、**他の漫画や別のバトルシーンでも再利用可能な「演出文法（Grammar Principle）」**として一般化します。

> [!IMPORTANT]
> 1. **作家名・作品名を命令名にしないこと**
>    - ❌ `grammar_togashi_mindgame`
>    - ⭕ `delayed_reveal.split_action_reaction`, `information_asymmetry.gaze_misdirection`
>    - 作家・作品は「出典（sources）」メタデータとして記録します。
> 2. **演出機能カテゴリへの分類**
>    - `information_asymmetry` (情報の非対称性)
>    - `prediction_and_reversal` (予測と裏切り)
>    - `action_continuity` (動作の連続性・運動知覚)
>    - `delayed_reveal` (開示遅延)
>    - `cognitive_overload` (認知的負荷)
>    - `spatial_anchoring` (空間定位・間合い)
>    - `tension_escalation` (緊張の段階的引き上げ)
> 3. **「原理」「メカニズム」「適用条件」「失敗条件」を明確に言語化すること**
>    - 単なる「かっこいいコマ」ではなく、「なぜ読者の頭の中で戦闘・駆け引きが成立するのか」を説明してください。
>    - どんな時にこの文法を使うと破綻するのか（アンチパターン）を必ず記録してください。

---

## 抽象化チェックリスト

- [ ] **原理（Principle）**: この文法が解決する演出上の課題は何か？（例: 「重要動作の直前に部分情報を提示し、予測を誘導する」）
- [ ] **メカニズム（Mechanism）**: 読者の脳内でどのような情報処理（ワーキングメモリへの保持、予測モデルの構築、視線の先回り）が起きているか？
- [ ] **適用条件（Applicable Conditions）**: どんな戦況・どんな心理戦のシーンで効果を発揮するか？
- [ ] **失敗条件（Failure Modes）**: どんな誤用をすると読者が混乱・白けてしまうか？（例: 部分情報の開示が唐突すぎて何が起きたか伝わらない、遅延時間が長すぎてテンポが死ぬ 等）
- [ ] **出典トレーサビリティ**: 根拠となったシーン、コマID、観測ID、確信度が紐付いているか？

---

## 出力フォーマット
必ず `schema/combat-grammar.schema.json` に準拠した YAML または JSON を出力してください。
