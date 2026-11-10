---
name: manga-name
description: 漫画ページ画像（＋直前ページ文脈）から、ストーリー位置・前段状況・コマ比率・ビジュアル要素・セリフ/オノマトペを Gemini 等の VL チャットで抽出し、検証・台本Markdown変換・Manga Gitflow 互換 JSON 変換・抽象構造パターン出力を行う。
---

# manga-name

漫画のページ画像（+直前状況） → 検証済み構造JSON → **「漫画台本 (.md)」** と **「Manga Gitflow 互換 JSON (.json)」** と **「抽象構造パターン (.yaml)」** を生成するスキルです。

抽出した抽象構造パターン（`patterns.yaml`）は、前段の `skills/manga-novel-to-script`（小説 → 漫画台本）や演出知識ベースの参照事例として利用します。

## 設計方針（ページ全体 VL + 比率ベース）

1. **ページ全体画像をそのまま Gemini チャット（ブラウザ / agent-browser / VL）に渡す**
   - 商業漫画で頻発する「枠跨ぎの吹き出し・効果音」「枠なしモノローグ・手書き小文字」「白抜き・無言コマ」「断ち切りコマ」「作中看板・ラベル文字」「コマ間余白（ガター）小要素」を取りこぼさないため、切り抜きではなくページ全体を渡します。
   - 第1ページ上端/下端のタイトルロゴ・柱等の非本編帯は本編 `panels[]` から除外し、`page_flow_note` 等に記録します。
   - 必要であれば `scripts/prepare_grid.py` で薄い10%正規化グリッド（0.0〜1.0）を重ねた補助画像を生成して渡します。
   - **直前ページまでの短いあらすじ（`context_before`）** を添えることで、めくり前後の連結（前ページ末のフリ→次ページ右上小コマの受け→左上大ゴマの開示）やストーリー上の位置を拾います。
2. **`scripts/validate_name.py` で壊れたJSONを弾く**
   - Gemini 等から返った JSON（コードフェンス混入も自動除去）を `schema/page-name.schema.json` 準拠で厳格検証します。
   - 吹き出し形状 11 種（`ellipse`, `thought`, `box`, `rounded`, `double_box`, `jagged`, `flash`, `burst`, `wavy`, `dashed`, `none`）としっぽ 5 種（`none`, `triangle`, `curved`, `dots`, `zigzag`）も検証・保持します。
3. **`scripts/export_outputs.py` で用途別に出力する**
   - `--script-out`: **漫画台本向け出力 (`.md`)**
   - `--master-out`: **Manga Gitflow 互換 JSON ドラフト (`.json`)**（`schema_version: "1.0"`）
   - `--patterns-out`: **抽象構造パターン (`.yaml`)**（無言コマ数や面積コントラスト比を含み、`manga-novel-to-script` で `--suggest-patterns` により参照可能）

---

## 実行手順（リポジトリルートから）

```bash
# 1. （任意）10%グリッド補助画像の生成（元画像は不変更）
python skills/manga-name/scripts/prepare_grid.py "path/to/pages/*.png" --out-dir build/name-grid

# 2. prompts/vl-page-to-name.md とページ画像をチャット Gemini へ渡して JSON を保存

# 3. バリデーション
python skills/manga-name/scripts/validate_name.py path/to/raw.json --clean-out path/to/valid.json

# 4. 台本 Markdown / Manga Gitflow 互換 JSON / 抽象パターンの出力
python skills/manga-name/scripts/export_outputs.py path/to/valid.json \
  --title "分析タイトル" \
  --script-out path/to/script.md \
  --master-out path/to/master_draft.json \
  --patterns-out path/to/patterns.yaml
```

---

## 注意事項

- **個人分析用の扱い**：既存作品のセリフ全文や画像を含む分析データ（`valid.json` / `script.md` / `master_draft.json`）は個人の作業フォルダに留め、リポジトリへの公開・配布は避けてください。
- **知見としてスキルに混ぜる場合**：固有名詞とセリフ原文を除いた抽象構造パターン（コマ面積比・ビートの役割・文字数帯・演出メモ）を参照してください。
