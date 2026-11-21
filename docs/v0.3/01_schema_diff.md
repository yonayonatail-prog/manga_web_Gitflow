# MangaGitFlow v0.3 設計差分 ① `master.schema.json` 拡張案

状態：確定仕様（未実装・設計承認済） / 対象：`schemas/master.schema.json`、`shared/model.mjs` の `validateMaster`
関連：[② パイプライン仕様](02_pipeline_spec.md) / [③ テスト計画](03_test_plan.md)

---

## 0. 互換性の原則（最優先）

| # | 原則 | 根拠となる既存実装 |
|---|---|---|
| C1 | **追加はすべて任意フィールド**。既存の正本JSONは無変更のまま有効 | 既存スキーマは `additionalProperties` 未指定 |
| C2 | **新フィールドを使わないコマのステージハッシュは1ビットも変えない**。builderを更新しただけで全コマが再生成される事態を防ぐ | `pipeline.py` の `inputs()` は `{'composition': ...} if 'composition' in page` のように存在時のみキーを含めている。同じ書き方に揃える |
| C3 | v0.3機能を使う文書は `schema_version: "1.1"` を必須とする | 旧validatorは `schema_version==='1.0'` を必須にしている（`model.mjs L66`）。旧builderは1.1文書を**明示的に拒否**する。`no_figures` を黙って無視し、人物を生成してしまう事故を防ぐ |
| C4 | Composition Tree（`page.composition`）、コマID、`panel.asset` のロック方式は変更しない | 既存の分割ロジックと読順、ロックアセットを不変維持 |
| C5 | builderは正本へ一切書き込まない。scene asset の Revision 追加は **Studio の承認操作＋Studioコミット**でのみ行う | AGENTS.md 厳格遵守 |
| C6 | JSON Schema と `shared/model.mjs` は同じPRで更新し、判定が一致することをテストで保証する | AGENTS.md |
| C7 | **既存ページの余白0を維持**。レンダリング結果を絶対に変えない | 既存の描画パイプラインとの完全一致 |

---

## 1. バージョン

```diff
- "schema_version": { "const": "1.0" },
+ "schema_version": { "enum": ["1.0", "1.1"] },
```

`shared/model.mjs` に追加する規則：
- `scene_assets`、`background.type: "scene3d"`、`no_figures`、`bleed`、`layers[].clip`、`screen_text`、`page.trim`、`page.bleed_mm` の**どれか1つでも**使っていて `schema_version` が `"1.0"` の場合は、エラー：`v0.3機能の使用には schema_version "1.1" が必要です`
- 1.0から1.1への移行は `schema_version` を書き換えるだけで済む（ほかのデータ変換は不要）

---

## 2. トップレベル：`scene_assets[]`（新設）

```diff
  "properties": {
    ...
    "locales": { ... },
+   "scene_assets": { "type": "array", "maxItems": 200, "items": { "$ref": "#/$defs/scene_asset" } }
  },
```

```jsonc
// $defs に追加
"sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },

"scene_generator": {
  "type": "object",
  "required": ["adapter", "model_version", "params", "seed"],
  "additionalProperties": false,
  "properties": {
    "adapter":        { "$ref": "#/$defs/id" },          // 例: "infinisplat_v1"
    "model_version":  { "type": "string", "minLength": 1, "maxLength": 120 },
    "weights_sha256": { "$ref": "#/$defs/sha256" },      // 任意。重みファイルの同一性
    "params":         { "type": "object" },               // 生成パラメータ（秘密情報は禁止。V-07）
    "seed":           { "type": "integer", "minimum": 0, "maximum": 9007199254740991 }
  }
},

"scene_revision": {
  "type": "object",
  "required": ["scene_rev", "source_sha256", "generator", "artifact_sha256", "artifact_format", "frame_spec", "home_fov_y_deg", "norm_matrix"],
  "additionalProperties": false,
  "properties": {
    "scene_rev":       { "type": "integer", "minimum": 1 },
    "source_sha256":   { "$ref": "#/$defs/sha256" },      // このRevisionを生成したときの元画像
    "generator":       { "$ref": "#/$defs/scene_generator" }, // 生成時点の設定のスナップショット
    "artifact_sha256": { "$ref": "#/$defs/sha256" },      // 正規化済み3DGS(.ply)の内容ハッシュ（不変固定）
    "artifact_format": { "enum": ["3dgs_ply"] },
    "frame_spec":      { "const": "mgf-frame-1" },        // 座標正規化仕様の版
    "home_fov_y_deg":  { "type": "number", "minimum": 10, "maximum": 120 },
    "norm_matrix": {                                      // 座標正規化条件の固定4x4行列（要素16個）
      "type": "array", "minItems": 16, "maxItems": 16,
      "items": { "type": "number" }
    }
  }
},

"scene_asset": {
  "type": "object",
  "required": ["id", "source_image", "generator", "locked", "active_rev", "revisions"],
  "additionalProperties": false,
  "properties": {
    "id":   { "$ref": "#/$defs/id" },
    "name": { "type": "string", "maxLength": 120 },
    "source_image": {
      "type": "object", "required": ["file", "sha256"], "additionalProperties": false,
      "properties": { "file": { "$ref": "#/$defs/asset_path" }, "sha256": { "$ref": "#/$defs/sha256" } }
    },
    "generator":  { "$ref": "#/$defs/scene_generator" },  // 「次に生成するとき」の設定
    "locked":     { "type": "boolean" },                  // Studioで新規作成するときの既定値は true
    "active_rev": { "anyOf": [{ "type": "integer", "minimum": 1 }, { "type": "null" }] },
    "revisions":  { "type": "array", "maxItems": 100, "items": { "$ref": "#/$defs/scene_revision" } },
    "metric_hint": {
      "type": "object", "required": ["meters_per_unit"], "additionalProperties": false,
      "properties": { "meters_per_unit": { "type": "number", "exclusiveMinimum": 0 } }
    }
  }
}
```

---

## 3. コマ：`background` の拡張（`type: "scene3d"`）

```diff
  "background": {
    "type": "object", "required": ["type"],
    "properties": {
-     "type": { "enum": ["school", "tone", "white", "night", "gradient", "image"] },
+     "type": { "enum": ["school", "tone", "white", "night", "gradient", "image", "scene3d"] },
      "prompt": { "type": "string" },
      "file": { "$ref": "#/$defs/asset_path" },
      "composite": { "type": "boolean" },
-     "transform": { "$ref": "#/$defs/transform" }
+     "transform": { "$ref": "#/$defs/transform" },
+     "scene": { "$ref": "#/$defs/scene_background" }
    },
    "allOf": [
      { /* 既存：composite:true のとき file 必須かつ type:image */ },
+     { "if":   { "properties": { "type": { "const": "scene3d" } }, "required": ["type"] },
+       "then": { "required": ["scene"],
+                 "not": { "anyOf": [ { "required": ["file"] }, { "required": ["prompt"] },
+                                     { "required": ["composite"], "properties": { "composite": { "const": true } } } ] } },
+       "else": { "not": { "required": ["scene"] } } }
    ]
  }
```

```jsonc
"scene_camera": {
  "type": "object",
  "required": ["spec", "position", "rotation", "fov_y_deg"],
  "additionalProperties": false,
  "properties": {
    "spec":      { "const": "mgf-camera-1" },
    "position":  { "type": "array", "minItems": 3, "maxItems": 3,
                   "items": { "type": "number", "minimum": -1000, "maximum": 1000 } },
    "rotation":  { "type": "array", "minItems": 4, "maxItems": 4,
                   "items": { "type": "number", "minimum": -1, "maximum": 1 },
                   "description": "単位クォータニオン [x, y, z, w]。w >= 0 に正規化して保存" },
    "fov_y_deg": { "type": "number", "minimum": 10, "maximum": 120 },
    "near":      { "type": "number", "exclusiveMinimum": 0 },
    "far":       { "type": "number", "exclusiveMinimum": 0 }
  }
},

"scene_background": {
  "type": "object",
  "required": ["asset_id", "scene_rev", "camera", "style"],
  "additionalProperties": false,
  "properties": {
    "asset_id":  { "$ref": "#/$defs/id" },
    "scene_rev": { "type": "integer", "minimum": 1 },
    "camera":    { "$ref": "#/$defs/scene_camera" },
    "style": {
      "type": "object", "required": ["id", "seed"], "additionalProperties": false,
      "properties": {
        "id":   { "$ref": "#/$defs/id" },
        "seed": { "type": "integer", "minimum": 0, "maximum": 9007199254740991 }
      }
    },
    "lock": {
      "type": "object", "required": ["file", "sha256"], "additionalProperties": false,
      "properties": { "file": { "$ref": "#/$defs/asset_path" }, "sha256": { "$ref": "#/$defs/sha256" } }
    }
  }
}
```

---

## 4. ぶち抜き演出：`layers[].clip` と `transform.z`

```diff
  "layer": { "type": "object", "required": ["id", "type"], "properties": {
    "id": ..., "type": { "enum": ["background", "character"] }, "character_id": ..., "source": ..., "asset": ...,
-   "transform": { "$ref": "#/$defs/transform" } } },
+   "transform": { "$ref": "#/$defs/transform" },
+   "clip": { "enum": ["panel", "page", "bleed"] } },
+   "allOf": [{ "if": { "properties": { "type": { "const": "background" } } },
+               "then": { "properties": { "clip": { "const": "panel" } } } }] },
```

---

## 5. タチキリ（Bleed / Trim）とページ属性の独立化

```diff
  "page": {
    "type": "object", "required": ["id", "scene_id", "layout_id", "panels"],
    "properties": {
      "id": { "$ref": "#/$defs/id" },
      "scene_id": { "$ref": "#/$defs/id" },
      "composition": { "$ref": "#/$defs/composition" },
      "layout_id": { ... },
      "panels": { ... },
+     "trim": { "$ref": "#/$defs/page_trim" },
+     "bleed_mm": { "type": "number", "minimum": 0, "maximum": 50 }
    }
  }

+ "$defs": {
+   "page_trim": {
+     "type": "object",
+     "required": ["margin_top", "margin_bottom", "margin_inside", "margin_outside"],
+     "additionalProperties": false,
+     "properties": {
+       "margin_top":     { "type": "number", "minimum": 0, "maximum": 500 },
+       "margin_bottom":  { "type": "number", "minimum": 0, "maximum": 500 },
+       "margin_inside":  { "type": "number", "minimum": 0, "maximum": 500 },
+       "margin_outside": { "type": "number", "minimum": 0, "maximum": 500 },
+       "unit":           { "enum": ["px", "mm"], "default": "px" }
+     }
+   }
+ }

  panel.properties:
+   "bleed": { "type": "array", "uniqueItems": true, "maxItems": 4,
+              "items": { "enum": ["top", "right", "bottom", "left"] } }
```

---

## 6. 無人コマ：`no_figures`

```diff
  "panel": {
    "type": "object",
-   "required": ["id", "direction", "visual", "line", "segment", "layout", "background", "dialogue", "asset"],
+   "required": ["id", "direction", "layout", "background", "dialogue"],
+   "allOf": [
+     { "if": { "properties": { "no_figures": { "const": true } }, "required": ["no_figures"] },
+       "then": { "properties": { "layers": { "items": { "properties": { "type": { "const": "background" } } } } } },
+       "else": { "required": ["visual", "line", "segment", "asset"] } }
+   ],
    "properties": {
      ...
+     "no_figures": { "type": "boolean" },
```

---

## 7. 画面内文字：`screen_text[]`

```jsonc
// panel.properties
"screen_text": { "type": "array", "maxItems": 20, "items": { "$ref": "#/$defs/screen_text" } },

// $defs
"screen_text": {
  "type": "object",
  "required": ["id", "text", "anchor"],
  "additionalProperties": false,
  "properties": {
    "id":   { "$ref": "#/$defs/id" },
    "text": { "type": "string", "maxLength": 200 },
    "anchor": { "enum": ["panel", "scene"] },
    "rect":   { "$ref": "#/$defs/balloon_rect" },
    "quad":   { "type": "array", "minItems": 4, "maxItems": 4,
                "items": { "type": "array", "minItems": 3, "maxItems": 3, "items": { "type": "number" } } },
    "rotation":    { "type": "number", "minimum": -180, "maximum": 180 },
    "font_family": { "enum": ["serif", "sans-serif"] },
    "font_size":   { "type": "number", "minimum": 4, "maximum": 240 },
    "color":       { "type": "string" }
  },
  "allOf": [
    { "if": { "properties": { "anchor": { "const": "panel" } } }, "then": { "required": ["rect"] } },
    { "if": { "properties": { "anchor": { "const": "scene" } } }, "then": { "required": ["quad"] } }
  ]
}
```

---

## 8. `shared/model.mjs` 追加検証規則

| ID | 規則 |
|---|---|
| V-01 | v0.3機能を使っているのに `schema_version: "1.0"` ならエラー |
| V-02 | `scene_assets[].id` が一意。`revisions[].scene_rev` が一意で、狭義に増加している |
| V-03 | `active_rev` が `revisions` の中にある。`revisions` が空のときは `null` |
| V-04 | コマの `scene.asset_id` が実在し、`scene_rev` がそのアセットの `revisions` に含まれている |
| V-05 | `camera.rotation` のノルムが1との差1e-3以内で、`w >= 0`。位置・回転は小数6桁以内 |
| V-06 | `near < far` |
| V-07 | `generator.params` のキーに秘密情報（APIキー等）が含まれていたらエラー |
| V-08 | `no_figures: true` のコマに `character` レイヤーがあればエラー |
| V-09 | `bleed` の辺が外周に接している。`page.trim` が定義されている（余白0時はbleed不可） |
| V-10 | `layers[].clip` は `background` レイヤーでは `panel` だけ |
| V-11 | `screen_text` のIDが `dialogue` / `sfx` と重複していない。`anchor: scene` は `scene3d` のコマだけ |
| V-12 | `scene.lock.file` があれば、`sha256` の形式が正しい |
