# モバイルプリビズ連携 v0.2

スマホ・iPad・PCでは、Google Driveの `作品名/prbz依頼/inbox/` にPNGを保存する。
PC側のGoogle Drive同期フォルダを `--root` に指定する。Drive API接続は不要。
正本JSON、Draft、ComfyUI、plannerには接続せず、画像・LLM生成も実行しない。
自動生成・Projects通信・自動pushを有効にする別サービスは [自動連携手順](prbz-integration.md) を参照。

## 準備と実行

Python 3.10以降とPillowが必要（`pip install -r requirements.txt`）。
指示カードにはWindowsのメイリオ、LinuxのNoto CJK等の日本語フォントが必要。
見つからない場合は `FONT_PATH` 環境変数にフォントのパスを設定する。

```powershell
python tools/prbz_manager.py prepare --manifest examples/prbz-panels.json --root "G:/マイドライブ/作品名/prbz依頼"
python tools/prbz_manager.py scan --root "G:/マイドライブ/作品名/prbz依頼" --output docs/prbz-gantt.md
python tools/prbz_manager.py watch --root "G:/マイドライブ/作品名/prbz依頼" --interval 60 --output docs/prbz-gantt.md
```

`prepare` は `inbox` とコマ別のdirective PNG/TXT/metaを作る。
PNGにはTXTと同じ情報を描画し、全文を `directive` iTXtにも保持する。
既存カードが一つでもあるコマはスキップする。演出を更新する場合のみ `--force` を指定する。
プレビズ素材は移動・改名・上書きしない。`--force` も検収履歴や競合の採用履歴をリセットしない。

```text
prbz依頼/
  inbox/
    p001_03_prbz.png
    p001_03_prbz_俺_青.png
    p001_03_prbz_好き子_赤.png
    p001_03_prbz_好かれ子_紫.png
  p001_03/
    p001_03_directive.png
    p001_03_directive.txt
    p001_03_meta.json
  .prbz/
    state.json
    writer.lock
```

従来の `p001_03/` 内への直接保存も受け付ける。
`page006_01` 等の旧コマIDは自動変換しない。ファイル名と保存先のコマIDが違う場合も警告して除外する。
他作品の素材が混ざらないよう、作品ごとにrootを分ける。

## manifestと検収

- `panel_id`: `p001_03` 形式で一意。
- `characters`: `[{"name":"ハル","color":"青"}, ...]`。この配列がコマの人物・色ID定義。人数上限なし。
- 人物名はアンダースコアを含められる。色IDはアンダースコアを含められない。パス区切りや制御文字は禁止。
- `work`, `title`, `intent`, `composition`, `acting`, `lighting`, `notes`: 任意の文字列。
- `canvas`: 任意の `{"width":768,"height":1024}`。指定時は全必須PNGがこのサイズであることを要求する。
- `start`, `due`: 任意の `YYYY-MM-DD`。逆転・不正な日付はエラー。両方あるコマだけガントに表示する。

全体PNGを1枚、定義した全人物の個別PNGを各1枚要求する。
人物・色IDはファイル名で照合し、未登録の組み合わせは警告して採用しない。
PNGの色そのものや人物の同一性は画像解析しない。

新着・変更直後は `sync_pending`。最低2秒を空けた別の観測でサイズ・mtime・SHA-256が同じことを確認してから検収する。
`scan` は待機しないので、初回の後に再実行するかwatchを使用する。`--settle-seconds` で待ち時間を変更できる（正の値）。
読み取り失敗、検収中の変更も `sync_pending` として再試行する。
mtimeが同じ内容差し替えも検知するため、ポーリング時にハッシュを読む。変更がないPNGは再デコードしない。

PNG形式・CRC・画素デコードを検証し、全必須素材の幅・高さを一致させる。
破損、空ファイル、PNG以外の内容、アニメーションPNG、サイズ不一致は `invalid_assets`。
同じサイズでも同じカメラ・構図とは保証できない。構図の一致は後工程で人が確認する。

通常の遷移は `directive_ready → waiting_prbz → prbz_partial → prbz_complete → ready_for_generation`。
一括投入ではpartialを省略する。`prbz_complete` は検収成功直前の到着マイルストーンとして履歴に残し、
現在状態は検収結果に応じて `ready_for_generation` / `invalid_assets` / `sync_pending` とする。
削除・変更後は待機・一部到着・異常状態に戻る。到着数は必須名の検出数であり、検収不合格でも数える。
`generating`, `awaiting_selection`, `finalized` は上書きせず、別の `inspection_status` に検収結果を記録する。

## 再実行・競合・復旧

`.prbz/state.json` が検収の正本。各ファイルの相対パス、サイズ、mtime、ハッシュ、検証結果、理由と、
状態変更前後のイベントを1つのJSONへ原子的に保存する。metaにはコマ単位の参照と検収結果を反映する。
同じ状態の再走査ではログ・参照を追加しない。出力先の変更やwatch再起動後も同じ状態を復元する。
破損した保存状態は自動初期化せずエラーにする。復旧前に履歴を保全する。
OSロックで同じrootへの並行書き込みを防ぎ、プロセス終了時にロックは解除される。
stateを先に保存するため、その後のレポートやmetaへの書き込みが失敗しても次のscanで再作成できる。

inboxとコマフォルダに同名・同内容があっても、必要素材は1件として数える。
同名異内容や、検収済み素材の内容変更は競合として止める。更新版を自動採用しない。
目視で採用するファイルを選んだ後、rootからの相対パスで指定する。

```powershell
python tools/prbz_manager.py resolve --root "G:/マイドライブ/作品名/prbz依頼" --panel-id p001_03 --filename p001_03_prbz.png --use-path inbox/p001_03_prbz.png --output docs/prbz-gantt.md
```

採用には直前scanで安定・PNG検証済みであることが必要。候補が変更されていたら再scanする。
不採用ハッシュを記録するが、どの画像も削除・移動しない。新たな異内容が届いたら再度競合にする。
ファイル名自体が変わったDriveの競合コピーは不正な命名として警告するため、人が内容と名前を確認する。
同期クライアントが「完了」を通知する仕組みではなく、ローカルでの安定観測であることに留意する。

## GitHub進行表・Projectsアダプタ

`scan` / `watch` は `docs/prbz-gantt.md` と同名の `.json` を更新する。
表には作品、コマ、演出タイトル、到着/必要数、不足、状態、予定日、最終検知日時、エラーを表示する。
Mermaidガントには明示された開始日・期限だけを使う。GitHubで読むには生成した2ファイルを通常の手順でcommit/pushする。
scan/watchは自動push・外部公開を行わない。

Projects連携は `tools/prbz_projects.py` に分離した任意の外部コマンドアダプタ方式。
scanは最新スナップショットと冪等キーをstate内の送信待ち領域へ保存する。
GitHub固有の認証・フィールドID・API呼び出しはアダプタの責務。
標準のProjects v2実装と自動同期サービスは [自動連携手順](prbz-integration.md) を参照。

```powershell
python tools/prbz_manager.py sync-projects --root "G:/マイドライブ/作品名/prbz依頼" --adapter-command python path/to/your_projects_adapter.py
```

明示したコマンドにUTF-8 JSONを標準入力で渡す。契約は
`{"idempotency_key":"sha256...","version":2,"panels":[...]}`。
アダプタは `panel_id` でupsertし、同じキーの再送を重複適用せず、リモート反映が完了した時だけ終了コード0を返す。
60秒でタイムアウト。失敗時もローカル検収は保持し、次回 `sync-projects` で同じキーを再送する。
完了後の再実行では送らない。未送信中に検収結果が変わった場合は最新スナップショットへ置き換える。
認証は外部アダプタの環境変数等で管理し、manifestやソースJSONへキーを書かない。

## 台本からの抽出（別アダプタ）

```powershell
python tools/prbz_script_adapter.py --script examples/master.json --config examples/prbz-script-config.json --output build/prbz-manifest.json
python tools/prbz_manager.py prepare --manifest build/prbz-manifest.json --root "G:/マイドライブ/作品名/prbz依頼"
```

既存スキーマを読み取るだけで変更しない。人物定義のid/nameを照合し、色はconfigの `colors` で明示する。
コマIDはページ配列・コマ配列の順から `p001_01` 形式に対応させ、元IDは `source_ref` に保持する。
並べ替えた場合は対応が変わるため、既存の依頼に再適用する前に生成manifestを確認する。
在席人物は `visual.character` とcharacter layerから抽出し、台詞の話者は在席の根拠にしない。
画面内の人物が既存データで列挙されていない場合は、configの
`panels.p001_01.character_ids` 等で明示する。演出・日付・キャンバス等もコマ別に上書きできる。
未知人物、未登録色、空の在席人物、存在しないコマ上書きはエラー。

## 検証と範囲

```powershell
python tests/prbz_manager_test.py
npm test
npm run check
```

新規テストは一時フォルダとPillow生成の画像で動き、ネットワーク・GPU・planner・ComfyUIは不要。
Drive実同期、実端末からのアップロード、GitHub/Projects実書き込みは別途実機検証が必要。
単体スキャナはDrive API監視、SAM/OpenCV、候補選択UI、ComfyUI起動、インペイント、LLM画像審査を実行しない。
Projects通信・GitHub自動push・検収後のローカルComfyUI投入は、別サービスで明示的に有効化する。
