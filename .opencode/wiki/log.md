# Log

## [2026-11-10] ingest | 漫画ページのキャプチャ手順（少年ジャンプ＋）
少年ジャンプ＋の2話分（第3話・第342話）のページ画像をブラウザで収集した作業から、リーダー構造と手順を
`concepts/manga-page-capture.md` に記録。taint された canvas、12 スロットの仮想化、760×1200 での取得方法。

## [2026-11-10] ingest | 漫画教師データ（参照用ページ画像セット）
`漫画教師データ/` の構成（シリーズ／話フォルダ、連番 PNG、metadata.json）を `concepts/manga-teacher-data.md` に記録。

## [2026-11-10] ingest | 漫画キャラLoRA向けプロンプト生成OSS 調査（2026-11）

Web検索と公開READMEをもとに、キャラシート／多角度プロンプト／LoRAデータセットのOSSを棚卸しした。
結論は「単一OSSでは完結しない」。プロンプト生成層・データセット生成層・白黒前処理層の3層に分けるのが実務解。

新規ページ: `sources/oss-character-lora-prompt-tools-2026`、`concepts/model-agnostic-prompt-grammar`、
`concepts/manga-monochrome-lora-pipeline`、`entities/dataset-deviser`、`entities/comfyui-identity-forge`、
`entities/prompt-generation-models`、`entities/manga-gitflow`。

主な発見:
- `EnragedAntelope/dataset-deviser`（MIT）が要求に最も近い。キャプションを prose / Danbooru / e621 で切替でき、shot plan が trainer 非依存。
- Identity Forge の Turnaround はプロンプトの**リスト**を出すだけで描画モデルを縛らない。`view_label` でファイル名も整列。
- 角度はテキスト指定だと効かない。OpenPose 骨格／3D マニピュレータで固定するのが確実。
- 白黒学習は「カラーページをデサチュレートした合成グレー」で失敗する（PanelPainter v1）。実線画と Offset Noise が要点。
- タガーは Camie（70kタグ・artist/copyright 対応）＋ WD14 の併用が安全。artist タグは必ず落とす。

リポジトリへの含意: `bindings` の `lora_name` / `pose_image` で受け口は実装済み。欠けているのは上流（ショット選定・プロンプト量産・キャプション）。

## [2026-11-10] maintenance | index / log の復元

新規ページ追加の際に `index.md` と `log.md` を上書きしてしまった。セッション履歴から元の2ページ分
（`concepts/manga-page-capture`、`concepts/manga-teacher-data`）の記載を復元し、上記の調査エントリを追記した。
