---
title: manga-character-sheet スキル
tags: [skill, gemini, character-sheet, lora, cdp, monochrome]
sourceRefs:
  - skills/manga-character-sheet/SKILL.md
  - skills/manga-character-sheet/prompts/manifest.json
  - skills/manga-character-sheet/tools/charsheet_gen.mjs
  - skills/manga-character-sheet/tools/compose_sheet.py
  - skills/manga-character-sheet/tools/make_dataset.py
  - docs/prompts/traits_maou.md
lastReviewed: 2026-11-10
---

# manga-character-sheet スキル

元画像1枚 → アングル別・表情別のパーツ画像を **Gemini Web のチャットで1枚ずつ**生成 → シート合成 → 白黒漫画キャラLoRAの学習素材、までを担うスキル。APIキーは使わず、Google ログイン済み Chrome を CDP（既定 `9222`）で操作する。`skills/manga-gemini-generate` と同じ系統。

## 構成

| 要素 | 役割 |
|---|---|
| `prompts/10-identity.txt` | 既定の同一人物設定（黒ドレス＋大バサミの女性）。**キャプションには流さない** |
| `prompts/10-identity-<id>.txt` | キャラ別 identity。あれば `--id` に応じて `10-identity.txt` より優先される |
| `prompts/20-style-mono.txt` / `21-style-color.txt` | 画風ブロック（②-B 白黒漫画 / ②-A 元画像テイスト） |
| `prompts/3x-*.txt` | カットごとの生成内容（正面・左右・背面・表情4種・小物持ち）。**キャラ非依存**に保つ |
| `prompts/overrides/<id>/<cut-id>.txt` | 2026-11 追加。そのキャラの**そのカットだけ**カット本文を差し替える（無ければ共有 `3x-*.txt`） |
| `prompts/90-compose-sheet.txt` | Gemini にパーツを1枚へ描き直させる合成（任意・比較用） |
| `tools/compose_sheet.py` | **既定の合成**。Pillow で縮尺・整列するだけ（再描画なし） |
| `prompts/manifest.json` | カット表（id・参照・アスペクト比・LoRAキャプション）。プロンプト本文は持たない |
| `tools/charsheet_gen.mjs` | CDP ドライバ。キュー処理・添付・送信・DL・再開 |
| `tools/make_dataset.py` | パーツ → `NN.png` + `NN.txt` の学習セット化 |
| `tools/probe.mjs` | タブ状態の確認（editor数・running・ボタン） |
| `tools/check_parts.py` | 2026-11 追加。同一 `role` のパーツ同士を相関比較し、**別キャラが混ざった1枚**を検出する |

## キャラ別 identity（2026-11 追加）

`charsheet_gen.mjs` は `prompts/10-identity-<id>.txt` があればそれを identity に使い、無ければ `manifest.identity`（=`10-identity.txt`）に落ちる。カット側（`3x-*.txt`）はキャラ非依存の文言に揃えてあるので、別キャラは identity ファイルを足すだけで回せる。

- 既知の identity: `10-identity.txt`（黒ドレス女性）/ `10-identity-vest-man.txt`（白シャツ＋ベスト＋縦ピンストライプの男性）/ `10-identity-olive-shirt.txt`（メガネ・カーキシャツの男性）/ `10-identity-maou.txt`（段ボール剣のちび魔王）/ `10-identity-nao.txt`（スーツジャケット＋ノーネクタイ白シャツの青年）/ `10-identity-numata.txt`（黒タートルネックの中年男性）/ `10-identity-aya.txt`（BackToSHIBUYA アヤ：アッシュウルフメッシュ・褐色肌・ターコイズアクセ・白キャミ＋ロールアップデニムの女性）/ `10-identity-shopkeeper.txt` / `10-identity-old-woman.txt` / `10-identity-generic.txt`（完全汎用）
- `06-scissors` だけはキャラ固有の小物なので、`--exclude 06-scissors` で外す（合成シートは残っているパーツだけで作られる）。
- 出力は `build/characters/<id>/`。`<id>` は衣装や特徴ベースの短い名前（例 `blackdress`, `vest-man`, `maou`）。
- 手動チャット用の同内容は `docs/prompts/traits_<id>.md`。**片方を直したらもう片方も揃える**。

### 表情差分の指示も identity に含める（2026-11 決定）

汎用カット `35a`–`35d` は「無表情／軽い微笑み／哄笑／睨み」で固定だが、この4種をそのまま使うとキャラ性と噛み合わないことが多い（温厚な老人に哄笑、誠実な青年に冷たい睨み）。**どの表情を4種にするか・その表情の作り方（口の開き、眉の寄せ、目の力み、出汗の有無）はキャラ固有**なので、`10-identity-<id>.txt` 側に表情差分ブロックとして書く。カット側（`35x`）は汎用のまま据え置き、必要なら `--exclude` で落とす。

- 先例: `old-woman` は 05c/05d を除外（温厚な70代と矛盾）、`vest-man` は 05c を除外（常に口を閉じる設定）
- それでも噛み合わないときは「除外」より「identity に表情の演技指示を足す」を先に試す。表情の語彙はキャラの演技設計であってカットの設計ではない

### カット単位の上書き `prompts/overrides/<id>/<cut-id>.txt`（2026-11 追加）

`10-identity-<id>.txt` は**全カットの先頭に連結される**。したがって「5カットに別々の表情」を identity に書くと、5つの表情指示が毎プロンプトに同居して矛盾する（三面図にも漏れる）。

そこで `charsheet_gen.mjs` の `cutFileFor()` は、`prompts/overrides/<id>/<cut-id>.txt` があればそのカットの共有本文（`3x-*.txt`）を置き換える。identity（＝顔・髪・服の正体）は全カット共通のまま、**カット固有の演技だけ**を差し替えられる。

| ケース | 置き場所 |
|---|---|
| 4種の表情を「このキャラのトーン」で塗り替える（1つの演技方針） | `10-identity-<id>.txt` の表情ブロック |
| 5カットに**それぞれ別の表情**を与える（沼田の skeptical/smirk/lecturing/disgust/surprise） | `prompts/overrides/<id>/<cut-id>.txt` |

先例: `numata` は `05a`–`05e` を専用表情で上書きしている（`prompts/overrides/numata/`）。`compose_sheet.py` は manifest の `role` しか見ないので、上書きしてもレイアウトは変わらない。

## 汎用固定＋キャラ固有（標準の回し方）

毎回プロンプトを書き起こさず、**固定ファイルの連結**で回す。

```text
10-identity-<id>.txt   ← ここだけキャラ固有
20-style-mono.txt      ← 固定（画風）
31-front.txt など       ← 固定（カット）
```

`references/generic_prompts.md` の §1（サイズ・構図）／§2（画風）／§3-4（アングル・表情）は固定で、手動チャットでもそのまま使う。キャラ固有ブロックだけを §5 の4観点（消えやすい小特徴・白黒トーン／左右非対称＋反転禁止／服装構造固定と持ち物除外／背面補完）で書き、`10-identity-<id>.txt` に置く。

## 段階的リファレンス（設計の核）

1. **第1段階**：元画像のみ → 正面（手ぶら）・左・右・背面。手ぶらで三面図を固めるのは、小物が服や髪を隠して側面・背面が破綻するのを避けるため。
2. **第2段階**：元画像＋確定した正面（＋背面）→ 表情差分・小物持ち。同時に渡す参照は2〜3枚まで（Gemini Web の上限は10ファイル）。増やすと特徴が混線する。
3. **第3段階**：`tools/compose_sheet.py` で決定的に合成（`--out sheet_py.png`）。`--only sheet`（Gemini 描き直し）は任意で、キャラの同一性より見栄えのラフが欲しいときだけ。

```bash
python skills/manga-character-sheet/tools/compose_sheet.py \
  --char-dir build/characters/maou --out sheet_py.png --full-height 1500 --expr-height 560
```

`compose_sheet.py` は白背景トリム → 身長正規化 → 足元ベースライン揃え → グリッド配置のみ。`--full-height` / `--expr-height` / `--gap` / `--margin` / `--labels` で調整。

## カット構成（`prompts/manifest.json`）

| id | 内容 | 段階 | role | 参照 |
|---|---|---|---|---|
| `01-front` | 正面・全身・手ぶら | 1 | front | source |
| `02-left` | 真左・全身 | 1 | left | source |
| `03-right` | 真右・全身 | 1 | right | source |
| `04-back` | 背面・全身 | 1 | back | source |
| `07-front-quarter` | 斜め前 3/4・全身（2026-11 追加） | 2 | quarter | source + front |
| `08-back-quarter` | 斜め後ろ 3/4・全身（2026-11 追加） | 2 | quarter | source + back |
| `05a`–`05d` | バストアップ表情（無表情/微笑/高笑い/睨み） | 2 | expression | source + front |
| `05e-expr-dazed` | バストアップ表情（呆然・ポカン。2026-11 追加。演技トーンは identity 側で規定） | 2 | expression | source + front |
| `06-scissors` | 大バサミ持ち・全身（キャラ固有の小物なので他キャラでは `--exclude`） | 2 | prop | source + front + back |
| `sheet` | 全パーツを1枚に合成（Gemini 描き直し・任意） | 3 | — | 生成済み全パーツ |

カットを足すときは **manifest の `cuts` ＋ `prompts/<番号>-<name>.txt` ＋ `compose_sheet.py` の `full_roles`** の3点セット。`full_roles` に入れ忘れた `role` はシートから黙って落ちる（行順も配列順）。LoRA 素材の枚数を増やしたいときは `07/08` のクォーターをまず足すのが効果的（同一構図の表情差分は構図の多様性に寄与しない）。

## 実行

```bash
# プロンプトと参照解決だけ確認（ブラウザを触らない）
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id maou --source <path> --dry

# 第1段階（正面→側面→背面）。ポート待ちが入るのでカット単位に分けると復旧が速い
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id maou \
  --source build/characters/maou/source.jpg --style mono \
  --exclude 06-scissors --only 01-front,02-left,03-right,04-back

# 第2段階（正面が確定してから）
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id maou \
  --source build/characters/maou/source.jpg --style mono \
  --only 05a-expr-blank,05b-expr-smile,05c-expr-laugh,05d-expr-glare
```

| オプション | 既定 | 意味 |
|---|---|---|
| `--id` | `blackdress` | 作品フォルダ名。identity は `prompts/10-identity-<id>.txt` があれば優先 |
| `--source` | — | 元画像のパス（内部で `path.resolve`） |
| `--style` | `mono` | `mono`（②-B 白黒漫画）/ `color`（②-A 元画像テイスト） |
| `--only` | 全カット | カンマ区切り |
| `--exclude` | — | カンマ区切り（例 `06-scissors`） |
| `--out` | `build/characters/<id>` | 出力先 |
| `--spacing` | `8000` | カット間の待機ms |
| `--dry` | — | プロンプト表示のみ |
| `--force` | — | 成功済みも再生成 |
| `--wait` | `900` | 他プロセスがポートを握っている場合の待ち時間（秒） |

## 出力契約

- `build/characters/<id>/<cut>.png|jpg` — カット単位のパーツ（実寸は 1696×2528＝2:3、表情は 2048×2048）
- `build/characters/<id>/sheet_py.png` — Python 合成シート（**既定の成果物**）
- `build/characters/<id>/sheet.jpg` — Gemini 描き直し合成（比較用・任意）
- `.state.json` — `done[cutId] = {ok, ts}`。**成功済みは既定でスキップ**、`ok:false` は再試行対象
- `.gemini-dl/` — CDP のダウンロード先。回収後 `rename` で `OUT_DIR` へ移動
- `.debug-<cut>.jpg` — 失敗時のスクリーンショット
- `.archive/` — 過去の source / パーツの退避先

文字・吹き出し・コマ枠・ラベルは描かせない。混入したら再生成する（後から消さない。ラベルが要るなら `--labels` で後乗せ）。

## ブラウザ自動化の要点（2026-11 の UI 更新後）

| 操作 | 通る方法 |
|---|---|
| 添付メニューを開く | **DOM の合成イベント**（`pointerdown→mousedown→pointerup→mouseup→click`）。trusted クリックでは開かない |
| 添付 | `input[type=file]` に `DOM.setFileInputFiles`。パスは **`path.resolve()` した絶対パス**（Chrome 側 CWD で解決される） |
| 送信 | Enter（`keyDown` に `text:'\r'` + `unmodifiedText`）→ 送信ボタン trusted click → 合成クリック → late の順に試す |
| 送信成功の判定 | `model-response` の数が増えた **または** 可視 contenteditable が空。単一要素参照は二重列挙で誤判定する |
| ダウンロード検出 | `Browser.setDownloadBehavior` の保存先 `.gemini-dl/` も走査。ファイルのみ（`isFile()`） |
| 完了判定 | 最後の `model-response` に img があり「フルサイズ」ボタンが出ている |

**Gemini タブは1つ**なので `build/.locks/gemini-<port>.json` でポート単位に直列化する。`--id` は出力ディレクトリ名そのものなので、キャラごとに必ず分ける。

## 落とし穴

- **ダウンロード自体が失敗していることがある（2026-11-10 観測）**：`download missed` のあと DOM capture も `ERR:Failed to fetch` で落ちる場合、クリック不発ではなく **Chrome 側のダウンロードが失敗**している。切り分けは新規タブで `chrome://downloads/` を開き、`downloads-manager` の shadowRoot 内 `downloads-item` を読む（「失敗 - ダウンロード エラー」が並ぶ）。時間をおいて `--force --only <cut>` で再実行すると通る（nao の `04-back` は2連続失敗→後刻の再実行で一発）。blob の `fetch()` は失敗しても `canvas.drawImage` は通るので、そこでも判別できる。
- **`model-response` が高さ 4px に潰れる**：回答中の画像は来ているのに `responses` が 0 のまま／画像の `getBoundingClientRect()` が 0×0 という状態。`Page.reload` でレイアウトが戻る（nao で観測）。ただし reload 後は blob 画像が 0×0 のままなので、そこから救わず再生成する。
- **ロックの持ち主を必ず確認する**：`build/.locks/gemini-9222.json` の `pid` を `Get-CimInstance Win32_Process -Filter "ProcessId=<pid>" | Select CommandLine` で見る。別キャラの `charsheet_gen` が同じ 9222 を回していると `Page.navigate` を奪い合い、`send did not register` が量産される（nao の第2段階7カット全滅の原因）。`--wait 3600` で1バッチにまとめて待つのが正解。

- **`send did not register` の正体は「添付アップロード中は送信ボタンが disabled」**：disabled な composer に Enter/クリックを投げても無反応で、テキストだけが残る。ランナーは送信前にボタンが `disabled:false` かつ実サイズを持つまで待つ実装に変更済み（`charsheet_gen.mjs` の `sendBtnState`）。それでも落ちたら**ポート競合**（別セッションが同じ 9222 で `Page.navigate` する）も疑い、空いてから `--only <cut>` で単発再実行する（2026-11-10 の maou は 4カット一括で2件失敗 → 単発で全復旧）。
- **別キャラの画像が混ざる**：保存経路（ダウンロード／`blob:` 救済）が前の会話の画像を掴むと、そのパーツだけ別の人物になる。2026-11-10 の numata `05e` は女の子のバストアップで保存されていた（人間の目で発見）。`tools/check_parts.py` で同一 `role` の相関を取り、`SUSPECT` が出たカットは `.archive/` に退避して `--force --only <cut>` で作り直す。
- **送信は 60〜120秒遅れて成立することがある**：trusted click 後すぐ `composer still holds the prompt` でも、実際には送信されていて画像が出ることがある（numata `05e`）。late 待ちは 120秒に延長済み。それでも取りこぼしたら、タブに残る最後の `model-response > img`（`blob:`）を `fetch` → dataURL で救済できる（スクショより高画質）。
- **並行ジョブはポートロックを信用しない**：`build/.locks/gemini-<port>.json` は協調ロックなので、別エージェントが `--wait 3600` で待機していると numata 側が先に取り、そのあと nao 側が奪い返す、という往復になる。症状は「1〜2カット目は成功、以降すべて `send did not register`」。`Get-CimInstance Win32_Process -Filter "Name='node.exe'"` で `charsheet_gen` の同時実行を確認し、片方を止めて直列化するのが唯一確実（2026-11-10 の numata は nao と衝突して 4カット失敗）。
- **完了判定は「新しい応答」でしか判定できない**：`Page.navigate` しても Gemini の SPA は前の会話を表示したままなので、`model-response` の最後は**直前カットの画像**のことがある。2026-11-10 の numata `05a` は送信から10秒で「generated」となり、保存物が `04-back` と MD5 一致の複製だった。`respBefore`（送信前の `model-response` 数）を完了条件に含める修正を入れた。カット間の重複は `Get-FileHash` でまとめて比較すると即検出できる。
- **否定形は効かない**：「剣の柄に触れない」「手袋を着けない」のような否定は Gemini が守りにくい。2026-11-10 の maou 正面は 3 回連続で「右手で柄を握る」絵を返した。肯定形で構造を書く（「両手は指を軽く開いて何も持たない」「柄は腰の高さで体の外側、手と柄の間には空間がある」）方が通りやすい。
- `--source` は **絶対パスに正規化してから添付**する。相対パスだと `DOM.setFileInputFiles` が Chrome 側 CWD で解決し、空の添付チップだけが残って送信が無反応になる。
- プロンプト `.txt` は人間用にフェンスで囲んであるので、読み込み時に先頭・末尾の ``` 行を落とす（`read()` が処理）。
- 添付が空のまま送ると、Gemini は送信ボタンを enabled のまま無反応にする。送信前に `img[src^="blob:"]` か `gem-attachment img` の存在を確認する。
- `charsheet_gen.mjs` は**生成のたびに `Page.navigate` で新規チャットへ移動**する。既存タブの会話は使われない。
- ダウンロードが拾えない場合は DOM の canvas / blob から dataURL で回収するフォールバックが走る（45秒タイムアウト付き）。それも落ちたら `--spacing` を増やして再実行。
- `image not produced in time` は生成待ち or レート制限。`.state.json` で成功分はスキップされるので `--only` で再開。
- `--only` を省くと全カット（Gemini クォータを大量消費）なので必ず小刻みに進める。

## キャプション方針（LoRA素材化）

`make_dataset.py` は `manifest.json` の `caption`（角度・ショット・表情・小物）＋ trigger ＋ 画風サフィックスだけを書く。髪型・瞳・傷・衣装は**書かない**（trigger が学ぶ）。詳細は [[concepts/model-agnostic-prompt-grammar]]。

## 既知の限界

- 標準カットは 4面＋クォーター2＋表情4＝**10枚**（`06-scissors` を使うキャラは11枚）。それでも LoRA には少ない。15〜30枚が目安なので、座り・別衣装・元の漫画コマの併用で補う（[[concepts/manga-monochrome-lora-pipeline]]）。
- 表情差分は同一構図なので、構図の多様性には寄与しない。
- シート合成は **Gemini にやらせない**。生成モデルは渡した複数画像を「参考」にして描き直すため、パーツの同一性が失われる。合成は `compose_sheet.py`（決定的レイアウト）を使う。
- 仕上がりの目視判定は vision モデルに任せない。`describe_image` の既定モデルが未インストールで 404 になり、代替の `gemma4:e2b` も「横顔を正面と答える」「頭身を誤る」など不安定。**最終判定は人間**に回し、`browser.preview` で画像を出す。

## 実行記録

### nao（スーツジャケット＋ノーネクタイ白シャツの青年、2026-11-10）

- 元画像: 発注にパスが無かったため `opencode.db` の `session_message`（`type='user'`）から base64 を復元 → `build/characters/nao/source.jpg`（1493×2000 / 943,221B）。手順は [[concepts/charsheet-source-recovery]]
- identity: `10-identity-nao.txt`。20代前半の誠実そうな日本人青年／黒髪ショート（黒ベタ＋ツヤ線）／ノーネクタイの白シャツ＋前開き2つボタンのテーラードジャケット／黒ベルト＋同トーンのスラックス＋黒革靴／奥の人物と背景は描かない／汗マークは描かない。**表情の演技（無表情・微笑・笑い・睨み・呆然）もこの identity に書いた**
- カット: `01-front` `02-left` `03-right` `04-back` `07-front-quarter` `08-back-quarter` ＋ 表情 `05a`–`05e`（`05e-expr-dazed` を新設）。`06-scissors` は `--exclude`
- 成果: `sheet_py.png` 3018×2256（6全身＋5表情、`--labels`）
- 学び:
  - 第2段階の7カットが全滅 → 原因は**別セッションの `--id numata` が同じ 9222 を回していて `Page.navigate` を奪い合っていた**こと。`--wait 3600` で待ち直したら5表情は一発で通った
  - `05d-expr-glare` だけ4回連続で送信が通らず（他は全て一発）、最後に返ってきた絵は 2:3 の全身だった。**表情カットは 1:1 契約**なので、元を `.archive/` に残したうえで頭〜胸で正方形にトリミングして採用（生成し直すより確実）
  - 「表情の演技は identity 側に書く」方針を初めて適用したキャラ

### numata（沼田英雄・39歳の黒タートルネック、2026-11-10〜11）

- 元画像: チャット添付（376×667）を `opencode.db` の `session_message.files[0].data` から復元 → `build/characters/numata/source.jpg`。原作シートは文字・枠・小物・別衣装4種が並ぶ設定資料なので、identity 側で「基本衣装の沼田1人だけ／顎に手を当てない」を強く縛った。
- identity: 既存の `10-identity-numata.txt`。加えて専用表情5種を `prompts/overrides/numata/05a–05e.txt` に新設（skeptical / smirk / lecturing-closed-eyes / disgust / mild-surprise）。
- カット: `01`–`04` ＋ `05a`–`05e`。`06-scissors` は `--exclude`。
- 成果: `sheet_py.png` 2834×2204（4全身＋5表情）。
- 学び:
  - 前日は Gemini の画像クォータ切れで「送信は通るが画像が返らない」時間帯が続き、4カットが埋まらなかった。**日付が変わったら全カット一発で通った**（切り分けは「同じプロンプトで前は通ったか」）。
  - `05e` は2回続けて縦長（1600×2656 / 1312×3200）が返り、3回目で正しい 2048²。**アスペクト比はプロンプトで保証されない**ので `check_parts.py` の aspect 検査で自動検出する。
  - 救済した `05e` が女の子のバストアップだった（別チャットの画像を掴んだ）。相関 0.07 で検出できたのが `check_parts.py` を作るきっかけ。

### maou（段ボール剣のちび魔王、2026-11-10）

- 元画像: `examples/kurorekishi/p003_01.jpg`（古本屋の大ゴマ）。発注の `元画像: <>` が空だったため、チャット添付（1493×2000）を `opencode.db` から復元して候補と突き合わせ、`p003_01.jpg` と相関 0.999（隣ページとは 0.06）で確定 → `build/characters/maou/source.jpg`。
- identity: `10-identity-maou.txt`（2.5〜3頭身／黒兜＋2本角＋M字額／白丸首半袖＋ボロマント＋サッシュ／黒長ズボン＋黒ショートブーツ／左腰に段ボール剣／エフェクト除外）。
- カット: `01-front` `02-left` `03-right` `04-back` `07-front-quarter` `08-back-quarter` ＋ 表情 `05a`–`05d`。`06-scissors` は `--exclude`。
- 成果: `sheet_py.png` 4265×2204（6全身＋4表情）、`dataset/` 10件（`--trigger maou`）。
- 学び: 初回バッチで 2カットが `send did not register`（原因は添付アップロード中の送信ボタン disabled、ランナー側で待機処理を追加済み）→ 単発 `--only` で復旧。正面だけは3回生成しても「右手が剣の柄に添う」絵が返り、ユーザー判断で採用（否定形より肯定形で構造を書く、が次回の指針）。

## 関連

- [[concepts/charsheet-source-recovery]] — 発注の `元画像: <>` が空のときに添付から元画像を復元する
- [[entities/manga-gitflow]] — 生成物の置き場所とビルド契約
- [[concepts/manga-monochrome-lora-pipeline]] — パーツをLoRA素材にする際の落とし穴
- [[concepts/model-agnostic-prompt-grammar]] — 正体/可変の2層構造（identity と caption の分離）の元ネタ
- [[entities/comfyui-identity-forge]] — 角度・表情ごとのプロンプト・リストを吐くComfyUIノード群
