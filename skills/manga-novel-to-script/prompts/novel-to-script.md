# 小説・あらすじ → 日本語漫画台本 変換プロンプト

小説・プロット本文から、Manga Gitflow の前段入力となる**日本語の漫画台本JSON**を作成する。
この段階では**空間座標（`[x,y,w,h]`）や英語画像プロンプトは生成しない**（後段 `manga-script-pack` の担当）。

---

## 入力情報
- 作品タイトル: `{{TITLE}}`
- 登場人物メモ（任意）: `{{CHARACTER_NOTES}}`
- 参考構造パターン（`patterns.yaml` 等から抽出した参考候補・任意）:
{{PATTERNS_REFERENCE}}
- 小説・シーン本文:
{{NOVEL_TEXT}}

---

## 出力契約（JSONのみ・コードフェンス不要）

```json
{
  "schema_version": "1.0",
  "title": "作品タイトル",
  "characters": [
    {
      "id": "char_a",
      "name": "登場人物名",
      "role": "主人公など",
      "appearance_jp": "日本語での外見・服装・年齢感の特徴",
      "personality_note": "口調・性格のメモ"
    }
  ],
  "pages": [
    {
      "page": 1,
      "scene_name": "場所・時間帯",
      "context_before": "このページ開始時点で読者が知っている前段状況",
      "story_position": {
        "beat": "intro | setup | inciting | escalation | climax | reaction | comedic_turn | cliffhanger | resolution | transition",
        "summary": "このページの物語上の役割",
        "page_end_hook": "次ページへの引き・余韻"
      },
      "pacing_note": "ページ全体のテンポ・情報の出し方",
      "panels": [
        {
          "panel": 1,
          "story_role": "このコマの物語上の機能",
          "context_up_to_here": "直前コマからの状況変化（必要な場合）",
          "panel_scale": "large | medium | small",
          "visual_jp": {
            "shot_hint": "引き | 全身 | バストアップ | アップ | 超アップ | 小物・風景 | なし",
            "angle_hint": "アイレベル | 俯瞰 | あおり | 斜め",
            "characters": [
              {
                "id": "char_a",
                "pose_jp": "日本語での姿勢・視線・手の動き",
                "expression_jp": "日本語での表情・感情ニュアンス"
              }
            ],
            "background_jp": "背景・時間帯・小物の日本語描写",
            "effect_hint": "集中線 / スピード線 / トーン / なし 等"
          },
          "dialogue": [
            {
              "order": 1,
              "speaker": "char_a または narrator",
              "type": "speech | thought | narration",
              "text": "漫画向けの短い日本語セリフ（意図的な改行は\\n）",
              "tone_hint": "小声・動揺 / 丁寧だが距離がある / 枠外モノローグ 等",
              "balloon_shape_hint": "ellipse | thought | box | rounded | double_box | jagged | flash | burst | wavy | dashed | none（任意）",
              "tail_style_hint": "none | triangle | curved | dots | zigzag（任意）"
            }
          ],
          "sfx": [
            {
              "text": "オノマトペ",
              "nuance": "重い衝撃 / 気まずい沈黙 等"
            }
          ],
          "direction_intent": "なぜこのコマ割り・サイズ感・セリフ配分・表情を選んだか"
        }
      ]
    }
  ]
}
```

---

## 翻案の指針（絶対ルールではなく演出の引き出しとして使う）

1. **地の文をそのままナレーションにしない**: 感情や状況のうち、表情・動作・背景小物（看板・手紙・部屋の散らかり・標識等）で見せられるものは `visual_jp` に移し、台詞を軽くする（※画像生成段階では文字分離の契約に従う）。
2. **読者の認知負荷への配慮（仮説目安）**: 説明枠（`narration`）は 1 ページあたり 2 個程度を初期目安にし、連続配置は避ける（※情報過多・圧迫感そのものを狙う演出では例外あり）。
3. **1コマ1変化・テンポと余白の設計**:
   - 標準的には 1 ページあたり **2〜6 コマ**程度を目安に、`large`（見せ場・導入・引き・オチ）と `small`（視線・溜め・反応の切り返し）で強弱を付ける（テンポ重視の掛け合いや連続動作の場面ではさらにコマ数を増やす選択もある）。
   - **めくり（ページ境界）**: ページ末に余韻・疑問・行動の引きを置き、次ページの冒頭（右上）でそれを受けて展開させると視線の流れが自然になる。
   - **無言コマ（`dialogue: []`）**: 緊張の間、感情の余韻、視覚的な衝撃や情景一発で語れる場面では、あえて台詞を置かない。
4. **日本語のみで書く**: `visual_jp`・`direction_intent` はすべて日本語で記述し、英語の画像プロンプトや px/比率座標はこの段階で書かない。
5. **前段の事実関係を保つ**: 小説にある伏線・人物の知識差・展開の順序を勝手に改変しない。
6. **特定作風の適用方針**: シリアス／ドラマ／コメディ等のジャンル傾向は、原作小説のトーンに合わせる。特定の作風プロファイル（例：`skills/manga-style-surreal-gag` 等）が明示的に併用されていない限り、特定の演出癖へ寄せすぎない。
7. **吹き出し・しっぽの演出語彙（任意指定・絶対ルールではない）**: 座標配置は不要だが、感情の質感に応じて `balloon_shape_hint` / `tail_style_hint` を添えると後段の `to-master-skeleton` と `manga-script-pack` にそのまま引き継がれる（`type` と独立して組み合わせ可）。
   * **`balloon_shape_hint`（11種）**: `ellipse`（通常会話）/ `thought`（思考雲）/ `box`（ナレーション・説明四角）/ `rounded`（角丸・端末音・穏やか）/ `double_box`（二重枠・回想・強調説明）/ `jagged`（ギザギザ・怒り・大声・驚き）/ `flash`（フラッシュ・心の叫び・閃き・切迫した焦り）/ `burst`（爆発・絶叫・強い感情発露）/ `wavy`（波線・弱気・震え・不安）/ `dashed`（破線・小声・ひそひそ）/ `none`（枠なし浮き文字）
   * **`tail_style_hint`（5種）**: `none`（なし）/ `triangle`（通常）/ `curved`（カーブ・柔らかい誘導）/ `dots`（思考点々）/ `zigzag`（稲妻・怒号・激しい衝撃）
