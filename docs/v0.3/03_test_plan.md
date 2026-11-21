# MangaGitFlow v0.3 設計差分 ③ モックテスト計画・PoC受け入れ条件

状態：確定仕様（未実装・設計承認済） / 関連：[① スキーマ差分](01_schema_diff.md) / [② パイプライン仕様](02_pipeline_spec.md)

---

## 0. 前提（AGENTS.md）

- モックテストは **GPU、プランナー、ComfyUI、ネットワークのどれも使わずに**通ること。テスト内で `socket.socket` と `urllib.request.urlopen` を例外発生モックに差し替え、**ネットワーク完全遮断**を保証する。
- `npm test` と `npm run check` に加え、Pythonパイプラインテスト（`tests/pipeline_test.py` 等）をすべてパスすること。
- 実モードの検証では、ノードやモデルが足りないこと、ジョブが失敗したことを**明示的に報告**する（mock や 2.5D へのサイレントフォールバックは厳禁）。

---

## 1. スキーマ・validator（`tests/scene-schema.test.mjs`）

| ID | 内容 | 期待結果 |
|---|---|---|
| S-01 | `master/script.json` と `examples/*/master.json` 全件をv1.1 validatorにかける | すべて合格（後方互換） |
| S-02 | **ハッシュの正解値テスト**：既存フィクスチャ全コマ・全ステージの `hashes_for` の値を**実装前に事前記録**し、v0.3実装後と比較 | **完全一致（1ビットも変わらない）** |
| S-03 | v0.3機能（scene3d, no_figures, clip, trim, bleed等）使用かつ `schema_version: "1.0"` | V-01のエラー（拒否） |
| S-04 | scene3d に `file`, `prompt`, `composite:true` のいずれかが存在 | スキーマ検証エラー |
| S-05 | `asset_id` 不在、`scene_rev` 不在、または `active_rev` が `revisions` にない | V-03またはV-04のエラー |
| S-06 | `revisions[].scene_rev` が重複または減少している | V-02のエラー |
| S-07 | クォータニオンが単位長でない、または `w < 0` | V-05のエラー |
| S-08 | `generator.params` に `api_key` 等の秘密情報が含まれる | V-07のエラー（拒否） |
| S-09 | `no_figures: true` で `visual` / `segment` / `asset` が残留 | 合格（将来の復帰のため保持許容） |
| S-10 | `no_figures: true` で `character` レイヤーが存在 | V-08のエラー |
| S-11 | `page.trim` がないのに `panel.bleed` が存在、または外周非隣接辺に `bleed` | V-09のエラー |
| S-12 | 背景レイヤーに `clip: "page"` または `clip: "bleed"` | V-10のエラー |
| S-13 | `screen_text` のIDが `dialogue`/`sfx` と重複、または非scene3dで `anchor:scene` | V-11のエラー |
| S-14 | **JSON Schemaと `validateMaster` の判定一致**：合格例・不合格例の全件で判定一致 | 全件完全一致 |
| S-15 | **旧validator（v1.0）との互換性**：旧validatorに1.1文書を入力 | **明示的エラー**で拒否（サイレント無視なし） |

---

## 2. カメラ計算・正規化（`tests/scene-camera.test.mjs`, `tests/scene_camera_test.py`）

| ID | 内容 | 期待結果 |
|---|---|---|
| C-01 | 6種類のフィクスチャカメラでビュー行列・プロジェクション行列をJSとPythonで相互検証 | 要素ごとの差が 1e-9 以下 |
| C-02 | ホームカメラで点 (0, 0, −1) を投影 | 画像中心（±1e-6px） |
| C-03 | 点 (0, tan(fov_y/2), −1) を投影 | 画像上端 y = 0 |
| C-04 | +X右、+Y上、−Z向き（右手系・OpenGL準拠） | 規定どおり |
| C-05 | 正規化（ノルム、w≥0、小数6桁丸め）の冪等性検証 | 2回適用しても結果不変。保存→読込→保存でハッシュ完全一致 |
| C-06 | YXZオイラー角 ⇔ クォータニオンの相互変換（Studio UI用） | 誤差 1e-6度以下 |
| C-07 | 軌道視点生成（中心(0,0,−1)、半径1、ヨー±30°） | 定義通り生成 |
| C-08 | `aspect_bucket` 境界（1.004, 1.005, 1.006）の丸め規則 | 偶数丸め規則を固定して検査 |
| C-09 | **Revision正規化条件の不変性**：同一Revisionで複数回読み込み・撮影 | 記録された `norm_matrix` とスケールが一切変動しない |

---

## 3. パイプライン・回帰テスト（mockモード）（`tests/pipeline_scene_test.py`）

すべて**ネットワーク完全遮断・GPUなし**で実行。ビルドイベントログ（`events.jsonl`）を解析して判定。

| ID | 操作 | 期待結果 |
|---|---|---|
| P-01 | フィクスチャをmockで初回フルビルド | 成功。scene系出力の `adapter == 'mock'`。ネットワークアクセス0回 |
| P-02 | コマAのカメラのみ変更 | Aの `bg_shot, bg_style, background, render` のみ `built`。共有コマB・Cは `unchanged`。人物系はすべて `unchanged` |
| P-03 | Aの `style.seed` のみ変更 | `bg_shot` は `unchanged`。`bg_style` 以降のみ `built` |
| P-04 | `transform.z` や `clip` の変更 | `layout, render` のみ `built`。`raw, bg_shot, bg_style` はイベント0件 |
| P-05 | 台詞文言の変更 | `text, render` のみ `built` |
| P-06 | コマ割り変更（`aspect_bucket` 変化なし / 変化あり） | 前者は `layout, render` のみ。後者は `bg_shot` 以降も再実行 |
| P-07 | ロック済みアセットの元画像ファイルを差し替え | 状態 `drift`。`scene_gen` は実行されず、コマも再ビルドされない |
| P-08 | 正本の `source_image.sha256` や `generator.params` を変更（ロック済み） | 状態 `stale`。理由が記録され、`scene_gen` は実行されない |
| P-09 | `--regenerate-scene` を明示実行 | 候補（candidates）作成。**正本のバイト列・ハッシュは実行前後で完全一致** |
| P-10 | Studio承認をシミュレート（scene_rev追記＋`active_rev`更新） | 旧Revision固定コマは `unchanged`。新Revisionにrepinしたコマのみ背景系が再ビルド |
| P-11 | ロックなしアセットを stale にしてビルド | 候補が自動生成されるが、**正本は不変（自動採用されない）** |
| P-12 | 固定されたRevisionの `.ply` を削除（キャッシュ残存／削除） | キャッシュがあれば成功。キャッシュもなければ `missing` で明示失敗（再生成による穴埋めは行わない） |
| P-13 | `no_figures: true` のコマ | `visual/raw/line/segment` が `skipped_no_figures`。プランナー・ComfyUI人物生成呼び出し0回 |
| P-14 | `background.scene.lock` の設定 | `bg_shot/bg_style` が `skipped_locked`。ロックファイル使用 |
| P-15 | 実モードでノードやモデルが不足（スタブ再現） | `probe()` が不足一覧を報告して明示失敗。mockやdepth25d成果物は生成されない |
| P-16 | runpod設定で環境変数未設定 | 明示的エラーで停止（送信なし） |
| P-17 | runpod設定でダミーキー設定 | 正本、manifest、ジョブJSON、ログにキー文字列が一切露出しない |
| P-18 | `bg_style` ワークフローに有料APIノード混入 | 既存の有料ノード排除ロジックにより拒否 |
| P-19 | 空状態からのmockビルドを2回実行 | `bg_shot` のPNGバイト列およびハッシュが完全一致（決定論的再現性） |
| P-20 | **依存グラフ一致検証**：Pythonの `deps_for` とJSの写しを全フィクスチャで比較 | 完全一致 |
| P-21 | 来歴完全性：`scene_gen/bg_shot/bg_style` | 必須来歴項目が100%記録されていること |
| P-22 | Studio Revision復元の安全性 | 参照中Revisionが削除されないことをGC検証 |
| P-23 | 既存API互換性 | `/api/plan` に新ステータスが混ざっても正常処理 |
| **P-24** | **【確定重要】既存 background の transform 回帰テスト** | **既存背景（comfy/image）で `background.transform` のみ変更した際、ComfyUIジョブが呼ばれず `layout, render` のみ再実行されることを確認。既存生成キャッシュとの互換性を実証** |
| **P-25** | **【確定重要】ログ検証テスト** | **ステージ実行（`built`）、キャッシュヒット（`cached`）、スキップ（`skipped_*`）、失敗理由が `events.jsonl` に正確に記録されることを検証** |

---

## 4. 合成・レンダラー・タチキリ・ぶち抜き（`tests/page-compositing.test.mjs`）

| ID | 内容 | 期待結果 |
|---|---|---|
| R-01 | `clip: panel` のレイヤー | コマ枠多角形外を厳格にクリップ |
| R-02 | **ぶち抜きレイヤーの合成順序** | `clip: page` または `bleed` のレイヤーが全コマ枠線より手前に描画され、`(transform.z 昇順, 読順)` で正確に合成される |
| R-03 | **読順・分割ツリーの不変性** | `z` や `clip` を変更しても、書き出される読順（コマ順、台詞順）および `composition.tree` が一切変わらない |
| R-04 | **タチキリ余白0維持テスト** | `page.trim` がない場合、コマ多角形データおよび描画結果が既存と**バイト単位で完全一致** |
| R-05 | タチキリ指定（`panel.bleed: ["top", "right"]`） | 指定された2辺のみが「仕上がり線＋`bleed_mm`」まで拡張される |
| R-06 | scene基準の `screen_text` | カメラ投影位置と文字矩形が一致（±0.5px） |
| R-07 | scene3dコマの描画 | レンダラーが `stages.background.file` を使用 |
| R-08 | 無人コマの合成 | `panelLayers()` が `character_primary` を補完しない |

---

## 5. VLレビューA（Skill契約）

| ID | 内容 | 期待結果 |
|---|---|---|
| V-01 | **意図的なはみ出し伝達** | `clip !== 'panel'` のレイヤー情報が補助情報に渡され、VLが「コマ枠はみ出し」をエラー判定しない |
| V-02 | VLからの危険な修正提案 | カメラや `scene_rev` の変更が含まれる場合、安全な自動修正として適用されずリテイク推奨扱いになる |
| V-03 | 安全な修正提案 | `layers[].transform.z` のみの修正は安全に適用され、`layout, render` のみ再ビルドされる |

---

## 6. PoC受け入れ条件（実モード）

### Gate 0：実行可否判定

| ID | 条件 | 合格基準 | 不合格のとき |
|---|---|---|---|
| G0-1 | ライセンス | InfiniSplat PRL v1.0 の利用条件を確認・記録 | 不適合時は別生成器を検討 |
| G0-2 | ローカル RTX 5060 Ti 8GB | 512px入力1枚でVRAM溢れせず15分以内に完走 | RunPod 24GB級へ移行判定（2.5D代替は禁止） |
| G0-3 | Windows / ComfyUI動作 | 専用venv CLIまたはカスタムノードでローカル動作 | RunPod一本化判断 |
| **G0-4** | **3DGSレンダラー選定** | **ヘッドレスChromium（WebGL）とCUDA版（gsplat）を比較し、A-5条件を満たす方式を選定。カメラ行列・投影・画角・アスペクト比・画像サイズを記録** | **A-5一致条件を満たさない方式は本番採用しない** |

### A. 3D背景（A-1 〜 A-6）
- **A-1**: 生成・保存・再読込（ハッシュ完全一致）
- **A-2**: 3視点撮影（ホーム視点、軌道視点 ヨー±30°）
- **A-3**: 空間整合性（目印アノテーション8点の一貫性保持、投影誤差1.5%以下、穴抜け率5%以下）
- **A-4**: カメラFIX再現性（保存→読込→撮影でカメラ完全一致、PSNR 45dB以上）
- **A-5（合格必須判定条件）**:
  1. 幾何誤差：長辺1024pxあたり 1px以下
  2. 画像一致：SSIM 0.95以上、エッジF値 0.90以上
  3. 再現性：同一環境での再撮影PSNR 45dB以上
- **A-6**: i2i後の構造保持（エッジF値0.60以上、位置ずれ1.5%以下、文字描き込み0）

### B. 制作パイプライン検収（B-1 〜 B-7）
- **B-1**: 正本保存の完全性（Studioコミット・復元で全属性保持）
- **B-2**: ぶち抜きの共存合成（コマ枠またぎレイヤーの正確な描画順）
- **B-3**: 変更コマのみの最小再ビルド（ComfyUIジョブ送信回数の適正性）
- **B-4**: **ロックの保護（既存人物、scene asset、scene.lock のハッシュ完全不変）**
- **B-5**: VLレビューAによる5ページ以上レビュー（意図的ぶち抜きの誤指摘0件）
- **B-6**: **来歴の網羅（生成時間、VRAMピーク、SHA256、カメラ行列、ジョブID等の100%記録）**
- **B-7**: **正直な失敗報告（モデル不足時にサイレントフォールバックせず明示失敗）**
