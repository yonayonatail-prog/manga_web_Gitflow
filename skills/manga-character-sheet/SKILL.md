---
name: manga-character-sheet
description: 元画像1枚からキャラクターシート用のパーツ（正面・左右側面・背面・表情差分・小物持ち）を Gemini チャットで1枚ずつ個別生成し、あとで1枚のシートに合成できる形で保存する。生成したパーツは白黒漫画キャラLoRAの学習素材としてもそのまま流用する。Use when the user wants per-part character sheet generation from a single reference image, with monochrome manga LoRA data as the goal.
---

# manga-character-sheet

元画像1枚 → **アングル別・表情別のパーツ画像**を個別生成 → シート合成 → LoRA素材。
プロンプトは `prompts/` に固定し、`tools/charsheet_gen.mjs` が Gemini チャットを CDP で1枚ずつ回す。手動コピペで回したい場合は、単一HTMLの `tools/prompt_stepper.html` をブラウザで開けば「コピーして次へ」で順番に回せる。

## 発注テンプレート（ユーザーがこう言えばこのスキルが走る）

最小形（既に `10-identity-<id>.txt` があるキャラを再生成する場合）:

```text
<id> のキャラシート回して（モノクロ）。元画像: <画像パス>
```

新キャラ・別衣装のときは、**固有の崩れ防止だけ**を添える:

```text
キャラシート回して。元画像: <画像パス>、モノクロ。
固有の特徴はこれを identity にして: <docs/prompts/traits_xxx.md か、貼り付けた4観点のテキスト>
持ち物の<小物名>は無しで（--exclude）
```

受け取る側は次の順で処理する: ①`--id` を決める（衣装ベースの短い名前） ②固有ブロックを `prompts/10-identity-<id>.txt` に書く（手動チャット用は `docs/prompts/traits_<id>.md` にも同じ内容） ③元画像を `build/characters/<id>/source.<ext>` に置く ④`--dry` でプロンプト確認 ⑤`01-front` → `02-left,03-right,04-back` → 表情 → `compose_sheet.py` の順で回す。

「カラーで」と言われたら `--style color`。「表情は標準の4種でいい」なら `05a`–`05d` を全部、「このキャラの性格に合わせて」なら矛盾する表情（例：口を閉じる設定なのに高笑い）を外す。

## 設計方針

1. **段階的リファレンス方式**
   - 第1段階：元画像のみを添付 → 正面（手ぶら）・左側面・右側面・背面
   - 第2段階：元画像＋確定した正面（必要なら背面）を添付 → 表情差分・小物持ち
   - 同時に渡す参照は **2〜3枚**に絞る。増やすと特徴が混線する。
2. **手ぶらで三面図を先に固める**
   - 巨大な小物を持ったままだと、側面・背面で服や髪が隠れて構造が破綻する。
   - 小物は最後（`06-scissors` など）に、確定した正面を参照に付けて描く。
3. **白黒は ②-B で最初から作る**
   - `--style mono` が Gペン線画＋黒ベタ＋均一スクリーントーンへの変換ブロック。
   - カラーで三面図を固めてから変換したい場合だけ `--style color`（②-A）。
4. **汎用モードとキャラ別差分（特徴抽出5観点）**
   - 汎用利用・手動チャットコピー用には `references/generic_prompts.md`（白背景 `#FFFFFF`・全身80〜85%／バストアップ85〜90%スケール統一・前後クォーター含む7アングル＋汎用バストアップ枠）と、`10-identity-generic.txt`（`--id generic`）を用意している。
   - 高笑い・睨み・焦りなどキャラクター固有の表情は汎用側には置かず、キャラごとの特徴プロンプト側で定義する。
   - キャラ固有の崩れを防ぎたい場合のみ、一般外見は省いて **①消えやすい小特徴・白黒トーン指定 / ②左右非対称（反転禁止） / ③持ち物除外と服装構造固定 / ④背面・靴元の補完指針 / ⑤そのキャラ専用の表情差分3〜4種** の5観点だけを `10-identity-<id>.txt` や `docs/prompts/traits_*.md` へ抽出する。カット側のプロンプトはキャラ非依存に保つ。
   - LoRA素材にするときは、可変要素（アングル・表情・小物）だけをキャプションに残す。
5. **シート合成は Python（決定的レイアウト）で行う**
   - `tools/compose_sheet.py` が生成済みパーツを Pillow で縮尺・整列して並べるだけ。**再描画しない**ので、顔・衣装・線の太さがカット間でズレない。
   - パーツが無いカット（`06-scissors` など）は自動で飛ばす。ラベルは `--labels`。
   - Gemini の `sheet` カット（`90-compose-sheet.txt`）は**任意**。7枚を1枚に描き直させるため特徴が混線しやすく、比較用・ラフ用として扱う。

## 前提

1. ユーザーの Google ログイン済み Chrome が CDP で待受していること。
   ```
   & "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="C:\Users\<user>\agentbrowser-chrome" https://gemini.google.com/app
   ```
   `http://127.0.0.1:9222/json/version` で確認。Playwright 起動のブラウザは Google ログインに拒否されるので使わない。
2. 元画像が**ローカルパス**として存在すること。チャット添付はファイルにならないので、クリップボードから保存する:
   ```powershell
   Add-Type -AssemblyName System.Windows.Forms
   [System.Windows.Forms.Clipboard]::GetImage().Save("build\characters\<id>\source.png")
   ```
3. `node` が使えること（追加依存なし）。

## 実行

リポジトリルートから:

```bash
# プロンプトと参照解決だけ確認（ブラウザを触らない）
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id blackdress --source <path> --dry

# 1カットずつ
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id blackdress \
  --source build/characters/blackdress/source.png --style mono --only 01-front

# 第1段階をまとめて（正面→側面→背面）
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id blackdress \
  --source build/characters/blackdress/source.png --style mono \
  --only 01-front,02-left,03-right,04-back

# 第2段階（正面が確定してから）
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id blackdress \
  --source build/characters/blackdress/source.png --style mono \
  --only 05a-expr-blank,05b-expr-smile,05c-expr-laugh,05d-expr-glare,06-scissors

# 合成（パーツが揃ってから）: Python で決定的に並べる（推奨）
python skills/manga-character-sheet/tools/compose_sheet.py \
  --char-dir build/characters/vest-man --out sheet_py.png --labels

# 合成（任意）: Gemini に描き直させる。特徴が混線しやすいので比較用
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id blackdress \
  --source build/characters/blackdress/source.png --style mono --only sheet
```

| オプション | 既定 | 意味 |
|---|---|---|
| `--id` | `blackdress` | 作品フォルダ名。identity は `prompts/10-identity-<id>.txt` があれば優先（`generic` / `vest-man` / `maou` / `nao` / `numata` / `aya` / `shopkeeper` / `old-woman` / `olive-shirt` / `blackdress`） |
| `--source` | — | 元画像の絶対/相対パス |
| `--style` | `mono` | `mono`（②-B 白黒漫画）/ `color`（②-A 元画像テイスト） |
| `--only` | 全カット | カンマ区切りで指定 |
| `--exclude` | — | カンマ区切りで除外（例：`06-scissors`）。合成シートは残ったパーツだけで作る |
| `--out` | `build/characters/<id>` | 出力先 |
| `--spacing` | `8000` | カット間の待機ms |
| `--dry` | — | プロンプト表示のみ |
| `--force` | — | 成功済みも再生成 |
| `--wait` | `900` | 他の実行がGeminiタブを使っている場合の待ち時間（秒） |
| `--retries` | `1` | 1カット失敗時の巻き直し回数（毎回ページを開き直して添付からやり直す） |

### 同時実行しない

Gemini のタブは**1つ**しかないため、2つの実行を並べるとプロンプトと画像が混線します。
ランナーは `build/.locks/gemini-<port>.json` でポート単位のロックを取り、`--wait` 秒だけ待ってから諦めます。
複数キャラを同時に進めたい場合は、**キャラごとに `--id` を分けたうえで直列に流す**か、CDP ポートを分けた Chrome を用意して `--port` を変えてください。

## 汎用固定＋キャラ固有の回し方（標準手順）

プロンプトは毎回書き起こさない。**`prompts/` の固定ファイルを連結し、キャラ固有の追記だけを差し替える。**

```text
10-identity-<id>.txt        ← ここだけキャラ固有（無ければ manifest.identity）
20-style-mono.txt           ← 固定（画風）
31-front.txt など            ← 固定（カット内容）
overrides/<id>/<cut-id>.txt ← 任意。そのカットだけキャラ固有に差し替える
```

### カット単位の上書き（`prompts/overrides/<id>/<cut-id>.txt`）

`10-identity-<id>.txt` は**全カットの先頭に連結される**ので、キャラ専用の表情差分をここに書くと三面図にも表情指示が漏れます。表情のように「特定カットだけ」の指示は `prompts/overrides/<id>/<cut-id>.txt` に置くと、そのカットの `prompts/3x-*.txt` を置き換えます（無ければ従来どおり共有ファイル）。

```text
prompts/overrides/numata/05a-expr-blank.txt   ← --id numata の 05a-expr-blank だけ差し替え
prompts/overrides/numata/05b-expr-smile.txt
```

沼田（`numata`）は 05a〜05e を専用表情（skeptical_default / condescending_smirk / lecturing_closed_eyes / exasperated_disgust / mild_surprise）で上書きしている。

1. `references/generic_prompts.md` の **1-A／1-B（サイズ・構図・純白背景）**、**2-A／2-B（画風）**、**3-x／4（アングル・表情）**は固定。手動チャットで回すときもこのまま使う。
2. 崩れやすいキャラだけ、`generic_prompts.md` §5 の **4観点**（①消えやすい小特徴・白黒トーン指定／②左右非対称＋反転禁止／③服装構造固定と持ち物除外／④背面・側面の補完指針）で `prompts/10-identity-<id>.txt` を作る。一般外見は書かず、カット側のプロンプトはキャラ非依存に保つ。
3. 元画像を `build/characters/<id>/source.<ext>` に置き、`--id <id>` で回す。ランナーは agent-browser 用の Chrome（CDP `9222`）の Gemini タブへ、**リファレンス画像＋連結済みプロンプト**を1カットずつ投げる。
4. そのキャラに存在しないカットは `--exclude` で外す（例：大バサミの無いキャラは `--exclude 06-scissors`）。合成シートは残っているパーツだけで作られる。

### 追加済み identity

| id | キャラ | 手動チャット用 | 備考 |
|---|---|---|---|
| `blackdress`（既定） | 黒ドレス＋大バサミの女性 | `docs/prompts/traits_scissors_woman.md` | `10-identity.txt` |
| `vest-man` | 白シャツ＋ベスト＋縦ピンストライプの男性（書類は持たせない） | `docs/prompts/traits_vest_man.md` | `--exclude 06-scissors` |
| `olive-shirt` | メガネ＋カーキシャツの男性 | — | |
| `generic` | 完全汎用 | — | `10-identity-generic.txt` |
| `maou` | 小さな魔王（2.5〜3頭身・黒兜・段ボール剣） | `docs/prompts/traits_maou.md` | オーラ・汗・赤面は描かせない |
| `shopkeeper` | 商店街の店主（古本屋・白髪混じり＋メガネ＋胸当てエプロン） | `docs/prompts/traits_shopkeeper.md` | 紙コップは持たせない。`--exclude 06-scissors` |
| `old-woman` | 買い物帰りの白髪ウェーブのおばあちゃん | `docs/prompts/traits_old_woman.md` | 三面図は手ぶら、袋持ちはパターン2（`with_prop`） |
| `nao` | — | — | `10-identity-nao.txt` |
| `aya` | アッシュウルフメッシュ・褐色肌・白キャミ＋ロールアップデニム＋ターコイズアクセの女性（BackToSHIBUYA） | `docs/prompts/traits_aya.md` | `overrides/aya/` に専用クール表情5種、`--exclude 06-scissors` |

`docs/prompts/traits-*.md` は**手動チャット用**（`generic_prompts.md` の末尾に貼る差分）、`prompts/10-identity-<id>.txt` は**CLI 用**。中身は同じ §5 ブロックなので、片方を直したらもう片方も揃える。

```bash
# 三面図（手ぶら）。ジャケット無し・袖まくり固定が効いているか最初に確認する
node skills/manga-character-sheet/tools/charsheet_gen.mjs --id vest-man \
  --source build/characters/vest-man/source.jpg --style mono \
  --exclude 06-scissors --only 01-front,02-left,03-right,04-back
```

## カット構成（`prompts/manifest.json`）

| id | 内容 | 段階 | 参照 |
|---|---|---|---|
| `01-front` | 正面・全身・手ぶら | 1 | source |
| `02-left` | 真左・全身（スリット側） | 1 | source |
| `03-right` | 真右・全身 | 1 | source |
| `04-back` | 背面・全身 | 1 | source |
| `05a`–`05d` | バストアップ表情（無表情/微笑/高笑い/睨み） | 2 | source + front |
| `06-scissors` | 大バサミ持ち・全身（キャラ固有の小物。別キャラでは差し替えかスキップ） | 2 | source + front + back |
| `sheet` | 全パーツを1枚に合成（Gemini 描き直し・任意） | 3 | 生成済み全パーツ |

段階3の**既定は `tools/compose_sheet.py`**（Pillow で縮尺・整列のみ）。`sheet` は描き直しなので、キャラの同一性を優先するなら使わない。

## 出力契約

- `build/characters/<id>/<cut>.png`（または `.jpg`）— カット単位のパーツ
- `build/characters/<id>/sheet_py.png` — Python 合成シート（既定の成果物）
- `build/characters/<id>/sheet.jpg` — Gemini 合成（使った場合のみ）
- `build/characters/<id>/.state.json` — 成否と再開位置
- `build/characters/<id>/.debug-<cut>.jpg` — 失敗時のスクリーンショット
- 文字・吹き出し・コマ枠・ラベルは描かせない。混入したら再生成する（後から消さない。ラベルが要るなら `compose_sheet.py --labels` で後乗せ）

## 失敗時の扱い

- `send did not register` — まず**添付が本当に入ったか**を疑う。`--source` が相対パスだと `DOM.setFileInputFiles` が Chrome の CWD 基準で解決して失敗し、空の添付チップのまま送信だけが無反応になる（ランナー側で `path.resolve` 済み）。加えて、添付付き送信は `model-response` が出るまで時間がかかるので、確認は最大40秒＋遅延検出まで待つ。
- 添付の**アップロード中は送信ボタンが disabled** で、その間の Enter / クリックは完全な無反応になる（2026-11 の UI）。ランナーは送信前に「`aria-label` に送信を含むボタンが enabled になるまで最大30秒」待ち、成功判定には `<user-query>` の増加も使う。それでも通らないときは `--retries` でページごと開き直す。
- Gemini Web は CDP の Enter キーイベントでは送信されないことがある（composer に残ったまま300秒待つ）。送信は Enter → 「送信」ボタンの trusted click → 合成クリックの順で試す。
- プロンプト本文に ```` ``` ```` が混ざっていたら、`prompts/*.txt` のフェンスを落とし忘れている（`read()` が処理する）。
- `editor never appeared` / `upload button not found` — SPA のタイミング。再実行で回復することが多い。
- `image not produced in time` — 生成待ち or レート制限。時間を置いて `--only` で再開（`.state.json` で成功分はスキップ）。
- `download missed` — ダウンロードボタンが押せていない。DOM から canvas/blob 経由で回収するフォールバックが走る。それも失敗したら `--spacing` を増やして再実行。
- 参照の混線（隣のカットの髪型・小物が移る）— 参照枚数を減らす。第2段階は「source + front」の2枚で足りる。

## 生成後の検査（同一人物か）

`tools/check_parts.py` は同じ `role` のパーツ同士を 48×48 グレースケールで相関比較し、**構図が揃っているはずの表情差分**で浮いている1枚を疑わしいと報告する。Gemini は前の会話を DOM に残すため、ダウンロードや `blob:` 救済が**別キャラの画像**を掴むことがある（2026-11-10 の numata `05e` は女の子になっていた）。

```bash
python skills/manga-character-sheet/tools/check_parts.py --char-dir build/characters/numata
# 05e-expr-dazed  expression  best +0.653 vs 05d-expr-glare  <-- SUSPECT (different character?)
```

- 表情は `--expr-min`（既定 0.80）、全身は `--full-min`（既定 0.50）。全身はアングル差で相関が下がるので閾値を上げない。
- 疑わしいカットは `.archive/` に退避して `--force --only <cut>` で再生成する。閾値は「別キャラ検出」用の粗いもので、**最終判定は人間**（構図が違うだけで落ちることもある）。



`--style mono` のパーツは、そのまま学習素材に流用できる。

- `build/characters/<id>/dataset/` にコピーし、`NN.png` + `NN.txt` のペアにする
- キャプションは**可変要素だけ**（`front view, full body, standing, arms at sides` / `bust shot, smile` …）。髪型・瞳・傷・衣装は書かない（trigger が学ぶ）
- `monochrome, greyscale, screentone, sharp lineart` を固定サフィックスに置く
- 表情4枚は同一構図なので、学習では**構図の多様性に寄与しない**。角度4枚を優先し、表情は枚数調整に使う

## 準拠

Gemini Web UI のみを使い、APIキーは使わない。生成はユーザーのクォータを消費するので、`--only` で小刻みに進める。
