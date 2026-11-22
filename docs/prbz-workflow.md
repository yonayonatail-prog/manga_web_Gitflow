# モバイルプリビズ依頼 / ガント管理（試作）

## 目的
MangaGitFlowの正本JSON・既存ComfyUI設定を変更せず、**台本から抽出済みのコマ指示**をスマホ・iPad・PCで持ち運べるカードに変換し、Google Driveで同期されるファイルの到着状況をGitHub Markdownへ反映する。

## 事前準備
Python 3.10+、`pip install pillow`。日本語カードにはWindowsのメイリオまたはLinuxのNoto CJK等が必要。

Google Drive for desktop等で同期された**ローカルフォルダ**を `--root` に指定する。Google Drive APIへ直接接続する機能はまだない。

## 実行例
```powershell
python tools/prbz_manager.py prepare --manifest examples/prbz-panels.json --root "G:/マイドライブ/作品名/prbz依頼"
python tools/prbz_manager.py scan --root "G:/マイドライブ/作品名/prbz依頼" --output docs/prbz-gantt.md
```

出力例：
```text
作品名/prbz依頼/p001_03/
  p001_03_directive.png
  p001_03_directive.txt
  p001_03_meta.json
  p001_03_prbz.png                  # 後からMagic Poser等で追加
  p001_03_prbz_俺_青.png
  p001_03_prbz_好き子_赤.png
  p001_03_prbz_好かれ子_紫.png
```

**全体PNGと個別PNGが全部存在し、空ファイルでないこと**を判定する。画像として読めるか・同画角か・人物の色が正しいかは現バージョンでは未検証。生成の自動起動も実装していない。

再走査すると `docs/prbz-gantt.md` と `docs/prbz-gantt.json` が更新される。**GitHubへの反映にはgit commit/pushが必要**（GitHub接続の自動更新やProjectフィールド同期は未実装）。予定ガントは manifest の `start` / `due` があるコマだけ表示する。期限未設定は表のみにする。

```powershell
git add docs/prbz-gantt.md docs/prbz-gantt.json
git commit -m "Update previs progress"
git push
```

## manifest契約
- `panel_id`: `p001_03` 形式、コマ単位で一意
- `characters`: `[{ "name": "俺", "color": "青" }]`。人物ごとに個別PNGを要求
- `work`, `title`, `intent`, `composition`, `acting`, `lighting`, `notes`: 演出カード用文字列
- `start`, `due`: 任意のYYYY-MM-DD。予定ガント用

未実装：MangaGitFlowの任意台本JSONからの演出自動抽出（スキーママッピングが必要）、Drive API監視、GitHub Projects API更新、候補選択／SAM／ComfyUI実行。

## 安全性と再実行
- `prepare` は既存カード・metaが一つでもあるコマをスキップする（`--force` 指定時のみ再作成）。
- 現バージョンは、`--force` によってdirective/metaを上書きする。プレビズPNGは触らない。
- 画像と文章はローカルで変換。台本や画像はLLM・外部生成APIへ送信しない。
- コマの同一性は作品のroot + panel_id。混在した `page006` 表記は受け付けない。
