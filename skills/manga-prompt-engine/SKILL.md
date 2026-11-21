---
name: manga-prompt-engine
description: Generate and convert visual prompts for manga panels, specialized for both SDXL (local manga lineart assets, uncensored/adult/horror, Danbooru tokens, 4-batch selection, pure lineart without screentones) and Gemini (dialogue/acting, natural language, proprietary-safe full panel composition).
---

# Manga Prompt Engine (SDXL vs Gemini)

Manga Gitflow のコマ演出・ビジュアルプロンプトを生成・最適化するエンジンです。
**「ローカルSDXL（純粋線画素材・成人/ホラー表現・ガチャ選定）」** と **「Gemini（全年齢・演出検討・プロンプト遵守）」** の使い分けとプロンプト変換規約を定めます。

---

## 1. エンジン選定基準

| 項目 | ローカル SDXL (Animagine / Pony) | Gemini (Nano / Banana / Web) |
| :--- | :--- | :--- |
| **得意領域** | **純粋線画素材（透過パーツ）**、成人向け・グロ・怪異・流血 | **全年齢**、複雑な文脈理解、複数人の繊細な表情演技 |
| **表現規制** | **完全無制限**（ローカルRTX 5060 Ti） | **規約あり**（成人向け・過激な怪異/グロは拒絶） |
| **プロンプト書式** | **Danbooruタグ + 厳格なネガティブ** | **自然言語（日本語/英語）+ 文脈演出** |
| **素材性** | トーンなし・背景なし（純白背景で透過切り抜き前提） | 演出確認・全体構図（背景込み） |
| **運用方法** | **`batch_size: 4`** で生成し、ベストな1枚をピックアップ | 1枚ずつプロンプト指示で狙い撃ち |

---

## 2. SDXL 漫画線画特化プロンプト規約 (Pure Lineart Only)

SDXLでは**「スクリーントーンや影すら出さず、純粋な主線（ペン入れ線画・ぬり絵状態）」**を出力し、トーンや着色はPSD・クリスタ側で行います。

### ① ポジティブ必須プリセット (Pure Lineart)
```text
[キャラLoRAトリガー・属性], [ポーズ・表情], pure lineart, clean lineart, delicate fine lineart, ink, outline only, black and white lineart, coloring book style, no shading, no shadows, strict monochrome, flat pure white background, simple background, no background, masterpiece, best quality
```

### ② ネガティブ必須プリセット (Anti-Tone & Anti-Color)
トーン（網点）、影、青色、背景、コマ枠を徹底的に排除します：
```text
(screentone:1.5), (halftone:1.5), (shading:1.4), (shadow:1.4), (greyscale shading:1.4), (crosshatching:1.3), gradients, tone paper, (blue:1.5), (cyan:1.5), (navy:1.5), (blue background:1.5), (sky:1.4), (water:1.4), (colored background:1.5), background, outdoor, scenery, landscape, colored, chromatic, color, sepia, warm tones, red shoes, yellow, peach, skin tones, (panel borders:1.5), (frame:1.5), border lines, comic border, white border, cut line, crop marks, margin lines, chibi, deformed, sd, cartoon, 3d, realistic, photorealistic, heavy shadows, worst quality, low quality, text, speech balloons, watermark, blurry
```

### ③ キャラクター生成の鉄則（背景禁止）
- **NG**: `sitting on wet dark asphalt, night alley, puddle splash` （※背景の青・濃紺が漏れ出す）
- **OK**: `fallen on the ground, sitting, hands on floor, looking up in shock, panicked expression, slightly disheveled hair, wet clothes, pure lineart, no shading, white background`

---

## 3. Gemini 演出プロンプト規約 (Proprietary Context)

Geminiには、シーンの文脈やキャラクターの心理状態を含めた自然言語で指示します（全年齢・安全な表現に限定）。

### テンプレート
```text
Japanese manga style, crisp black and white lineart.
Character: [キャラクター名と外見]
Action & Emotion: [何をしていて、どんな感情で、どこを見ているか]
Framing: [アングル（俯瞰/煽り/クローズアップ）、構図]
Note: Keep the character isolated on a clean pure white background without any dialogue bubbles, panel frames, or background scenery.
```

---

## 4. SDXL 4枚ガチャ選定フロー (`batch_size: 4`)

1. ComfyUIの `EmptyLatentImage` の `batch_size` を `4` に設定。
2. 1回のキューで4枚が同時生成される。
3. **選定基準**:
   - 線の途切れ・潰れがないか
   - 手の指のデッサンが自然か
   - 表情のニュアンスが合っているか
4. ベストな1枚を選び、惜しい部分は `scripts/qwen-edit.mjs` または PSD上で手描き修正。
