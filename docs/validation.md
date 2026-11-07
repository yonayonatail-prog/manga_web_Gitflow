# 検証記録 · 2026-09-18

- Node.js v24.15.0 / Python 3.12.14でmockの完全ビルドが成功。
- `npm test`: Pythonの10件の工程テストとNodeのPNG/ZIP/文字組/Studio統合テストが成功。
- `npm run check`: JavaScript構文、JSONパース、サンプル・実生成・正本パックの共有バリデーションが成功。
- 同梱Skillはskill-creatorの`quick_validate.py`で検証済み。
- ComfyUI v0.30.1、PyTorch 2.12.1+cu130、RTX 5060 Ti 8GB、localhost:8188で実生成。
- Animagine XL 4.0 → AnyLine manga_line → SAM3.1: 512×768の3コマのRGBA PNGと各mask PNGを取得。背景workflowで1枚の背景PNGを別生成。
- `examples/live/master.json`の配置だけを変更して再ビルド。全コマのraw/line/segmentは`unchanged`、layout/renderのみ`built`。背景プロンプト変更時も人物工程は`unchanged`。
- ブラウザの日本語/English切替で台詞DOMが切り替わり、人物画像のsrcは全件同一。
- 390×844のスマホ画面で各コマが縦スクロール表示されることを確認。
- Studioの正本コミット → 台詞2工程だけのビルド → ZIP書き出し → 手修正ロック → 過去revisionの復元を独立した一時プロジェクトで検証。

未検証: RunPod上でのDockerビルド・起動、実Qwenサーバー接続、FLUX.2 klein 4B実生成（4B用text encoder不足）。4Bへ9B用Qwen8Bを接続した実行は寸法不一致で失敗したため、正しいQwen4Bを要求する設定へ修正。正本を書き換えず、別の既存バックエンドで実GPU経路を検証した。
