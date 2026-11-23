# Drive・GitHub・ComfyUIの自動連携

`tools/prbz_service.py` はGoogle Drive for desktop等のローカル同期フォルダを60秒ごとに読み、
検収、ComfyUIジョブの投入と追跡、GitHub Projects更新、進行表のcommit/pushを行う。
各機能は設定の `enabled` で個別に有効にする。通常の `prbz_manager.py scan/watch` は従来どおり検収専用。
正本JSON・Draftへの自動書き戻し、候補の自動選択は行わない。

## 設定と起動

Python 3.10以降、Pillow、Git、認証済みGitHub CLIを使用する。
`examples/prbz-integration.json` を `.manga/prbz-integration.json` 等へコピーし、
Driveのroot、キャラシートのパス、公開先を確認する。キーは記入しない。
GitHub認証はghの認証ストアまたはghが対応する環境変数で管理する。
Projectsには `project` スコープが必要。

```powershell
gh auth refresh -h github.com -s project
python tools/prbz_service.py --config .manga/prbz-integration.json --initialize-project
python tools/prbz_service.py --config .manga/prbz-integration.json --once
python tools/prbz_service.py --config .manga/prbz-integration.json
```

Windowsでバックグラウンド実行する場合は次を使う。ウィンドウは表示せず、PIDとログを `.manga` に保存する。

```powershell
pwsh -File tools/start-prbz-service.ps1
pwsh -File tools/start-prbz-service.ps1 -Stop
```

既存プロセスはPIDだけでなく実行スクリプト・設定ファイルを照合する。停止してもComfyUI上のジョブは削除せず、次の起動で追跡を再開する。
PC起動時の自動開始はOSのスタートアップ等へ別途登録する。起動ヘルパーはその設定を変更しない。

`--initialize-project` は専用Project「MangaGitFlow プリビズ」を既存タイトルで照合し、
なければ一つ作成して、実際に返されたID/URLを設定ファイルへ保存する。同名が複数ある場合は停止する。
既存の特定Projectを使う場合は `project_id` を明示する。
初期サンプル設定では全外部接続を無効にしている。確認した接続だけ `enabled: true` にする。

`.prbz/state.json` に検収・ジョブ・同期・再試行を保存する。
各チャネルの失敗は他チャネルの結果を巻き戻さず、60秒から最大1時間までの間隔で再試行する。
連続失敗は既定10回でそのチャネルを止める。原因を直したら次のコマンドで再試行枠をリセットできる。

```powershell
python tools/prbz_service.py --config .manga/prbz-integration.json --retry-failed --once
```

Driveマウントが一時的に見えなくなった場合、常駐モードは既存結果を保持したまま次のポーリングで再試行する。
`--once` は接続エラーがあれば終了コード1。素材の不足・形式不正は進行状態としてJSON/Markdownへ記録する。
二重起動はrootのOSロックで排他する。

## Driveの素材を移動せずに参照

`inbox/`、従来のコマ別フォルダに加え、root直下の正規名PNGも受け付ける。
ファイルを移動・改名・上書きしない。
Driveの同期クライアントが ` (1)` 等を付けたコピーは、そのままでは未登録色として警告する。
内容を確認した後、設定の `asset_aliases` で必要ファイル名への対応を明示できる。

```json
{
  "asset_aliases": {
    "p001_02_prbz_ハル_青 (1).png": "p001_02_prbz_ハル_青.png"
  }
}
```

この対応で許されるのは末尾のDriveコピー番号を除くことだけ。
コマ・人物・色を別のIDへ付け替えることはできない。
正規名とコピーが共存する場合も全候補のハッシュを照合し、同名異内容なら競合として止める。
通常CLIで同じ対応を使う場合は、この対応辞書だけのJSONを `--aliases` に渡す。

全体と人物別のサイズが異なる場合、単体スキャナはサイズ不一致として記録する。
サービスの [参照サイズ正規化](prbz-normalization.md) を有効にすると、原本を保持したまま縮小・余白追加した参照コピーを使える。
縦横比や構図が大きく違う場合は止める。元アプリでカメラ・キャンバスを固定する原則は維持する。
同期済み素材が更新された場合は、従来どおり内容差し替えの競合として人が採用を判断する。

## Projects更新

`tools/prbz_github.py` はGitHub Projects v2 GraphQL APIをgh経由で利用する。
作品の `work_id` とコマIDから管理マーカーを作り、既存Draft itemを検索して更新する。
作成応答が失われた場合も次回はリモートのマーカーを検索するので重複作成しない。
管理ブロックの外に書かれた人間のメモは保持する。重複マーカーや壊れた管理ブロックはエラー。

必要なカスタムフィールドは、型を確認して不足分だけ作る。

| フィールド | 型 | 内容 |
|---|---|---|
| PRBZ State | Text | 検収または生成状態 |
| PRBZ Arrived / PRBZ Required | Number | 到着数・必要数 |
| PRBZ Start / PRBZ Due | Date | 明示された開始日・期限 |
| PRBZ Detected | Text | 最終検知日時 |

未登録の日付は空欄にする。既存の標準Statusや他のフィールドは変更しない。
ProjectのRoadmap viewでPRBZ StartとPRBZ Dueを指定すれば予定を表示できる。
Markdownには同じ予定をMermaidガントで出す。

## 進行表の自動push

`tools/prbz_publish.py` は毎回一時checkoutで公開先の最新ブランチを取得し、
`docs/prbz-gantt.md` と `docs/prbz-gantt.json` の2ファイルだけをcommit/pushする。
部分cloneとsparse checkoutで、この2ファイル以外の画像等は取得しない。
作業中リポジトリのindex・未コミット変更は使わない。差分がなければcommitしない。
公開先は認証情報を含まないGitHub HTTPS URLと `feature/` ブランチに限定する。
force pushは使わず、競合したら次回に最新HEADからやり直す。
画像、キャラシート、ローカル設定、認証情報をこの処理で公開することはない。

## ComfyUI自動生成

自動生成先はloopbackのローカルComfyUIだけ。
検収状態が `ready_for_generation` のコマから人物ごとにジョブを作る。
入力画像・参照画像・固定タグ・演出情報・ワークフローをハッシュ化し、同じジョブを再生成しない。
`finalized` のコマは対象外。GPUへの新規投入は直列で、既定は1サイクル1件。

標準ワークフロー `workflows/prbz_character_local.api.json` はプリビズのCanny、
顔参照のIPAdapter、ローカル生成、SAMマスク出力を接続する。
QwenVLを取り除き、キャラシートから明示した固定タグで人物の見た目を渡す。
planner・LLM・有料APIノードは使わない。事前にローカルのノードとモデル名を照合し、
不足・実行失敗は報告する。mockへのフォールバックはない。

`characters` の `image` はキャラシートまたは顔画像。任意の `crop_box: [left,top,right,bottom]` を明示すると、
元のキャラシートを保持したまま顔条件用の画像をbuildへ作る。自動顔検出やLLM審査ではない。
`tags` は明示的な固定外見情報。ポーズ・構図はプリビズに従わせ、キャラシートのカメラから推測しない。

ComfyUIへ送信する前にUUIDと入力スナップショットを保存する。
応答が失われたらqueue/historyと照合し、同じジョブを再送しない。
照合できないジョブは `submission_unknown` で止め、サーバー上に残っていないか人が確認する。
実行失敗のジョブも自動で再生成しない。`--retry-failed` は外部チャネルの再接続用で、生成ジョブを再投入する操作ではない。

完成画像は `build/prbz-generated/.../<job hash>/` に保存する。
必須出力はRGBAのforegroundと別PNGのmask。同一サイズ・透明画像でないことを確認し、
入力ハッシュ・ワークフローハッシュ・prompt IDをprovenanceへ記録する。
foregroundのalphaとmaskの画素が一致し、maskが空でないことも確認する。
全人物が完成したら `awaiting_selection` で止まる。候補選択・finalizedへの移行・正本への採用は人が行う。

## 実機検証の判定

- Driveクラウド上のファイルID・サイズとPC側の素材を照合し、PNGを実デコードする。
- GitHubはpush後のcommitと、Project itemの読み戻しで確認する。
- ComfyUIは検証用rootで実ジョブを投入・追跡する。画像処理だけの疎通試験と、拡散生成の成功は区別する。
- スマホ/iPad固有の書き出し操作と画角固定は端末側で確認する。PCから未操作の端末を「検証済み」としない。
- サイズ不一致・競合が残るコマは実制作の生成試験を開始しない。

API契約の参照: [GitHub Projects GraphQL](https://docs.github.com/en/graphql/reference/projects)、
[GitHub CLI Projectsと必要スコープ](https://cli.github.com/manual/gh_project)。
