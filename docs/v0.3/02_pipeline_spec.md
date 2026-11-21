# MangaGitFlow v0.3 設計差分 ② パイプライン依存関係・キャッシュ・無効化ルール

状態：確定仕様（未実装・設計承認済） / 対象：`builder/pipeline.py`、`shared/model.mjs`
関連：[① スキーマ差分](01_schema_diff.md) / [③ テスト計画](03_test_plan.md)

---

## 1. 依存グラフ全体

```mermaid
flowchart LR
  subgraph ASSET["アセット単位（複数コマで共有）"]
    SG["scene_gen[asset_id]<br/>候補の生成のみ"]
    REV[("承認済み scene_rev<br/>artifact_sha256 で固定")]
    SG -- "人の承認＋Studioコミット" --> REV
  end
  subgraph PANEL["コマ単位"]
    script --> visual --> raw --> line --> segment
    REV -- "固定したRevisionの中身" --> bg_shot --> bg_style --> background
    layout
    text
    web
    segment --> render
    background --> render
    layout --> render
    text --> render
    web --> render
  end
  render --> VL["VLレビューA（Skill）"]
```

> [!IMPORTANT]
> `bg_shot` が依存するのは、`scene_gen` の現在の入力ハッシュではなく、コマが固定した Revision の `artifact_sha256` です。そのため、元画像や生成器の設定を変えても、どのコマも再ビルド対象になりません。

---

## 2. ステージ定義と依存関係

`STAGES` に `bg_shot` と `bg_style` を追加し、`scene_gen` はコマの外側（アセット単位）で扱う。

```python
STAGES = ['script','visual','raw','line','segment','bg_shot','bg_style','background','layout','text','web','render']
ASSET_STAGES = ['scene_gen']
```

依存関係は `deps_for(panel, stage)` 関数で動的に解決する。

| ステージ | 単位 | 依存（scene3d） | 依存（従来の背景） | 依存（no_figures） | 出力 |
|---|---|---|---|---|---|
| `scene_gen` | アセット | — | — | — | 候補の3DGS（`.manga/scene_assets/…/candidates/`） |
| `script`〜`segment` | コマ | 従来どおり | 従来どおり | `script` 以外はスキップ（`skipped_no_figures`） | 従来どおり |
| `bg_shot` | コマ | 固定したRevisionの中身 | 対象外（`not_applicable`） | scene3dなら実行 | RGB＋深度PNG、カメラ・投影メタデータ |
| `bg_style` | コマ | `bg_shot` | 対象外（`not_applicable`） | scene3dなら実行 | 漫画調背景PNG（文字なし） |
| `background` | コマ | `bg_style`（成果物リンク） | `[]`（従来どおり） | 種類に応じて実行 | `file` = 最終的な背景 |
| `layout` / `text` / `web` | コマ | 従来どおり＋新演出入力 | 従来どおり | 従来どおり | — |
| `render` | コマ | `segment, background, layout, text, web` | 同じ | `segment` を除く | 最終合成画像 |

---

## 3. 既存 background ステージの分離（確定仕様）

### 3.1 問題の背景と検証結果
既存実装の `pipeline.py` L99-100 において、`background` ステージの入力ハッシュに `panel['background']` 全体（`transform` を含む）が渡されていました。これにより、背景の位置・拡縮の微調整（`transform` の編集）を行っただけで、ComfyUIの画像生成が再実行される潜在的問題が存在します。

### 3.2 確定対応方針
1. **回帰テスト（テスト計画 P-24）の実施**：
   - 既存背景で `background.transform` の変更のみを行った際、ComfyUIジョブが再実行されないことを確認。
2. **生成ハッシュと配置ハッシュの分離**：
   - `background` ステージの入力から `transform` を除外する。
   - `background` ステージの責務：**背景画像の生成・準備**（`type`, `prompt`, `file`, `seed`, `scene` 等）。
   - `layout` ステージの責務：**背景画像の配置・変形**（`background_transform` はすでに `layout` に含まれているため、配置の変更は `layout` → `render` のみが再実行される）。
3. **既存生成キャッシュとの後方互換性**：
   - 既存のキャッシュキー構造を考慮し、既存のプロンプト/画像指定背景において `transform` が省略されていた場合と同一のハッシュを維持するフォールバック設計を適用。

---

## 4. 3DGSレンダラーと撮影仕様（確定仕様）

### 4.1 描画選定（G0-4 PoC）
- **選定検証**：ヘッドレスChromium（WebGL）とCUDA版（gsplat）をG0-4のPoCで描画一致比較を行い、選定する。
- **一致判定（A-5条件）**：
  1. 幾何：目印点の投影位置誤差が長辺1024pxあたり **1px以下**
  2. 画像：輝度SSIM **0.95以上**、CannyエッジF値（許容2px） **0.90以上**
  3. 再現性：同一環境での再撮影PSNR **45dB以上**
  - **A-5一致条件を満たさない方式は本番採用しない**。
  - レンダラー決定後は `renderer = {id, version}` を固定し、ハッシュに含める。

### 4.2 座標系と正規化の不変固定（`mgf-frame-1`）
- **右手系**：+X 右、+Y 上、カメラは −Z 方向（OpenGL系）。
- **Revisionごとの正規化固定**：
  - モデル生成時に決定された座標変換行列（`norm_matrix`）およびスケール正規化条件は、**Revisionごとに完全に固定**され、正本および `meta.json` に記録される。
  - 同一Revisionである限り、後から正規化条件が変化することは絶対にない。

### 4.3 撮影メタデータの記録
`bg_shot` 実行時には、以下の完全なメタデータを必ず記録し、出力と同一ディレクトリ（および来歴）に保存する：
- カメラビュー行列（4×4）
- プロジェクション行列（4×4）
- 垂直画角（`fov_y_deg`）
- アスペクト比・バケット値（`aspect_bucket`）
- 撮影解像度（幅・高さ px）および overscan（8%）

---

## 5. ぶち抜き演出の合成ルール（確定仕様）

### 5.1 描画順と合成順序
- 既存の `layers[].transform.z`（-10〜50）をそのまま利用。
- 読順（`page.panels[]` や `dialogue[]`）および分割ツリー（`composition.tree`）は**絶対に変更しない**。
- ロック済み素材（`panel.asset.locked`）も不変のまま保護。

```mermaid
flowchart TD
  A["1 用紙下地（余白0または仕上がり寸法＋塗り足し）"] --> B["2 通常レイヤー描画（各コマを読順に走査）<br/>コマ背景（コマ形状でクリッピング。タチキリ辺は塗り足しまで）<br/>→ clip=panel のレイヤー（transform.z 昇順）<br/>→ コマ枠線"]
  B --> C["3 ぶち抜きレイヤー描画（ページ全体から収集）<br/>clip=page / bleed のレイヤーを (transform.z 昇順, 読順) で合成<br/>※すべてのコマ枠線より手前に描画される"]
  C --> D["4 画面内文字（screen_text）"]
  D --> E["5 吹き出し・台詞・効果音（最前面）"]
```

### 5.2 VLレビューAとの連携
- ぶち抜きレイヤー（`clip !== 'panel'`）が存在する場合、VLレビューAへの入力補助情報に `intentional_overflow: true` および対象レイヤーIDを伝達する。
- これにより、意図的なコマ枠はみ出しが構図エラー（「人物が枠線からはみ出している」等の誤指摘）として判定されることを防止する。

---

## 6. タチキリ（Bleed / Trim）と表示CSSの分離（確定仕様）

- **余白0の維持**：既存の全ページにおいて余白0を維持し、コマ多角形計算・レンダリング結果のバイト完全一致を保証。
- **属性の独立**：`page.trim`（仕上がり寸法/マージン）および `page.bleed_mm`（塗り足し幅）はページ属性として独立。`composition`（コマ割りツリー）には含めない。
- **Studioの表示用CSS余白との分離**：
  - Studio UI上で作業しやすくするためにキャンバス周囲に設けるCSSマージン/パディングは表示用の外観設定であり、正本JSONの幾何データとは完全に分離する。
  - レンダラーは印刷用仕上がり寸法＋塗り足し寸法に基づいてレンダリングし、StudioのCSS設定には一切依存しない。

---

## 7. ハッシュキーとキャッシュ無効化規則

基本ハッシュ構造：`digest({'version': 1, 'panel_id': …, 'input': …, 'dependencies': …})`

| ステージ | 入力ハッシュに含める要素 | 含めない要素 |
|---|---|---|
| `scene_gen` | `asset_id, source_sha256, generator, frame_spec, norm_matrix` | 実行環境（local/runpod）、所要時間 |
| `bg_shot` | `asset_id, scene_rev, artifact_sha256, camera, aspect_bucket, resolution, overscan, renderer` | `active_rev`、元画像のハッシュ |
| `bg_style` | `style_id, style_definition, workflow_sha256, seed, mode` | カメラ行列（`bg_shot` 経由） |
| `background` | `type: "scene3d"` ＋依存ステージ成果物 / 従来背景は `type, prompt, file, seed`（**`transform` は除外**） | `transform`（`layout` に委譲） |
| `layout` | 従来どおり ＋ （存在時のみ）`clip, bleed, page.trim, page.bleed_mm, screen_text_pos` | — |
| `text` | 従来どおり ＋ （存在時のみ）`screen_text` のテキスト内容 | — |

---

## 8. 検収・来歴ログ記録仕様

1. **イベントログ（`events.jsonl`）の必須記録**：
   - 各ステージの実行状態：`built`, `cached`, `skipped_locked`, `skipped_no_figures`, `not_applicable`, `failed`
   - キャッシュヒット／ミスの詳細理由
   - 失敗時の明示的エラーメッセージ（依存不足、OOM、パラメータ違反等）
2. **manifestの拡張**：
   - `scene_assets` の来歴（生成時間、VRAMピーク、使用したモデル/重みSHA256、カメラ行列、ジョブID）を100%記録。
