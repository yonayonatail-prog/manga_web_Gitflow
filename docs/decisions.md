# 設計意思決定ログ（Decision Log）

`human-decision-brief` スキルに基づく人間承認済みの設計決定履歴です。

| 日付 | 決定ID | 決定事項 | 推奨案と理由 | 採否 | 備考 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-11-24 | P1-01 | 確定済み正本（`master/script.json`）を人間操作で AppSheet / Sheets へ読み込む入口 | AppSheet の `SYNC_MASTER` トリガー ＋ PC Studio の「Sheets へ同期」ボタンの両対応（正本 → Sheets 片方向同期）。PC 作業後にスマホを開かず同期でき、外出先でスマホから最新正本を引ける。同一話数内は手入力保護の差分更新、別作品／別話数切替時は旧行をローカル自動退避してから入れ替え。 | 承認 | PC とスマホを同時操作しない制作導線（PC で仕込み→離席→スマホで確認）に合致。 |
| 2026-11-24 | P1-02 | 作品修正ループと Skill 学習（知識抽出）ループの分離 | `RUN_GEMMA4_REVISION` / `RUN_REBUILD`（および `APPROVE_DRAFT`）は作品修正・正本確定と修正理由の記録に専念させ、学習候補の抽出は独立トリガー `EXTRACT_SKILLS` へ分離する。1 話完了時にまとめて体系化し、話数を経て頻出傾向から改良する。 | 承認 | スマホの承認済み修正理由＋PC Studio 側の手動修正理由の両方を抽出ソースに含める。 |
| 2026-11-24 | P1-03 | 知識抽出の分類軸（普遍演出ルール vs モデル・サービス固有制約、場面トーン） | 既存の 5 タブ構成を維持し、`3_Skill_Gemma4` 末尾に `rule_scope`（`model_agnostic` / `qwen_edit` / `comfy_sdxl` / `gemini` / `model_specific`）と `scene_tone`（`all` / `gag` / `battle` / `romance` / `serious` / `explicit`）を追加。既存の安全隔離軸（`Gemma4専用` / `共通安全`）と直交管理し、`layout` / `sfx` カテゴリも明示対応する。 | 承認 | ギャグ・バトル・恋愛・エロ等のトーン別禁則や効果音レイアウトも整理し、モデル切替時の誤注入を防ぐ。 |
| 2026-11-24 | P1-04 | 1 話完了時の公開前画像レビューの組み込み方 | 新規タブや専用ツールは作らず、既存の漫画編集レビュー Skill（`manga-editor-review` の VL レビュー）＋ Studio ビューア／`2_Review` を活用。絵を直さない「次回への反省点」（`decision=OK` かつ `reason_why` 記載、または PC 修正メモ）も `EXTRACT_SKILLS` の抽出対象に含める。 | 承認 | 既存 `manga-editor-review` スキル（VL ベース）と衝突せず、`direction_note` の人間専用契約も維持。 |
