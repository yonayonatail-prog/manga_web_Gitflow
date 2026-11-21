---
name: manga-combat-extractor
description: 漫画の連続ページから戦闘・心理戦・駆け引きの演出文法を客観的に解析・抽出・抽象化する専用スキル。観測事実と推論を厳密に分離し、1ビート＝1コマに固定せず、演出機能別に体系化された文法ライブラリ（combat-grammar.yaml）を構築する。下流の演出設計（CombatDirector / Name）とは明確に分離された逆工学パイプライン。
---

# manga-combat-extractor（戦闘・演出文法抽出スキル）

このスキルは、参考漫画の連続ページ（コマ画像やネーム）を解析し、**「なぜ読者の頭の中で戦闘や駆け引きが成立するのか」という演出の原理・文法をリバースエンジニアリングして体系化する**ための専用スキルです。

> [!IMPORTANT]
> **「漫画を解析するSkill（Extractor）」と「漫画の演出を設計するSkill（Director / Name）」を絶対に混同しないこと**
> - **本スキル（Extractor）**: 既存漫画を観察し、事実と推論を分けて演出原理を抽出し、人間レビューを経て文法ライブラリへ蓄積する「逆工学」。
> - **下流スキル（CombatDirector / Name）**: 蓄積された文法ライブラリを参照して、新しい脚本やネームのコマ割りを設計する「順工学」。
> - 本スキルは演出設計や `master/script.json` の変更を一切行いません。

---

## コア設計原則（修正3原則）

### ① 観測・解釈・文法化の厳格な3段階分離
VLモデルが漫画を読んで、いきなり「このコマは敵を誘導するための伏線」と断定すると、誤読がそのままSkillに蓄積されてしまいます。
本スキルでは以下の3段階を不可逆な別レイヤーとして処理します。

| 段階 | 成果物 | 性質 | 出力例 |
| :--- | :--- | :--- | :--- |
| **Step 1: 観測 (Observation)** | `observation.schema.json` | **客観的事実のみ**（推論・心理描写・演出解釈の混入を厳禁） | 「2コマ連続で手元のアップがある」「手首の角度が下向きから上向きへ変化」「背景は白ベタ」 |
| **Step 2: 解釈 (Interpretation)** | `combat-beats.schema.json` | **演出仮説・認知誘導の推論**（参照コマ・観測ID・確信度・代替仮説を付与） | 「攻撃の予兆を読者に意識させている可能性（確信度: 0.92）」「代替仮説: 単なる指先手品の描写」 |
| **Step 3: 文法化 (Abstraction)** | `combat-grammar.yaml` | **一般化された演出原理**（作品固有要素の除去、適用条件・失敗条件の明示） | 「重要動作の直前に部分情報を提示し、予測を誘導する（機能: prediction_and_reversal）」 |

### ② 1ビート＝1コマに固定しない（認知単位と表現の多対多対応）
駆け引きや心理戦では、**1つの判断を3コマに分解して心理変化を描くこと（`one_to_many`）もあれば、複数の攻防動作を1コマに凝縮して処理すること（`many_to_one`）**もあります。

- `combat_beats.json` は物語上の**「認知・判断・状況変化の単位（Cognitive / Tactical Unit）」**として定義します。
- コマ割りやコマ運びの具体的な決定権は、下流のネームSkill（`manga-name` 等）に委ねます。
- ここを1対1に固定しないことで、学習したコマ運びの自由度と表現力を最大限に活かします。

### ③ 作家別文法は「出典」であって「命令」ではない
`grammar_togashi_mindgame` のような作家名を冠した命令IDを禁止します。

- 文法ルールは**演出機能別カテゴリ**に分類して整理します：
  - `information_asymmetry`（情報の非対称性: 読者/キャラA/キャラBの間で誰が何を知っているか）
  - `prediction_and_reversal`（予測と裏切り: 読者に予測モデルを立てさせてから覆す）
  - `action_continuity`（動作の連続性・運動知覚: 予兆→タメ→ヒット→残響）
  - `delayed_reveal`（開示遅延: 原因と結果の間にコマ枠やめくりを挟む）
  - `cognitive_overload`（認知的負荷: 情報過多や複数選択肢による圧迫）
  - `spatial_anchoring`（空間定位・間合いの視覚的固定）
  - `tension_escalation`（緊張の段階的引き上げ）
- 作家・作品・巻・ページ・コマは**「出典メタデータ（sources）」**として保持します。
- これにより、複数作家・複数作品から同一の演出原理が発見された場合、1つの文法ルールに出典を追加・統合（merge）して確信度と普遍性を高めることができます。

---

## ディレクトリ構成

```
skills/manga-combat-extractor/
├── SKILL.md                          # 本仕様書
├── schema/
│   ├── observation.schema.json       # Step 1: 観測事実スキーマ
│   ├── combat-beats.schema.json      # Step 2: 認知ビートスキーマ（多対多コマ対応）
│   └── combat-grammar.schema.json    # Step 3: 文法抽象化スキーマ
├── prompts/
│   ├── 1_observe_panels.md           # 客観的事実観測プロンプト
│   ├── 2_interpret_tactics.md        # 戦術意図・読者誘導解釈プロンプト
│   └── 3_abstract_grammar.md         # 演出機能別文法抽象化プロンプト
├── scripts/
│   └── combat_extractor.py           # 検証・トレーサビリティ・マージ・レビューCLI
└── references/
    ├── combat-grammar.yaml           # 正本演出文法ライブラリ（承認済み文法群）
    └── sample_run/                   # 完全な抽出・追跡実例
        ├── sample_observation.json   # 観測データ実例
        ├── sample_beats.json         # ビートデータ実例
        └── sample_extracted_grammar.yaml # 抽出文法実例
```

---

## 抽出・運用の5ステップ

```mermaid
flowchart TD
    A["参考漫画の連続ページ画像"] --> B["Step 1: コマ観測<br/>（prompts/1_observe_panels.md）"]
    B --> C["observation.json<br/>（客観的事実のみ）"]
    C --> D["Step 2: 演出解釈・認知ビート抽出<br/>（prompts/2_interpret_tactics.md）"]
    D --> E["combat_beats.json<br/>（多対多対応・確信度・代替仮説）"]
    E --> F["Step 3: 文法抽象化<br/>（prompts/3_abstract_grammar.md）"]
    F --> G["extracted_grammar.yaml<br/>（機能別分類・適用条件・失敗条件）"]
    G --> H["Step 4: トレーサビリティ検証<br/>（combat_extractor.py trace）"]
    H --> I["Step 5: 人間レビュー・承認<br/>（combat_extractor.py review）"]
    I --> J["正本文法ライブラリへのマージ<br/>（references/combat-grammar.yaml）"]
```

### 1. 検証コマンド (validate)
スキーマおよび必須フィールド（確信度、観測ID、失敗条件、検証フラグ等）を検証します。
```bash
python skills/manga-combat-extractor/scripts/combat_extractor.py validate \
  --observation observation.json \
  --beats combat_beats.json \
  --grammar extracted_grammar.yaml
```

### 2. 出典・読順・根拠の監査コマンド (audit)
書誌の矛盾（例: No.108とカストロ戦の不一致）、原画像の未確認、コマ読順の逆行、観測への主観語彙混入をカテゴリ別に診断します。
```bash
python skills/manga-combat-extractor/scripts/combat_extractor.py audit \
  --observation observation.json \
  --beats combat_beats.json \
  --grammar extracted_grammar.yaml
```

### 3. 逆引きトレーサビリティ検証 (trace)
文法ルールから、解釈・観測事実・参照コマ、さらにはディスク上の実在画像ファイルまでを完全逆引き検証します。
```bash
python skills/manga-combat-extractor/scripts/combat_extractor.py trace \
  --grammar extracted_grammar.yaml \
  --observation observation.json \
  --beats combat_beats.json
```

### 4. 人間レビューによる承認 (review)
演出原理の妥当性、反証可能性、アンチパターンを確認し、ステータスを更新します。
※原画像未確認（`visual_verified: false`）または書誌不一致の文法は、システムにより `approved` への昇格が拒絶されます。
```bash
python skills/manga-combat-extractor/scripts/combat_extractor.py review \
  --grammar-file extracted_grammar.yaml \
  --grammar-id prediction_and_reversal.partial_information_bait \
  --status approved \
  --notes "実画像とのピクセル照合を完了。承認。"
```

### 5. 正本文法ライブラリへの統合 (merge)
検証・承認済みの文法のみを `references/combat-grammar.yaml` へマージします。
※未確認（`visual_verified: false`）のデータは、正本汚染防止ガードにより自動的にマージが遮断されます。
```bash
python skills/manga-combat-extractor/scripts/combat_extractor.py merge \
  --base skills/manga-combat-extractor/references/combat-grammar.yaml \
  --incoming extracted_grammar.yaml \
  --output skills/manga-combat-extractor/references/combat-grammar.yaml
```

---

## 検収基準（トレーサビリティの第一原則）

1. **再現性と追跡性**: 同じ参照シーンを再分析したとき、文法の主張（Principle / Hypothesis）がどのコマ（Panel ID）のどの描画事実（Observation）から導かれたのかを完全に逆引き追跡できること。
2. **事実と推論の混同ゼロ**: `observation.json` 内に「焦っている」「油断している」「伏線」等の推論ワードが含まれていないこと。
3. **多対多の柔軟性**: 認知ビートが単一コマに縛られず、`one_to_many`（分解）や `many_to_one`（凝縮）として表現できること。
4. **機能別分類と出典分離**: 文法IDに作家名が含まれず、演出機能で分類され、作家・作品名は `sources` 配列内に保持されていること。
