---
name: manga-editor-review
description: Review rendered manga pages with VL from a commercial manga editor's perspective after initial JSON authoring and asset placement, emit structured editorial comments first, and apply safe non-destructive JSON refinements without polluting human learning notes or triggering unplanned image regeneration.
---

# Manga Editor Review（編集者サブエージェント Skill）

AIが初期 `master.json` を生成し、画像素材の生成・配置（Rev A）を終えた直後に挟む、**「完成ページ画像の視覚検査 → 編集者赤入れコメント → JSON一次修正（Rev B）」**を担当するスキルです。

人間が Studio でゼロから素の粗（フキダシ被り、しっぽズレ、文字過多、重複説明など）を直す前に、編集者目線の一次ブラッシュアップと「画像リテイク要否の切り分け」を完了させることで、人間の作業を高度な演出・最終仕上げに集中させます。

---

## 同梱リファレンス・プロンプト

- `references/01_editorial_principles_web.md`: 出版社公式講座・編集者講義録などの公開一次情報から抽出したチェック原則（`E-01`〜`E-15`）と JSON 操作対応表。
- `prompts/vl-page-review.md`: 完成ページ画像を VL に見せて、先に編集者コメントを出させるための標準プロンプト。

---

## 実行タイミングとリビジョン運用（超重要）

本リポジトリの知見回収ループ（`scripts/extract_knowledge.mjs` / `shared/semantic-diff.mjs`）と衝突しないよう、次の3段階を厳守します：

1. **Rev A（素材配置直後・未修正）**:
   - AI初稿 JSON に画像素材（Gemini / ComfyUI 等）を取り込んでビルド可能な状態。ユーザーが「素材配置まで終わりました」と合図する基準点。
2. **Rev B（本スキル実行後：編集者AIによるコメント＋JSON一次修正）**:
   - 編集者レビューコメントを別ファイル（例：`build/reviews/review_<rev>.md` または `OUTPUT.review.md`）へ保存。
   - **安全な JSON 修正のみ**を適用し、検証（`--validate`）通過後に保存する。
3. **Rev C（人間による最終仕上げ）**:
   - 人間が編集者コメントと Rev B を確認し、残りの微調整・リテイク判断・`dialogue[].direction_note` 入力を行って確定する。

> **知見汚染の防止**:
> - 本スキルは **`dialogue[].direction_note` を絶対に編集・追記しない**こと（`direction_note` は `server/index.mjs` や `shared/knowledge-extractor.mjs` で **`origin: 'human_explicit'`** として扱われるため、AIのコメントを書き込むと人間ノウハウと混ざる）。
> - `extract_knowledge.mjs` によるスキル学習抽出は、原則として **Rev B → Rev C（人間が編集者AIの結果をさらに直した差分）** に対して実行する。

---

## 手順（2段階ワークフロー）

### Step 0: 対象ページの完成画像と文脈を揃える
1. 正本（`master/script.json` 等）が有効であることを確認する（`python build.py master/script.json --validate`）。
2. Studio 編集UIではなく、読者向けビューア（`build/viewer/` / `shared/renderer.mjs` の `renderReader` 等）で描画された **完成ページ画像（`.manga-page` 単位）** を用意する。
   - 座標調整の精度を上げるため、可能であれば「素の完成ページ画像」に加えて「コマID・吹き出しID・10%正規化グリッドを重ねた補助画像」も用意してペアで渡す。
3. 各ページ画像とあわせて、`characters[]`、直前ページ末の状況（`prev_page_summary`）、対象ページの JSON を準備する。

### Step 1: 編集者コメントの先行出力（赤入れフェーズ）
- `prompts/vl-page-review.md` と `references/01_editorial_principles_web.md` を参照し、**JSONを書き換える前に、まず全ページ分の編集者レビューコメントを生成**する。
- 指摘は必ず次の3カテゴリに明確分類する：
  1. **`[JSON修正]`**: レイアウト・吹き出し・しっぽ・文字組・軽微なセリフ整理で直せるもの（画像再生成なし）。
  2. **`[画像リテイク推奨]`**: 絵の破綻、文字/吹き出しの焼き込み、感情と表情の不一致、構図自体を作り直す必要があるもの。
  3. **`[構成・演出相談]`**: コマ数変更、ページ跨ぎ修正、`composition.tree` の大幅改変、物語根幹に関わる変更案。
- レビュー全文は `.review.md`（例：`build/reviews/editor_review.md`）として保存し、人間が読んで判断できるようにする。

### Step 2: 安全な範囲での JSON 一次修正
Step 1 で **`[JSON修正]` と判定した項目だけ**を JSON に適用する。

#### 触ってよいフィールド（画像再生成を伴わない工程）
- `dialogue[].balloon`（`x`, `y`, `w`, `h`, `shape`, `tail`）およびコマ内読順（`dialogue[]` の並び順）
- `dialogue[].text`（重複説明の削除、口調を壊さない圧縮、縦書き向けの `\n` 改行整理）、`font_size`, `font_weight`
- `sfx[]`（`x`, `y`, `w`, `h`, `rotation`, `font_family`, `font_size`, `font_weight`, 軽微な `text` 調整）
- `panel.layout`（`x`, `y`, `scale`, `flip`）および `panel.background.transform`（`x`, `y`, `scale`, `flip`, `z`）
  - ※注意：`flip: true` を使う場合、背景や人物に文字・非対称の小物が含まれる絵では使わない。
- `style.text` 全体の軽微な可読性調整（必要な場合のみ、変更理由をレビューに明記）

#### 絶対に触ってはいけない／勝手に実行してはいけないこと
- **IDの改変・再採番禁止**：`page.id`, `panel.id`, `dialogue[].id`, `sfx[].id` を変えない。
- **ロック素材の保護**：`panel.asset.locked === true` や `panel.asset.source === "manual"` の保護を解除・差し替えしない。
- **`direction_note` の保護**：既存の `dialogue[].direction_note` を削除・上書きせず、AIのレビューコメントもここに書かない。
- **画像再生成の勝手な実行禁止**：`visual.prompt` / `visual.seed` / `visual.width` / `visual.height` / `background.prompt` を勝手に書き換えて ComfyUI や Gemini 生成を走らせない（リテイク案は `.review.md` に提案として書くだけにする）。
- **`composition.tree` の無断破壊禁止**：既に構築されている `composition.tree` を壊さない。コマ割り自体の変更提案は `[構成・演出相談]` に留める。

### Step 3: 検証と完了報告
修正後の JSON に対して、必ず公式検査とプレビュー確認を行う：

```sh
python build.py <TARGET_JSON> --validate
python build.py <TARGET_JSON> --mock --output build/editor-review-preview
```

可能であれば `build/editor-review-preview/viewer/` を再度キャプチャし、**「指摘した顔被り・文字潰れ・しっぽズレが解消されているか」を VL で1回セルフレビュー**してから完了とする。

最終報告には以下を必ず含める：
1. レビュー対象ファイル・リビジョン、レビューレポート（`.review.md`）の保存先
2. 実際に JSON へ反映した修正一覧（コマID・変更概要）
3. **`[画像リテイク推奨]` コマ一覧**（理由と `visual.prompt` 改善案）
4. **`[構成・演出相談]` 一覧**（人間の判断待ち事項）
5. 検証コマンドの実行結果（`--validate` / `--mock` / 必要なら `npm test`・`npm run check`）
