# Manga Gitflow

正本JSONを直して、必要な工程だけ再ビルドする漫画制作環境です。詳細編集では人物を**塗りを保持した透過RGBA PNG**、背景を独立したPNG/CSSとして扱います。かんたん貼り付けでは背景込みの完成コマ画像も使えます。吹き出しはSVG、台詞はCanvas＋セマンティックHTMLで、どちらの経路でも文字を画像へ焼き込みません。

## まず見る

Node.js 22以上、Python 3.10以上を用意します。サンプルモードにはpip/npm依存パッケージもGPUも不要です。

Windowsでは、リポジトリ直下の `Start Manga Gitflow.bat` をダブルクリックすると、Studioの準備ができてから既定のブラウザで開きます。起動中はログが表示されるウィンドウを開いたままにしてください。終了はそのウィンドウで Ctrl+C を押します。別のコピーに既存作品を移す場合は、正本が参照する手動素材も `build/assets/` に引き継いでください。

CLIから起動する場合：

```sh
npm start
# http://127.0.0.1:4173
```

WindowsでPythonが見つからない場合は、`PYTHON`環境変数に実行ファイルの絶対パスを設定してください。この環境ではCodexの同梱Pythonを自動検出します。

制作画面でコマを選び、演出・台詞・配置・素材を編集します。人物と吹き出しはドラッグできます。「コミット」は正本の**ローカルスナップショット履歴**を保存する機能です。リポジトリGitへのコミットとは独立しています。`master/`は通常のGit管理対象として利用できます。

初回起動では「作品づくりに集中」と「仕組みを見ながら作る」から表示を選びます。前者はJSON・Git・ビルド工程などの内部用語を隠し、保存ポイント／変更を反映という制作向けの言葉で案内します。歯車からいつでも切り替えられます。

左メニューの「使い方ガイド」には、再開可能な4コマ完成チュートリアル、初心者向け8章、技術者向け7章を収録しています。「AIと壁打ちする」「コマごとの画像を用意する」では、現在の作品・コマ情報から外部のGemini/GPTへ渡す依頼文をコピーできます。依頼文には台詞・吹き出し・枠を画像へ含めない制約が自動で入ります。

Gemini用の依頼文は背景込み・透過不要のJPEG／JPG完成コマを指定します。「かんたん貼り付け」で読み込むと内部PNGへ正規化し、人物レイヤーとの二重表示を避けながら台詞・吹き出しは後編集できます。詳細／GPT用は背景透明の人物素材を指定し、透過PNG／WebP／GIFをRGBA PNGへ変換して保存します（GIFは静止画として取り込みます）。

コミット後の「再ビルド」は変更工程だけを実行します。工程ボタンはそのコマの「ここからやり直す」です。手修正した透過PNGを読み込むと`source: manual, locked: true`になり、再生成から保護されます。履歴の復元も新しいコミットとして残ります。

「漫画を読む」で日本語/英語を切り替え、縦読み・台詞の表示/コピーを確認できます。横2列・横3列を含め、スマホではコマが読順どおり縦に並びます。「動きをプレビュー」を押した時だけInteractive RendererとPixiJS（パーティクル使用時）を遅延ロードし、通常表示は従来のStatic Rendererのままです。「書き出し」は両renderer、PNG・正本・マニフェストをZIPにまとめます。ES Modulesを使用するのでZIP展開後はHTTPで配信してください。

## Pythonの縦一本

```sh
python scripts/author_pack.py examples/scenario.md --output build/authored/master.json
python build.py build/authored/master.json --mock --output build/authored
# build/authored/viewer をHTTPで配信
python -m http.server 9000 --directory build/authored/viewer
```

`author_pack.py`は「話者：台詞」から初稿を作る決定的な補助CLIです。自由な脚本から演出まで判断させる場合は`skills/manga-script-pack/SKILL.md`をCodexに指定してください。Skillを個人用としてインストールする場合は、そのフォルダをCodexのskillsフォルダへコピーします。CLIには`--api-base http://HOST:8080/v1 --model MODEL`によるLLM著作モードもあります。既存の正本を初稿CLIが上書きすることはありません。

```sh
python build.py master/script.json --mock
python build.py master/script.json --panel p001_03
python build.py master/script.json --panel p001_03 --from line
python build.py master/script.json --planner-only
python build.py master/script.json --force
python build.py master/script.json --plan
python build.py master/script.json --validate
```

`--mock`は接続設定に関係なくPlanner/ComfyUIを無効にします。`--panel`は選択コマだけ、`--from`は指定工程と依存する後工程だけを再実行します。`--force`でもロックした人物素材は保持します。`--planner-only`は脚本・演出JSONのみを生成します。正本は書き換えません。

## 実モデルへ接続

```sh
python -m pip install -r requirements.txt
python build.py examples/live/master.json --config config/local.json --output build/live
# Studio起動中: http://127.0.0.1:4173/live/
```

`config/local.json`はこのPCで確認済みの**Animagine XL 4.0 → AnyLine (manga_line) → SAM3**です。`examples/live/master.json`の3コマと1枚の生成背景を実機でビルドしました。人物はモノクロ化し、AnyLineの線を元の塗りに合成してからSAMへ送ります。細い線/太い線は連続的な形態学フィルターで調整します。マスクの反転・ぼかしも正本から適用します。

`config/klein4.json`は**FLUX.2 klein 4B → AnyLine → SAM3**用です。必要モデル:

- `diffusion_models/flux-2-klein-4b.safetensors`（distilled、4 steps）
- `text_encoders/qwen_3_4b.safetensors`（4B用。9B用の`qwen_3_8b_fp8mixed`とは互換性がありません）
- `vae/flux2-vae.safetensors`
- `checkpoints/sam3.1_multiplex_fp16.safetensors`
- ControlAux/AnyLineのMangaLine依存モデル（初回ロードで取得する場合があります）

モデル対応は[ComfyUI公式kleinガイド](https://docs.comfy.org/tutorials/flux/flux-2-klein)参照。このPCでは4B用エンコーダーがないため、4B経路は実生成未検証です。ワークフロー内のファイル名は環境に合わせて変更できます。baseモデルを使う場合はsamplerのsteps等も変更してください。

各workflowはComfyUIの **Export (API)** 形式です。`bindings`で台本の値を`NODE_ID.input_name`へ流し、`outputs`で保存ノードを指定します。複数ノードへ同じ値を渡す場合はアドレスの配列を指定できます。

```json
{
  "characters": {
    "yui": {
      "workflow": "workflows/character_yui.api.json",
      "bindings": {"visual_prompt": "4.text", "seed": "6.noise_seed", "lora_name": "20.lora_name", "pose_image": "21.image"},
      "outputs": {"image": "12"}
    }
  }
}
```

キャラ別LoRA/OpenPose/ControlNetは任意のAPI workflowをここに差し替えて接続します。対応する値は`panel.visual.parameters`（例`{"lora_name":"yui.safetensors"}`）と`panel.visual.references`（例`{"pose_image":"/assets/pose_reference.png"}`）へ指定します。参照PNGはビルドの`assets/`に置きます。参照・パラメーター変更も生成工程の依存ハッシュに含まれます。同梱のベースworkflow自体にはLoRA/OpenPoseモデルを組み込んでいません。

背景を実生成するときは`background: {"type":"image","prompt":"empty classroom, ..."}`と指定します。背景PNGの手動読み込みも可能です。CSS背景には生成モデルを呼びません。

Plannerは`config/builder.json`の`planner.enabled: true`と`api_base`/`model`で有効にします。llama.cpp/SGLangのOpenAI互換`/v1/chat/completions`へ接続し、`build/prompts/`に派生JSONを出力します。認証する場合は`key_env`に環境変数名だけを書き、キー本体は環境変数に設定してください。モデル名は起動したサーバーのものを指定します。

## RunPod

```sh
docker build -t YOUR_ACCOUNT/manga-gitflow:1 .
docker push YOUR_ACCOUNT/manga-gitflow:1
```

このイメージをRunPod GPU Podのカスタムイメージに指定し、Network Volumeを`/workspace`へマウントします。Studioは4173、ComfyUIは8188。Plannerはコンテナ内部の8080で起動します。モデルは`/workspace/models/comfy/`へ上記構造で配置し、プロジェクト・キャッシュ・履歴は`/workspace/manga/`へ永続化します。Pod作成・Docker pushはこの実装では実行していません。

環境変数:

| 変数 | 設定 |
| --- | --- |
| `MANGA_MODE` | `mock`でGPU不要の確認、`comfy`で実生成 |
| `PLANNER_ENGINE` | `external`（既存LLMへ接続）または`llama`（同梱CPU llama.cpp） |
| `PLANNER_URL` | 外部SGLang/llama.cpp等の`http://HOST:PORT/v1` |
| `PLANNER_MODEL` | PlannerサーバーのモデルID |
| `LLM_MODEL` | `llama`の場合、GGUFの絶対パス |
| `LLM_CONTEXT` / `LLM_THREADS` | 同梱llama.cppのコンテキスト/CPUスレッド数 |
| `PLANNER_KEY_ENV` | 認証キーを格納した環境変数の名前 |

同梱llama.cppはCPUで動かし、画像生成のVRAMと競合させません。27B級GGUFをCPUで動かすにはモデルを収容できるRAMが必要で、速度もCPUに依存します。GPUでPlannerをサービングする場合は別SGLang/llama.cppサーバーへ接続してください。既存のRunPod GPU bootstrapリポジトリには変更していません。

DockerfileはComfyUI v0.30.1を指定します。llama.cppとControlAuxは現在のupstreamを取得するため、運用イメージでは検証したコミットへの固定を推奨します。Docker/RunPodの実機ビルドはこのWindows環境では未検証です。[llama.cpp公式Docker資料](https://github.com/ggml-org/llama.cpp/blob/master/docs/docker.md)、[SGLangの互換API](https://docs.sglang.io/docs/basic_usage/send_request)も参照。

## ソースと成果物

```text
master/script.json              人間/GPTが編集する唯一の正本
schemas/                       Master / VisualPlan / ComfyJob / Manifestの契約
skills/manga-script-pack/       正本作成・修正用の同梱Skill
workflows/                     交換可能なComfyUI APIグラフ
config/                        Planner / ComfyUI / キャラ別workflow設定
.manga/revisions/               正本＋完了済みmanifestの不変スナップショット
build/prompts/                  派生ビジュアルプラン
build/jobs/                     解決済みComfy job入力
build/cache/                    工程の入力ハッシュ→成果物メタデータ
build/assets/                   中間PNG・RGBAカット・背景・mask・コマJSON
build/build_manifest.json       全成果物の生成元・seed・workflow hash
build/events.jsonl              各工程の入力変更・成功・キャッシュ・失敗ログ
build/viewer/                   配信可能なHTML/CSS/JS＋PNG
```

グラフは`script → visual → raw → line → segment`、独立した`background / layout / text / web`、最後に`render`。`web`は`motion / effects`のプリセットだけを扱い、画像生成工程ではありません。台詞だけの修正は`text → render`、配置だけの修正は`layout → render`、Web演出だけの修正は`web → render`、線幅だけの修正は`line → segment → render`です。`asset.locked`は人物生成チェーンから切り離します。

Panelは旧形式をそのまま読み込めます。新しい編集ではoptionalな`layers[]`（背景・複数人物）、`motion[]`、`effects[]`、`sfx[]`を使用します。吹き出しの`balloon.tail`は話者を指す先端座標です。自由キーフレームとタイムラインはPhase 1の対象外です。

途中で失敗しても完了工程を保存し、再実行はそこから再開します。異常終了時に`build/.build.lock`が残る場合は実行プロセスが停止していることを確認してから除去します。ComfyUIのtimeoutにはprompt_idが残るため、GPU側でまだ動いているジョブを二重投入する前にhistory/queueを確認してください。

`comfy_nodes/manga_pack/`は追加インストール可能な自作ノードです。正本からコマを抽出、塗り＋線幅を合成、SAM前景マスクからRGBAへ変換、cut/mask/JSONを保存します。ローカルのComfyUI本体にはインストールしていません。同梱のAPI workflowは既存ノードで動き、Dockerイメージには自作ノードも組み込みます。

## 検証

```sh
npm test
npm run check
```

ソース保持、コマ単位のDirty伝播、翻訳・配置の独立性、キャッシュ再開、手修正ロック、エラーログ、履歴復元、ZIP整合性、ルビ/基本禁則処理をテストします。実機検証結果は`docs/validation.md`参照。Canvasは基本的な縦書き・ルビ・禁則・フィットに対応し、全文はDOMの`figcaption`に残ります。特殊な組み文字や商業組版の全ルールを網羅する実装ではありません。
