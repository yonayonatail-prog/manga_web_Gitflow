# スマホで試す「雨の日の相合い傘」

最初は `p001_01` だけでOK。PNGをスマホの写真へ保存し、Magic Poserと切り替えながら作業する。フローティング表示ができるかは端末で試す。

1. `index.html` を開き、コマの「指示カードPNG」を表示・保存する。「指示・ファイル名TXT」は文字やファイル名のコピー用。
2. Magic Poserで成人二人を配置。ハルを青、ミオを赤にする。小物は棒などで代用してよい。
3. 横長4:3、例として1600×1200で全体PNGを書き出す。個別を含めて解像度を統一する。
4. **カメラ・ズーム・画面比率・人物位置を固定**したまま、一人ずつ表示して個別PNGも書き出す。個別人物へ寄り直さない。自動クロップもしない。
5. 各コマのTXTに書かれた名前へ変更し、同じコマフォルダに3枚を保存する。

例：`prbz依頼/p001_01/` に `p001_01_prbz.png`、`p001_01_prbz_ハル_青.png`、`p001_01_prbz_ミオ_赤.png`。

指示カードは参照専用。生成用の人物画像へ文字を焼き込まない。人物の青・赤は後で位置検出に使うため、同系色の背景や小物は避ける。

## 持ち運び

`mobile-previs-sample.zip` をスマホへ保存して展開すればオフラインでPNG・TXTを参照できる。Driveで使う場合は、展開した `prbz依頼` を自分のDriveの `雨の日の相合い傘/` に置く。Driveへの自動同期は今回接続していない。

PCと同じWi-Fiなら、起動中のサンプルサーバーにスマホからアクセスできる。外出先からのアクセスには対応していない。起動は次のコマンド（プロジェクトのルートで実行）：

```powershell
& .\.venv-sam\Scripts\python.exe -m http.server 8790 --bind 192.168.1.14 --directory examples/ame_no_kaerimichi
```

PCのIPアドレスが変わった場合は `ipconfig` で確認して置き換える。Windowsのファイアウォールで遮断されている場合は、スマホからの接続はできない。

## 作成し直す・到着状況を調べる

```powershell
& .\.venv-sam\Scripts\python.exe tools/prbz_manager.py prepare --manifest examples/ame_no_kaerimichi/panels.json --root examples/ame_no_kaerimichi/prbz依頼
& .\.venv-sam\Scripts\python.exe tools/prbz_manager.py scan --root examples/ame_no_kaerimichi/prbz依頼 --output examples/ame_no_kaerimichi/progress.md
```

ツールはPR #1のコミット `c7ac883edeaa7b71914ee99c83fb750b0e1438b2` から取得し、スマホで読みやすいよう画像カードを幅720px・文字30px・行間48pxに調整。PR自体のマージ・pushはしていない。スキャナは非空ファイルの有無だけを判定し、PNGの内容・同画角・品質は検収しない。「生成待ち」は生成を起動する機能ではない。

## 生成ツールとの境界

この試作は `p001_01` のコマ別フォルダ。既存 `manga-previs-director` は `prbz依頼/` 直下の `page001_01` を読む別契約で、自動では接続されない。今回のテストは指示を読む・ポーズを作る・指定名でPNGを戻すところまで。ComfyUI、LLM、GPU、GitHub更新は実行しない。元の `master/script.json` と既存作品は変更しない。
