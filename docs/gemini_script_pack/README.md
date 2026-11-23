# MangaGitFlow チャット版Gemini用 正本台本配布パック

チャット版Gemini（Web版Gemini、Gemini Advanced、Google AI Studio、Gems）に小説やプロットを渡し、MangaGitFlowのStudioが読み込める完全な正本台本（`master/script.json` 準拠のJSON）を作成させるためのセットです。

---

## 同梱ファイル

1. **`gemini_instructions.md`**
   - Geminiに与えるシステム指示（プロンプト）。スキーマ違反やよくあるLLMの省略・誤記を防ぐガードレールが組み込まれています。
2. **`master.schema.json`**
   - MangaGitFlowの公式JSONスキーマ定義。
3. **`minimal_valid_master.json`**
   - 1ページ・3コマの完全な正本JSON見本（Few-Shot例）。これがあることでGeminiがキーを省略せずに出力できるようになります。

---

## 使い方

### おすすめ方法①：Gems（カスタムGemini）として作成する（Gemini Advanced向け）
台本作成専用のGeminiを1つ作っておくと、次回からプロットや小説をチャットに放り込むだけで正本JSONを返してくれるようになります。

1. Gemini画面左下の **「Gems マネージャー」**（または **「Gem を新規作成」**）を開きます。
2. **名前**: `MangaGitFlow 台本メーカー` など
3. **指示（Instructions）**:
   - `gemini_instructions.md` 内のコードブロック（```markdown ... ```）を丸ごとコピーして貼り付けます。
4. **ナレッジ（知識ファイル）**:
   - `master.schema.json` と `minimal_valid_master.json` の2ファイルをドラッグ＆ドロップしてアップロードします。
5. **保存** を押して完了です。

---

### おすすめ方法②：Google AI Studio で使う（開発者向け・無料）
より安定したJSON出力や温度（Temperature=0.2〜0.5推奨）の制御を行いたい場合に最適です。

1. [Google AI Studio](https://aistudio.google.com/) を開きます。
2. **System Instructions**:
   - `gemini_instructions.md` の内容を貼り付けます。
3. **Files（ナレッジ）**:
   - `master.schema.json` と `minimal_valid_master.json` をアップロードします。
4. **Structured Outputs**:
   - JSON Schemaに `master.schema.json` を設定することも可能です（※Response MIME type を `application/json` に設定）。

---

### 方法③：通常のチャットスレッドに都度渡す
1. チャット入力欄の「＋」（ファイル追加）ボタンから以下をアップロードします：
   - `master.schema.json`
   - `minimal_valid_master.json`
2. チャット欄に `gemini_instructions.md` の指示文と、作成したい原作（プロット・小説・脚本）を貼り付けて送信します。

---

## 生成後のチェック手順（ローカル環境）

Geminiが出力したJSONを `test_script.json` として保存した場合、以下のコマンドで構文とStudio適合性を検証できます：

```bash
# 1. 形式の事前検査（Python標準ライブラリ）
python C:\Users\minx-\.gemini\config\skills\manga-script-pack\scripts\preflight.py test_script.json

# 2. MangaGitFlow公式バリデーション
python build.py test_script.json --validate

# 3. 画像生成なしでプレビュー（モックビルド）
python build.py test_script.json --mock --output build/preview
```
