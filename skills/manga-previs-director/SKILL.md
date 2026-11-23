---
name: manga-previs-director
description: 3Dプレビズ＋手描き線ガイド（prbz依頼/）から、ローカルComfyUI生成・SAM3人物切り抜き・OpenCVグレースケール＆レベル補正・プレビズ配置合成を一気通貫で回すLangGraphオーケストレーターを起動・管理するスキル。複数ワークフロー（通常生成合成・将来のインペイント修正等）の立ち上げとハンドオフを管理する。
---

# Manga Previs Director (LangGraph ランチャー＆管理スキル)

このスキルは、LLMトークンを無駄に消費せず、**LangGraph オーケストレーター（[scripts/previs_graph.py](file:///c:/works/manga_web_Gitflow/scripts/previs_graph.py)）** と **ローカルブラウザ選択UI** を起動・管理するための運用スキルです。

> **重要**: エージェント自身が生成画像をチャットに読み込んで目視判断したり、選択をチャットで仲介したりする必要はありません。選択・再生成・合成・インペイント送出はすべてローカルWeb UI上のボタン操作で完結します。

---

## 1. ディレクトリ・命名規約

* 作品フォルダ: `examples/<作品名>/`
* キャラクター参照画像（作品フォルダ直下）:
  * キャラシート（QwenVL用）: `<キャラ名>_<色>.png`（例: `好き子_赤.png`）
  * 顔参照（IP-Adapter用）: `<キャラ名>_顔.png`（例: `好き子_顔.png`）
* プレビズ・手描きガイド（`examples/<作品名>/prbz依頼/` 以下）:
  * 全体配置画像: `page<ページ番号>_<コマ番号>_prbz.jpg`（例: `page001_01_prbz.jpg`）
  * キャラ個別ガイド: `page<ページ番号>_<コマ番号>_prbz_<キャラ名>_<色>.jpg`（例: `page001_01_prbz_好き子_赤.jpg`）

対応マテリアル色: `赤`, `青`, `紫`, `緑`, `黄`, `オレンジ(橙)`, `水色(シアン)`, `ピンク(桃)`

---

## 2. ワークフロー一覧と立ち上げ手順

### ワークフローA: プレビズ生成・切り抜き・選択・合成（メイン）

1. **事前素材チェック（任意・高速）**
   ```bash
   python scripts/previs_director.py discover --work <作品名> --panel <panel_id>
   ```
   不足ファイルや色領域未検出がないか確認します。

2. **LangGraph オーケストレーター起動（バックグラウンド実行推奨）**
   ```bash
   python scripts/previs_graph.py run --work <作品名> --panel <panel_id> --variants 4 --port 8788
   ```
   * 既存候補を再利用して選び直し・再合成だけしたい場合: `--resume-existing` を付与
   * テスト（GPU/ComfyUIなし）: `--mock --no-browser` を付与
   * 画角などのサフィックス調整: `--suffix "eye level, medium shot"` や `--char-suffix "好き子=smiling"` を付与

3. **ユーザーへの案内**
   * 起動後、ローカルブラウザで `http://127.0.0.1:8788/` が自動で開きます（チャットにはURLのみ案内してください）。
   * ユーザーはWeb UI上で：
     * 各キャラの候補をラジオボタンで選択
     * 気になるキャラがいればチェックを入れて **「チェックしたキャラを再生成」**
     * **「プレビュー合成（再選択可）」** で確認し、Z順やレベル（黒締め・白飛ばし）を調整
     * **「この選択で合成＆確定完了」** または **「インペイント修正へハンドオフ」** をクリック
   * 完了後、成果物は以下に保存されます：
     * 合成完成画像（白背景）: `build/previs/<作品名>/<panel_id>/final/<panel_id>_composed.png`
     * 合成完成画像（透過RGBA）: `build/previs/<作品名>/<panel_id>/final/<panel_id>_composed_rgba.png`
     * 配置済みキャラ別透過レイヤー: `build/previs/<作品名>/<panel_id>/final/layers/*.png`

### ワークフローB: インペイント／部分修正ワークフロー（拡張用フック）

Web UIで **「インペイント修正へハンドオフ」** が押されると、以下に状態が引き継がれます：
* `build/previs/<作品名>/<panel_id>/handoff_inpaint.json`

今後追加されるインペイント用スクリプト／ComfyUIワークフローは、この `handoff_inpaint.json`（合成済み画像・キャラ別レイヤー・マスク・各キャラのシードと座標）を入力として起動するようここに登録・管理します。

---

## 3. 例外対応（エージェントが介入するケースのみ）

以下の場合のみ、コマンド引数または設定ファイルを調整して再起動してください：
* ComfyUIが起動していない場合 → `http://127.0.0.1:8188` の起動案内
* Z順（前後関係）や位置・拡大率の細かい強制調整が必要な場合 → `scripts/previs_director.py compose --offset "キャラ名=dx:dy:scale" --z-order "..."` を直接実行
* プロンプト方向性（アングルや表情）を変えたい場合 → `--suffix` / `--char-suffix` 付きで再生成
