# Wiki Index

このコードベース／ワークスペースの知識をまとめたページ一覧。

## concepts

- [[concepts/manga-page-capture]] — 少年ジャンプ＋のリーダーから漫画ページをキャプチャする手順と落とし穴（canvas taint、スロット12個の仮想化、760×1200 取得）
- [[concepts/manga-teacher-data]] — `漫画教師データ/` に置いた参照用ページ画像セットの構成と位置づけ
- [[concepts/charsheet-source-recovery]] — 発注の `元画像: <>` が空でも、チャット添付の base64 を `opencode.db` から復元して `--source` に渡す
- [[concepts/model-agnostic-prompt-grammar]] — モデルを選ばないプロンプトの作り方（正体/可変の2層、角度の数値化、JSON正本）
- [[concepts/manga-monochrome-lora-pipeline]] — 白黒漫画キャラLoRAの8ステージと落とし穴（線画・網点・Offset Noise）

## entities

- [[entities/manga-gitflow]] — このリポジトリのパイプライン構成・鉄則・モデル鎖・キャラLoRA/ポーズの受け口
- [[entities/dataset-deviser]] — 参照1枚→24ショット→キャプション→学習config。MIT。キャプション形式をモデル系に合わせられる
- [[entities/comfyui-identity-forge]] — 角度・表情ごとの**プロンプトのリスト**を吐くComfyUIノード群。描画モデル非依存
- [[entities/prompt-generation-models]] — TIPO / DanTagGen / DART（生成）と WD14 / Camie / PixAI（タガー）
- [[entities/manga-character-sheet]] — 元画像1枚→パーツ個別生成→シート合成→LoRA素材。identity台帳・段階参照・カット表・Gemini UI自動化・再開契約

## sources

- [[sources/oss-character-lora-prompt-tools-2026]] — 漫画キャラLoRA向け「プロンプト生成」OSSの棚卸しと推奨スタック（2026-11）

## 未整備（lint 候補）

- `concepts/dependency-hash` — Python 依存グラフによる再生成判定
- `entities/planner` — `build/prompts/` 派生 JSON の契約
- `concepts/locked-assets` — 再生成を生き残るロックの意味論
