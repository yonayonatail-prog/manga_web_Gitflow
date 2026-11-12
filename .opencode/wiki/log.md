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

## [2026-11-10] ingest | manga-character-sheet スキル（実生成まで通した記録）

黒ドレスキャラの元画像1枚から、Gemini Web UI を CDP で駆動して9パーツ（正面・左右側面・背面・表情4・小物）と合成シートを生成し、LoRA素材（NN.png + NN.txt）まで出力した。

- 2026-11 の Gemini UI 更新で、trusted クリックでは添付メニューが開かず、Enter 単体では送信されないことが判明（添付は合成ポインタイベント、送信は Enter + `text:'\r'`）。
- Gemini タブは1つなのでポート単位ロックを追加。`--id` は出力ディレクトリ名なのでキャラごとに分ける必要がある（並列実行で一度ファイルが混線した）。
- 新規ページ: `entities/manga-character-sheet-skill`

## [2026-11-10] update | manga-character-sheet をキャラ別 identity 対応に

元画像が黒ドレス女性ではなく「メガネ・カーキシャツの男性」だったため、`charsheet_gen.mjs` に `prompts/10-identity-<id>.txt` の自動優先を追加。カット側プロンプト（`3x-*.txt`）と白黒スタイルブロックから黒ドレス固有の文言を外し、identity 側に寄せた。詳細は `entities/manga-character-sheet`。

## [2026-11-10] update | 汎用固定＋キャラ固有の回し方をスキルに固定化

「毎回プロンプトを書き起こさない」運用を明文化した。`references/generic_prompts.md`（§1 構図／§2 画風／§3-4 アングル・表情）を固定とし、キャラ固有ブロック（§5・4観点）だけを `prompts/10-identity-<id>.txt` に置いて、元画像と一緒に agent-browser 用 Chrome（CDP 9222）の Gemini タブへ流す。

- `SKILL.md` に標準手順・identity 一覧（`blackdress` / `vest-man` / `olive-shirt` / `generic`）・手動チャット用 `docs/prompts/traits-*.md` との対応を追記。
- `charsheet_gen.mjs` に `--exclude` を追加（例 `--exclude 06-scissors`）。合成シートは添付が無いパーツを要求せず、残ったパーツだけで作る（`90-compose-sheet.txt` も汎用化）。
- `10-identity-vest-man.txt` を「白シャツ＋ベスト＋縦ピンストライプ男性／ジャケット無し・袖まくり・書類は持たせない」で更新。

## [2026-11-10] fix | charsheet_gen: フェンス混入と空添付で送信が通らない問題

`vest-man` の初回実行が2回連続 `send did not register` で失敗。原因は2つで、いずれもランナー側のバグだった。

1. `prompts/*.txt` は人間用に ```` ``` ```` で囲んであるため、そのまま Gemini に送られていた → `read()` で先頭・末尾のフェンス行を落とす。
2. `--source` の相対パスを `DOM.setFileInputFiles` に渡していた。CDP はパスを **Chrome 側の CWD** で解決するのでアップロードが成立せず、空の添付チップだけが残る。Gemini はその状態だと送信ボタンを enabled のまま無反応にする → `SOURCE` を `path.resolve()`。

あわせて送信確認の待ちを最大40秒＋遅延検出に延長。修正後は正面→左右→背面→表情3種が 1カット10〜30秒で通った。詳細は `entities/manga-character-sheet` の落とし穴。

## [2026-11-10] run | vest-man のキャラシート一式を生成

`build/characters/vest-man/` に `01-front` / `02-left` / `03-right` / `04-back` / `05a-expr-blank` / `05b-expr-smile` / `05d-expr-glare` / `sheet` を生成（すべて `--style mono`）。大バサミ（`06-scissors`）と高笑い（`05c-expr-laugh`）は、小物を持たない・常に口を閉じるキャラ設定と矛盾するため除外。シートは残り7パーツから合成。

## [2026-11-10] fix | シート合成の既定を Python（`compose_sheet.py`）へ

`tools/compose_sheet.py` が追加されていたのを見落として、`--only sheet`（Gemini に7枚を描き直させる合成）で `sheet.jpg` を作ってしまった。描き直しは顔・衣装・線の太さがカット間でズレるので、**既定は Pillow の決定的レイアウト**（`sheet_py.png`）に変更。

- `compose_sheet.py`：パーツを白背景からトリム → 高さ基準で縮尺 → 全身段と表情段に整列。無いカットは自動でスキップ。`--labels` で cut id を後乗せ。
- `SKILL.md` の設計方針に「シート合成は Python（決定的）」を追加し、`sheet` カットは任意（比較用）と明記。出力契約に `sheet_py.png` を追加。
- vest-man は `compose_sheet.py --full-height 1500 --expr-height 560` で 1637×2204 の `sheet_py.png` を生成。
- ユーザー判断により `sheet.jpg`（Gemini 合成）は削除し、**`sheet_py.png` を正**とした。`.state.json` からも `sheet` の成功記録を外した（再生成待ちに見えないように）。


## [2026-11-10] ingest | 添付画像から元画像を復元する

発注の `元画像: <>` が空で、`--source` に渡す実ファイルが見つからなかった。`~/.local/share/opencode/opencode.db` の `session_message`（`type='user'`）の `data.files[0].data` に **base64 JPEG 本体**が入っていたので、それを `build/characters/shopkeeper/source.jpg`（1493x2000 / 915,656B）として復元した。`%TEMP%\opencode\attach_0.jpg` は並行セッションが上書きするため使えない。`describe_image` は Ollama の vision モデル未導入で 404 になるので、同一性の確認は WinRT `Windows.Media.Ocr`（古書 / 100円均一 の一致）で行った。→ [[concepts/charsheet-source-recovery]]

## [2026-11-10] run | shopkeeper のキャラシート（三面図）

`prompts/10-identity-shopkeeper.txt` をユーザー提示の4観点（抽出対象・顔髪・服装構造・背面補完・紙コップ除外）で更新。`--id shopkeeper --style mono --exclude 06-scissors` で `01-front` / `02-left` / `03-right` / `04-back` を発注。Gemini タブは `maou`（pid 38188）と `old-woman`（pid 1648）が使用中だったため `--wait 3600` で待機。

## [2026-11-10] update | old-woman identity をキャラシート用に整備

添付画像（商店街で買い物袋を提げて歩く白髪のおばあちゃん）から `old-woman` を回すため、CLI 用 `prompts/10-identity-old-woman.txt` を手動チャット用 `docs/prompts/traits_old_woman.md` と同じ文言に同期（薄手のジャケット風・小さな丸ボタン・耳が隠れる程度の長さ）。元画像の実体がディスクに無かったため、OpenCode の `session_message` に base64 で入っている添付を取り出して `build/characters/old-woman/source.jpg` に保存した（1493x2000）。

- `SKILL.md` の「追加済み identity」表に `maou` / `shopkeeper` / `old-woman` / `nao` を追記
- `--retries` が宣言だけで未使用だったので、失敗カットをページごと開き直して巻き直す実装に接続
- 送信成功の判定に `<user-query>` の増加を追加（composer の残量だけでは誤検知/見逃しが出る）

## [2026-11-10] lint | 重複ページ `manga-character-sheet` を1本に統合

`entities/manga-character-sheet` と `entities/manga-character-sheet-skill` が同じスキルの別ページとして並立し、後者には「送信は Enter で通る（trusted クリックは無視される）」という実装と食い違う記述が残っていた。identity 台帳（8キャラ）・カット表・Gemini UI 自動化の現状表・限界を1ページに統合し、`-skill` 側は削除。`index.md` も1行に整理した。

## [2026-11-10] run | shopkeeper のキャラシート完成（sheet_py.png）

三面図4枚（`01-front` / `02-left` / `03-right` / `04-back`）＋表情4種（`05a`–`05d`）を `--style mono --exclude 06-scissors` で生成し、`compose_sheet.py --labels` で `sheet_py.png`（3265x2256）に合成。1カットあたり実測 30〜60 秒（プロンプト投入→生成→保存）。`01-front` だけ初回 `send did not register` で落ち、`--only 01-front` 再実行で成功（新規チャット直後の1枚目で出やすい）。並行して `maou` / `old-woman` が同じポートを回していたため、毎回 `--wait 3600` でロック待ちが発生した。`04-back` は左右端まで内容が接触（ink_ratio 15.2%・x≈706 にほぼ全高の縦線）で要目視確認。

## [2026-11-10] run | old-woman のキャラシート一式を生成

`--id old-woman --style mono --exclude 06-scissors` で `build/characters/old-woman/` に `01-front` / `02-left` / `03-right` / `04-back` / `05a-expr-blank` / `05b-expr-smile` を生成し、`compose_sheet.py --labels` で `sheet_py.png`（2486x2256 / 4全身＋2表情）を合成した。

- 表情は `05b`（穏やかな微笑み）と `05a`（無表情）のみ。`05c`（狂気的な高笑い）と `05d`（冷たい睨み）は「温厚で優しい70代」という identity と矛盾するので除外
- 初回の `04-back` は胴体の黒ベタ率が 24.0%（正面は 5.3%）で衣装トーンが破綻 → `--force --only 04-back` で再生成し 4.6% に収束
- 同日 18:13 以降 `send did not register` が多発していたが、原因は**添付アップロード中は送信ボタンが disabled** で Enter / クリックが無反応になること。送信前に enabled を待つ実装に変えたところ、old-woman の6カットは全て一発で送信できた（修正は [[entities/manga-character-sheet]] の自動化表に反映）
- `.state.json` が並行実行で巻き戻る（状態をロック取得前に読んでいた）のも直した: ロック取得後にディスクの状態を読み直してマージする

## [2026-11-10] run | maou（段ボール剣のちび魔王）のキャラシート一式を生成

発注の `元画像: <>` が空だったため、チャット添付（1493x2000）を `opencode.db` の `session_message.files[0]` から復元し、`examples/kurorekishi/p003_01.jpg` 候補と相関で突き合わせて確定（相関 0.999、隣ページ 0.06）→ `build/characters/maou/source.jpg`。手順は [[concepts/charsheet-source-recovery]]。

- `--id maou --style mono --exclude 06-scissors` で `01-front` / `02-left` / `03-right` / `04-back` を生成。初回は 2カットが `send did not register`（送信ボタン disabled が原因、ランナー側で修正済み）、単発 `--only` で復旧
- 第2段階で表情 `05a`–`05d`（参照は source + 確定 front の2枚）
- 正面だけは 3 回生成しても「右手が剣の柄に添う」絵が返り、identity を肯定形（「手と柄の間には空間がある」）に書き換えても解消せず。ユーザー判断で**採用**とし、`10-identity-maou.txt` と `docs/prompts/traits_maou.md` には次回用の肯定形の指針を残した
- `compose_sheet.py --full-height 1500 --expr-height 560` で `sheet_py.png`（4265x2204 / 6全身＋4表情）、`make_dataset.py --trigger maou` で `dataset/` 10件

## [2026-11-10] update | 斜め3/4ビュー（07/08）をカット表に追加

LoRA 素材の枚数不足（9枚）を補うため、`front_quarter` / `back_quarter` を標準カットに昇格。

- `prompts/37-front-quarter.txt`（斜め前45度・手ぶら）と `38-back-quarter.txt`（斜め後ろ135度）を追加。カット側はキャラ非依存の文言
- `manifest.json` に `07-front-quarter`（refs: source + front）と `08-back-quarter`（refs: source + back）を追加。`role: "quarter"`、`stage: 2`
- `compose_sheet.py` の `full_roles` に `"quarter"` を追加（`["front","left","right","back","quarter","prop"]`）。**配列に入れ忘れた role はシートから黙って消える**ので、カット追加は manifest ＋ prompts ＋ `full_roles` の3点セットで行う
- maou は `07` / `08` とも一発で成功（2枚目の参照を front / back にしたことで側面の整合が取れた）

## [2026-11-10] lint | entity ページの重複解消と相互リンク

`entities/manga-character-sheet-skill.md` と `entities/manga-character-sheet.md` が同じスキルを二重に説明していた。並行セッションが先に `-skill` 側と `index.md` の該当行を整理していたので、こちらは**正となる 1 ページ**に内容を統合した（「ブラウザ自動化の要点」「キャプション方針」「既知の限界」「カット構成」「実行記録」節を集約し、`concepts/charsheet-source-recovery` と双方向リンク）。あわせて `describe_image` が使えない環境での目視判定方針（最終判定は人間、`browser.preview` で出す）を既知の限界に追記。

## [2026-11-10] fix | cp932 出力で skills-pipeline の2テストが落ちていた

`npm test` が 46/48。落ちていたのは `tests/skills-pipeline.test.mjs` の2件で、`[PATTERN ERROR] cp932 codec can't encode character '\xb7'` を出して exit 2 していた。

- **原因**: `skills/manga-novel-to-script/scripts/script_tools.py` の `suggest-patterns` が `·`（U+00B7）を print するが、Windows の stdout は cp932。`UnicodeEncodeError` は **`ValueError` の派生**なので `except ValueError` に吸われ、「パターン定義のエラー」に見える形で exit 2 になっていた
- **修正**: `main()` 冒頭で `sys.stdout` / `sys.stderr` を `reconfigure(encoding='utf-8', errors='replace')`（`skills/manga-name/scripts/validate_name.py` と同じ既存パターン）
- 修正後 `node --test tests/skills-pipeline.test.mjs` は 3/3、`npm test` は **48/48 pass**（`npm run check` も通過）

## [2026-11-10] decision | 表情差分の指示は identity（キャラ固有）側に置く

汎用カット `35a`–`35d` の4種（無表情／微笑／哄笑／睨み）をそのまま流すとキャラ性と噛み合わず、毎回 `--exclude` で削る運用になっていた（`old-woman` の 05c/05d、`vest-man` の 05c）。ユーザー判断により、**表情の振り付けはキャラ固有ブロックに含める**方針へ変更。`10-identity-<id>.txt` に表情差分ブロック（4種の割り当て・口の開き・眉・目の力み・汗など）を書き、カット側の汎用文言は据え置く。

- 記録先: `entities/manga-character-sheet` の「表情差分の指示も identity に含める（2026-11 決定）」
- `char sheet` の identity 台帳に `nao` を追記（台帳が maou までしか載っていなかった）
- 以後のキャラはまず identity に表情設計を書いてから第2段階に進む。`--exclude` は「その表情を出さない」最終手段に降格

## [2026-11-10] run | nao（スーツジャケットの青年）のキャラシート完成

発注に元画像パスが無かったため `opencode.db` の `session_message.files[0]` から復元（1493×2000）→ `build/characters/nao/source.jpg`。`--id nao --style mono --exclude 06-scissors` で 6全身（`01`–`04`, `07`, `08`）＋表情5枚（`05a`–`05e`）を生成し、`compose_sheet.py --labels` で `sheet_py.png` 3018×2256 を合成した。

- `prompts/35e-expr-dazed.txt` と manifest の `05e-expr-dazed` を新設（呆然・ポカン。正面〜斜め前のバストアップ、汗マーク・効果線なし）
- `10-identity-nao.txt` と `docs/prompts/traits_nao.md` に【表情差分の演じ方】（無表情／微笑／笑い／睨み／呆然）を追加
- 第2段階の7カットが全滅した原因は**別セッションの `--id numata` との 9222 奪い合い**。ロックの pid から `Get-CimInstance` で正体を確認し、`--wait 3600` で待ち直して解決
- `05d-expr-glare` は4回連続で送信が通らず、最後に 2:3 の全身で返ってきたため、元を `.archive/` に残して頭〜胸で正方形トリミングして 1:1 契約に合わせた
- ダウンロード失敗（`download missed` → `ERR:Failed to fetch`）は Chrome 側のダウンロード自体の失敗で、`chrome://downloads` に「失敗 - ダウンロード エラー」が並ぶ。時間をおいた `--force` で通る

## [2026-11-10] run | 沼田英雄（numata）のキャラシート（部分完成）

発注の参照画像がチャット添付のみだったため、`opencode.db` の `session_message.files[0].data`（生 base64・376x667）から `build/characters/numata/source.jpg` を復元。`--id numata --style mono --exclude 06-scissors` で三面図＋表情差分を生成し、`sheet_py.png`（1657x2204、3全身＋3表情）まで合成した。**03-right / 05a / 05c は未完**。

- 新規: `prompts/overrides/numata/05a..05e.txt`（カット単位の上書き）と `charsheet_gen.mjs` の `cutFileFor()`。identity は全カット共通のまま、沼田専用の5表情（skeptical/smirk/lecturing/disgust/surprise）だけを差し替える
- 修正1: 完了判定に「`model-response` 数 > 送信前の数」を追加。`Page.navigate` では前の会話が残り、直前カットの画像を新規生成と誤認していた（05a が 04-back と MD5 一致になった原因）
- 修正2: `DL_BTN` を「最後の `model-response` 内」にスコープ。全体検索だと古い応答のダウンロードボタンを押していた
- 修正3: 送信成立の late 待ちを 20秒→120秒へ。trusted click 後に 60〜120秒遅れて成立するケースがあり、その間 `send did not register` で失敗扱いになっていた
- 取りこぼし救済: タブに残る最後の `model-response > img`（`blob:`）を `fetch`→dataURL で保存する `salvage_tab_image.mjs` を用意。05d / 05e はこれで回収（1024x1024）
- 学び: 9222 の取り合いは nao 側でも同時多発していた（同じ日の nao 記録と一致）。`--wait 3600` で待たれていると協調ロックは機能しない。単独実行の時間帯を作るのが確実

## [2026-11-11] run | 沼田英雄（numata）キャラシート完成

日付が変わり Gemini の画像クォータが回復したため、未取得だった `03-right` / `05a` / `05c` と、女の子が混ざっていた `05e` を再生成。4全身＋表情5種が揃い、`sheet_py.png` 2834x2204 を合成した。

- `05e` は3回目でようやく 2048x2048。1〜2回目は 1600x2656 / 1312x3200 の縦長で、アスペクト比はプロンプトでは保証されないと判明
- 追加: `tools/check_parts.py`（同一 role の相関＋アスペクト検査）。女の子の混入（相関 0.07）も縦長（0.60）も自動で SUSPECT になる
- 誤混入の原因は前日の `blob:` 救済が別チャットの画像を掴んだこと。救済時は必ず `check_parts.py` に通す
