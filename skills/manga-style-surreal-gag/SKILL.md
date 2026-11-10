---
name: manga-style-surreal-gag
description: シュールギャグ・不条理コメディ・テンポ重視の会話劇（7P短編等）を描く際に、ベースの manga-novel-to-script / manga-script-pack へ上乗せ適用する作風プロファイル（スタイルLoRA相当）。シリアス・ドラマ・サスペンス等の他ジャンル執筆時は読み込まないこと。
---

# manga-style-surreal-gag（シュールギャグ・会話劇 作風スキル）

このスキルは、**シュールギャグ・不条理コメディ・掛け合い中心の会話劇**を制作するときにだけ、ベーススキル（[manga-novel-to-script](../manga-novel-to-script/SKILL.md)・[manga-script-pack](../manga-script-pack/SKILL.md)）へ**着脱式のアダプター（作風LoRA相当）として重ねがけする**専用プロファイルです。

> **使い分け（汚染防止）**: シリアスなドラマ・恋愛・バトル・サスペンス等を描く際は、このスキルを読み込まずベーススキルのみを使用してください。

---

## 適用条件

- テンポ重視のギャグ・ボケ／ツッコミ掛け合い・不条理会話劇・7ページ前後でオチまで畳む短編コメディを作りたいとき。
- 1ページ 6〜10コマの細かいやり取りと、極端な大ゴマ／無言コマの落差で笑いのリズムを作りたいとき。

---

## 同梱リファレンス

- `references/comedy_7p_patterns.yaml`: 商業7P短編（潜入暴走型／密室すれ違いエスカレーション型）計14ページから固有名詞・セリフ原文を除いて抽出した実測構造パターン。
- `references/pacing_and_comedy_techniques.md`: 7Pマクロ配分、めくり視覚オチ、無言3連縦積みクロスカッティング、白背景スンッ急冷、画風温度差スイッチ、ウニフラッシュ焦り、寄生ミニ顔・残像、作中文字活用などの演出引き出し集。

---

## 実行手順（ベーススキルへの上乗せ方法）

### 1. 台本作成前（`manga-novel-to-script` と併用）

`--style surreal-gag` を明示指定して構造パターンを引出しとして取得し、`references/pacing_and_comedy_techniques.md` を参照しながら翻案します。

```bash
python skills/manga-novel-to-script/scripts/script_tools.py suggest-patterns --style surreal-gag --beat escalation
python skills/manga-novel-to-script/scripts/script_tools.py suggest-patterns --style surreal-gag --beat comedic_turn
python skills/manga-novel-to-script/scripts/script_tools.py suggest-patterns --style surreal-gag --beat resolution
```

### 2. 台本設計時の作風ポイント（仮説の引き出し）

1. **7P短編アーク**: P1日常＋末コマ違和感 → P2ルール／トリガー → P3最初の無言の間 → P4-5段階エスカレーション（圧縮ナレーション活用）→ P6溜め・突入引き → P7無言視覚オチ＋二段ひっくり返し締め。
2. **温度差と画風ギャップ**:
   - 劇画・美形調のシリアス作画のまま理不尽・物騒・的外れな台詞を言わせる。
   - 絶叫・大暴れ直後に「白背景＋棒立ち遠景＋極小フキダシ（スンッ落差）」へ急冷させる。
3. **コメディの「間」と細部演出**:
   - 無言3連縦積みクロスカッティング（外→内→外の完全無言3ビート）で気まずい沈黙を作る。
   - 聞き手の極小デフォルメ顔や枠なし手書き小ツッコミ（`balloon_shape_hint: "none"`）、`flash`×`thought` のウニフラッシュ焦りツッコミ、息切れ小円群、寄生ミニ顔ワイプを活用する。
4. **オチとめくり**:
   - 前ページ末で振り切り／突入を切り、めくった右上1コマ目に驚愕受け、または**無言大ゴマの絵面一発オチ**を置く。

### 3. パック化時（`manga-script-pack` と併用）

- 6〜10コマの掛け合いページや「右2小段（溜め）＋左2段ぶち抜き大ゴマ（キメ）」「左端の無言3連縦積み」では `layout_id: "custom"` + `layout.rect` を用いる。
- 枠跨ぎSFX・はみ出し叫び（`-2..2` 座標）と `none` 枠なし手書きツッコミを活用しつつ、キャラクター画像生成用 `visual.prompt` には引き続き文字・吹き出し・枠線を含めない。
