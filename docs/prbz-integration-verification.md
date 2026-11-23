# 自動連携の実装・検証記録

検証日: 2026-11-22（日本時間）。対象作品: 雨の日の相合い傘。

## 実装・変更ファイル

| ファイル | 変更 |
|---|---|
| `tools/prbz_manager.py` | root直下の従来素材、明示したDriveコピー名の参照、生成状態を含むレポート保存 |
| `tools/prbz_generation.py` | 検収済み素材からのComfyUI投入、UUIDの先行保存、queue/history追跡、二重投入防止、RGBA/mask/provenance検証 |
| `tools/prbz_github.py` | Projects v2の作成・照合、コマのupsert、カスタムフィールド同期、管理欄外のメモ保持 |
| `tools/prbz_publish.py` | 一時checkoutから進行表2ファイルだけをcommit/push。部分clone、sparse checkout、非force更新、プロセス全体のタイムアウト |
| `tools/prbz_service.py` | 60秒ポーリング、独立した再試行、状態復元、生成・Projects・pushの接続 |
| `tools/start-prbz-service.ps1` | Windowsで非表示の常駐起動、対象プロセス確認、二重起動防止、停止・再開 |
| `tools/prbz_live_smoke.py` | 拡散生成を使わない、実ComfyUI通信・出力保存の疎通試験 |
| `workflows/prbz_character_local.api.json` | QwenVLを除いたローカル生成ワークフロー。人物は固定タグと顔参照で条件付け |
| `examples/prbz-integration.json` | 認証情報を含まない設定例。外部接続は既定で無効 |
| `tests/prbz_integration_test.py` | 接続回帰16件 |
| `tests/prbz-manager.test.mjs` | 接続回帰をnpm testへ追加 |
| `docs/prbz-integration.md`, `docs/prbz-workflow.md` | 操作手順・契約・制限 |
| `docs/prbz-gantt.md`, `docs/prbz-gantt.json` | 実素材の検収結果 |

`master/script.json`、共有正本スキーマ、Draft、既存builder/server、既存生成ワークフローは変更していない。
ユーザーの他の未コミット変更は取り込まず保持した。

## 実施結果

| 検証 | 結果 |
|---|---|
| `npm test`（最終コード） | 146件成功、失敗・skipとも0 |
| 既存プリビズ回帰 | 27件成功（npm test内） |
| 新規接続回帰 | 16件成功（npm test内） |
| `npm run check` | 284 JavaScript/JSONファイルと正本3パックを確認、成功 |
| PowerShell構文 | 起動ヘルパーのパーサー検査成功 |
| Drive実同期 | クラウドの9ファイルとローカル同期先を照合し、実PNGを検収。追加したコマ別指示カード・状態フォルダのクラウド反映も確認 |
| Projects実書き込み | 非公開の専用Projectを作成し、リポジトリへ関連付け。3項目とPRBZフィールドを作成・更新・読み戻し |
| GitHub実push | PR #1のfeatureブランチに進行表2ファイルだけを反映。リモートcommitと内容を読み戻し |
| ComfyUIワークフロー事前検証 | エラー0、警告0、partner nodeなし、課金APIなし |
| 実ComfyUI疎通 | 検証用画像処理ジョブ1件を投入し、RGBA・mask・provenanceの保存とawaiting_selectionへの遷移を確認。拡散生成は実行していない |
| 常駐・復元 | 既存プロセスの二重起動を防止し、停止・再起動後も保存済み状態を復元。最後は常駐実行中 |

全体テストは同梱Pythonと、既存テストに必要な検証用PyYAMLを指定して実行した。
初回の公開検証ではリポジトリ全体のcloneがタイムアウトしたため、取得を進行表2ファイルに限定して成功を確認した。
途中の自動承認レビュー利用上限で未実行だった最終テスト・再起動確認も、継続指示後に同じ承認経路で実施できた。

## 稼働先

- [Driveの依頼フォルダ](https://drive.google.com/drive/folders/1TJnyedLDwLM7ZaZkSsrl1gNQGcGuveZY)
- [専用GitHub Project](https://github.com/users/yonayonatail-prog/projects/1)
- [GitHub上の進行表](https://github.com/yonayonatail-prog/manga_web_Gitflow/blob/feature/prbz-directive-gantt-20261121/docs/prbz-gantt.md)
- [進行表の公開commit](https://github.com/yonayonatail-prog/manga_web_Gitflow/commit/122ad60b371764ed2b2f7fe497b04a835cefcc93)

実行設定は `.manga/prbz-integration.json`、稼働PIDは `.manga/prbz-service-process.json`、
標準出力・エラーログは `.manga/prbz-service.stdout.log` / `.manga/prbz-service.stderr.log`。
正本の検収状態はDrive側 `.prbz/state.json` に保存する。
PC終了でサービスも終了する。OSログオン時の自動起動登録はしていない。

実装コードはローカルの変更として残している。今回GitHubへpushしたのは進行表2ファイルのみ。PRのマージはしていない。

## 初回検収で停止した素材（参照正規化で対応済み）

全3コマとも、必要素材は3/3枚到着し、PNGのデコードは成功したが、キャンバスサイズが一致していない。

| 素材 | 実サイズ |
|---|---|
| 全体PNG | 2461 × 4782 |
| 人物別PNG | 1863 × 3621 |

初回検収時はこのため `invalid_assets` として停止した。
その後の [参照サイズ正規化](prbz-normalization.md) で、原本を保持したまま512×768の参照コピーを作る方式を追加した。
原本の解像度違いだけを理由に再書き出しを要求せず、参照コピーの検収成功で生成を再開できる。
同じサイズであってもカメラ・構図の一致までは自動保証しない。
スマホ/iPad固有の書き出し操作はPCから操作しておらず、実端末UIの検証済みとは扱わない。

候補選択WebUIは `127.0.0.1` で起動する既存実装のまま。外出先や別端末への公開・認証機能は追加していない。
候補の自動選択、正本への自動採用、LLM画像審査、インペイントも対象外。

## 参照サイズ正規化の追加検証

`tools/prbz_normalize.py` と `tests/prbz_normalize_test.py` を追加し、スキャナ・サービス・生成入力・進行表・Projects表示を接続した。

- 原本9枚、合計24,464,477 bytesから、参照コピー9枚、合計1,466,714 bytesを作成。
- 全体・人物別とも395×768へ縮小し、512×768の共通キャンバスに中央配置。クロップと引き伸ばしなし。
- 変換前後の原本ハッシュはすべて一致。
- 端末による解像度差、EXIF表示方向、拡大禁止、共通配置枠、縦横比不一致、キャッシュ破損、古い検収結果の失効、生成への接続を回帰12件で検証。
- 全体 `npm test` は147件成功、失敗・skipとも0。`npm run check` も成功。
- サービスを正規化有効で再起動し、3コマの参照コピー検収成功とGitHub同期を確認。
- 最初のハルの実生成ジョブは `awaiting_selection` へ到達し、RGBA・mask・provenanceの検収も成功。残りのジョブは常駐サービスが順番に処理する。

原本のサイズ不一致は原本検収欄へ保持し、進行・生成は参照コピーの検収結果を使う。
構図の一致やキャラクターの見た目の品質まで自動保証するものではない。

追加ログ・プレビュー:

- `build/prbz-validation/npm-normalization-test.log`
- `build/prbz-validation/npm-normalization-check.log`
- `build/prbz-validation/mobile-normalization-preview.json`
- `build/prbz-validation/mobile-frames-normalized.jpg`

## ログ

- `build/prbz-validation/npm-integration-final-test.log`
- `build/prbz-validation/npm-integration-final-check.log`
- `build/prbz-validation/comfy-live-smoke.log`
- `build/prbz-validation/comfy-smoke/1e3b727b-e97a-4073-997d-e5e028b10736/result.json`
