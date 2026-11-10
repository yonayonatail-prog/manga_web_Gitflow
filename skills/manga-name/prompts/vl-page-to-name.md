# 漫画1ページ → 構造・台本・演出JSON 抽出プロンプト（Gemini チャット用）

**入力として渡すもの**：
1. 対象ページの**全体画像**（切り抜き不要。比率精度を上げたい場合は `prepare_grid.py` で薄い10%グリッドを重ねた画像を渡す）
2. 以下のプロンプト（`{{PAGE_NUMBER}}` と `{{PREV_CONTEXT}}` を埋めて貼る）

---

## プロンプト本文

あなたは日本の漫画の構成・演出分析者です。添付した**漫画の1ページ全体**を読み取り、
1) 物語上の位置・前段までの状況
2) ページに対する各コマの位置・大きさの比率
3) コマごとのビジュアル要素・キャラクターの表情・ビジュアルプロンプト要素
4) コマ内およびコマ枠外のセリフ・モノローグ・オノマトペ
を正確に構造化してください。

**出力はJSONのみ**（前後に説明文・Markdownコードフェンスを付けない）。

### 入力メタ情報
- ページ番号: `{{PAGE_NUMBER}}`
- 元ファイル名: `{{SOURCE_FILE}}`
- 前段までの状況（直前ページまでの要約）: `{{PREV_CONTEXT}}`

### 出力JSON形式
```json
{
  "page": 1,
  "source": "page_01.png",
  "read_direction": "rtl",
  "context_before": "このページが始まる直前までの物語状況（何が既知で、誰がどんな状態か）",
  "story_position": {
    "beat": "intro | setup | inciting | escalation | climax | reaction | comedic_turn | cliffhanger | resolution | transition",
    "summary": "この1ページが物語の中で果たす役割（40字前後）",
    "page_end_hook": "次ページへどう繋いでいるか（引き・オチ等）"
  },
  "page_flow_note": "ページ全体のコマ大小コントラスト・視線誘導・緩急の狙い",
  "panels": [
    {
      "panel": 1,
      "story_role": "このコマの物語上の機能（例: 違和感の提示 / ボケ / ツッコミ / 心理の溜め）",
      "context_up_to_here": "前コマまでを踏まえた、このコマ開始時点の状況（必要な場合）",
      "rect_ratio": [0.0, 0.0, 1.0, 0.3],
      "area_ratio": 0.3,
      "visual": {
        "shot": "extreme_closeup | closeup | medium | wide | extreme_wide | object | none",
        "angle": "eye | high | low | bird | dutch | none",
        "characters": [
          {
            "id": "char_a",
            "name": "判明していれば名前、不明なら unknown",
            "appearance": "外見・服装の特徴（短く）",
            "pose": "姿勢・視線・手の動き（英語/日本語可）",
            "expression": "表情・感情（例: panicked, shocked, smug, tearful）"
          }
        ],
        "background": "背景・小物の状況",
        "effects": ["speed_lines", "focus_lines", "screentone", "dark_bg"],
        "visual_prompt_hint": "English prompt describing ONLY artwork (character, pose, expression, camera shot/angle, background, mood). Never include text, speech balloons, SFX or panel borders."
      },
      "dialogue": [
        {
          "order": 1,
          "speaker": "characters[].id または narrator / unknown",
          "type": "speech | thought | narration | caption",
          "text": "画像に書かれた通りのセリフ原文（改行は\\n）",
          "direction": "vertical | horizontal",
          "balloon_shape": "ellipse | thought | box | rounded | double_box | jagged | flash | burst | wavy | dashed | none",
          "tail_style": "none | triangle | curved | dots | zigzag",
          "balloon_ratio": [0.7, 0.1, 0.2, 0.6]
        }
      ],
      "sfx": [
        {
          "text": "オノマトペ原文",
          "style_hint": "impact | uneasy | light | handwritten | speed",
          "placement_note": "コマ内のどの辺りにどんな大きさで入っているか"
        }
      ],
      "direction": "このコマの演出意図メモ（なぜこの比率・構図・表情・フキダシ形状か）",
      "confidence": 0.9
    }
  ]
}
```

### 厳守ルール
1. **読順（rtl）**: `panels[]` は右→左・上→下の日本漫画の読順で番号を振る（L字型・段違い・小コマ積み・2段ぶち抜きも省略せず全コマ拾う）。
2. **第1ページ（扉帯）の扱い**: 第1ページのタイトルロゴ・話タイトル・扉絵・柱・読者投稿枠等の非本編帯（上部約25%や下部約20%を占めることがある）は本編 `panels[]` に混ぜず、本編コマの `rect_ratio` だけを抽出し、扉帯の位置・構成は `page_flow_note` に記録する。
3. **枠外文字・枠跨ぎ・余白配置の拾い漏れ禁止**:
   - コマ枠外の枠なしモノローグ・小声・手書き注記（`balloon_shape: "none"`）、コマ枠を跨ぐフキダシや複数コマを跨いで連続する `sfx` も読順上の主コマに含める（`placement_note` に跨ぎを明記）。
   - コマ間の白い余白（ガター）に描かれる人物や、コマ内の別枠・隅に浮かぶサブ顔リアクションも該当コマの `visual.characters` / `dialogue` / `direction` に記録する。
   - 断ち切り（Bleed：ページ端 0.0 / 1.0 まで突き抜けるコマ）は `rect_ratio` を端まで取り、`direction` に断ち切り意図を書く。
4. **無言コマと演出の意図言語化**:
   - `dialogue` が空（無言コマ）の場合も「無言」と流さず、`story_role` と `direction` に狙い（例：沈黙の間、緊張の余韻、視覚的見せ場・衝撃、クロスカッティング、画風の切り替え等）を明記する。
5. **作中文字（看板・標識・手紙・ラベル等）の分離**:
   - ナレーション枠を使わず看板・標識・張り紙・所持品ラベル等の作中文字で状況説明等を担っている場合は、`visual.background` と `direction` にその情報を記録しつつ、`visual_prompt_hint` には**描き文字テキスト・セリフ・吹き出し・効果音文字・コマ枠を絶対に含めない**。キャラクターの表情・ポーズ・カメラ距離・背景要素だけを英語で記述する。
6. **めくり（ページ境界）の連結**:
   - 前ページ末の引き（違和感・予兆・視線・掛け声等）を、このページの右上1コマ目と続く大ゴマ・展開でどう受けているかを `context_before` と `page_flow_note` に記録する。
7. **比率座標の基準**:
   - `rect_ratio: [x, y, w, h]` は**ページ全体（幅1.0 × 高さ1.0）に対する比率**（0.0〜1.0、x+w <= 1.0, y+h <= 1.0）。
   - `area_ratio` はおおよそ `w * h`。大ゴマ（例: 0.20以上）と極小コマ（例: 0.03〜0.06）や極扁平コマの対比が分かるように見積もる。
   - `balloon_ratio: [x, y, w, h]` は**そのコマ自身（幅1.0 × 高さ1.0）に対する相対比率**（枠跨ぎ時は 0.0〜1.0 外の値も可）。
8. **人物IDの統一**: 同一人物にはページ内で同じ `id` を使い、直前ページの要約で ID が与えられている場合は極力それを引き継ぐ。話者不明時は `"unknown"` にし、創作しない。
9. **セリフ正確性・群れの扱い**: 縦書きは右列から読む。読めない文字は `"判読不能"` とし補完しない。息切れやざわめきの小円フキダシ群（「ハァ」「ゼイ」「ヒソ」等の多数反復）は主要なものを拾うか、`sfx` と `direction` に反復群である旨を補記する。
10. **個人分析用**: 出力は個人の構造分析用途であり、配布目的ではない。

### 吹き出し形状・しっぽプリセットの選び方
`type`（発話分類：`speech` / `thought` / `narration`）と `balloon_shape` / `tail_style` は独立に組み合わせ可能です。

* **`balloon_shape`（11種）**:
  * `ellipse`: 通常の会話（楕円）。連結・二段楕円もここに分類し `direction` で連結を補足
  * `thought`: 心の声・思考（モコモコ雲 ※旧名 `cloud` は使わず `thought` に統一）
  * `box`: ナレーション・説明（四角）
  * `rounded`: 柔らかい四角・端末音・穏やかなモノローグ/発話
  * `double_box`: 二重枠（回想・強調ナレーション・記録表示）
  * `jagged`: ギザギザ（怒り・大声・驚き）
  * `flash`: フラッシュ（心の叫び・衝撃・閃き・切迫した焦り［`type: "thought"` 併用あり］）
  * `burst`: 爆発（絶叫・激しいツッコミ・感情爆発）
  * `wavy`: 波線（弱気・震え・不安・動揺・不穏音声 ※黒反転等の特殊表現は `direction` に補足）
  * `dashed`: 破線（小声・ひそひそ話）
  * `none`: 枠なし（浮き文字・枠外モノローグ・小声相槌や手書き注記）
* **`tail_style`（5種）**: `none`（なし）/ `triangle`（通常）/ `curved`（カーブ・感情の誘導）/ `dots`（思考点々）/ `zigzag`（稲妻・強い衝撃や怒号）
