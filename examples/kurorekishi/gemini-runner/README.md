# Gemini CDP ジョブランナー

Node.js 22 以上。既存のログイン済み Chrome を CDP ポート 9222 で起動し、Gemini タブを開いてください。画像生成は従来どおり CDP のページ操作です。同じ Chrome と state で複数のランナーを同時に実行したり、実行中に別のダウンロードを始めたりしないでください。

```powershell
$runner = 'C:/Users/minx-/Documents/就活/.tmp/gen_gemini.mjs'
node $runner --dry-run
node $runner --dry-run p001_03
node $runner --retries 2
node $runner --retries 0 p001_03
```

位置引数は panel ID です。指定しても保存済みのコマはスキップします。`--retries` は初回に追加する回数（0～9、既定2）。最後の試行も失敗するとそのコマを `failed` にして停止します。同じコマンドを再実行すると、`failed` や中断時の `running` に対して新しい試行を開始します。失敗原因と試行番号は state とログに記録します。

`prompts/*.txt` を1ファイル1ジョブとして読みます。出力は `examples/kurorekishi/<panel_id>.jpg`。試行専用の `_downloads/` で一時ファイルが消え、非ゼロのサイズと更新時刻が3回連続で同じになってから保存します。JPEG はそのまま保存し、PNG/WebP の変換時のみ PATH 上の `ffmpeg` が必要です。フルサイズのダウンロードが来ない場合は再試行します。失敗した試行のダウンロードは調査用に残ります。

state は旧 `done` マップを保持したまま `version: 1` と `jobs` を追加し、最初のジョブ更新時に移行します。JPG が欠損・不完全な旧完了記録は `repair` になります。保存直前に出力ハッシュを記録するため、画像保存と `done` 記録の間で止まった場合は一致する JPG を再利用します。dry-run は Chrome、state、ログ、画像を変更しません。`recover` は再生成なしの状態修復、`resume` は中断した試行の再開です。

実行ログは旧パスの `gen_gemini.log` に追記します。失敗時は state と同じフォルダに `debug_<panel_id>_<attempt>_*.json` と JPG スクリーンショットを残します。Chrome が切断されて取得できない場合は JSON に理由を記録します。スクリーンショットには Gemini の表示内容が含まれます。

リポジトリ側の `gen_gemini.mjs` も直接実行できます。配置する場合は `gen_gemini.mjs`、`jobs.mjs`、`job-files.mjs` を同じフォルダに置いてください。`gen_prompts.mjs` は従来どおり使えます。
