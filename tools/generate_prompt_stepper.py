#!/usr/bin/env python3
"""
tools/generate_prompt_stepper.py
Manga Gitflow: Gemini コマ画像プロンプト・ステッパー HTML 生成ツール

master JSON（台本・ネーム）とキャラシート画像から、
Gemini Web UI 向けの「手動コピペ特化型プロンプトステッパー HTML」を生成します。

特徴:
- キャラシート画像を Base64 で HTML に完全内蔵（単体ファイルでどこでも動作）
- 「🖼️ キャラシート画像をコピー」ボタン（Clipboard API で画像 Blob を直接コピー -> Gemini で Ctrl+V するだけ）
- 「📋 プロンプトをコピー」ボタン & 「コピーして完了 -> 次へ」ボタン
- キーボードショートカット（[1][2]: 画像コピー, [C]: プロンプトコピー, [N]: 次へ, 矢印キー移動）
- 話数切り替え・ページ絞り込み・未完了コマジャンプ・進捗保持（localStorage）
"""

import argparse
import base64
import json
import os
import re
import sys
from pathlib import Path

DEFAULT_EP1 = "examples/psd/ep1/ep01_master_rev1.json"
DEFAULT_EP2 = "examples/psd/ep2/ep02_master.json"
DEFAULT_OUT = "build/panel-prompts/worldpsd/prompt_stepper.html"

SHOT_LABELS = {
    "wide": "ロングショット（全身と周囲の空間・立ち位置関係がしっかり分かる引き構図）",
    "medium": "バストアップ／ミディアムショット（胸元〜頭頂部を中心に、顔の演技と上半身・手の芝居を見せる構図）",
    "closeup": "クローズアップ（顔・視線・重要な表情変化や手元の感情を強く切り取る構図）",
    "extreme_closeup": "表情の極端なアップ（目元・口元など微細な感情変化を際立たせる構図）",
    "full": "フルボディショット（頭頂部から足元まで全身のシルエットと動きを見せる構図）",
    "low_angle": "あおり／ローアングル（見上げ、迫力・緊張感・決意を強調する構図）",
    "overhead": "俯瞰／ハイアングル（やや上から見下ろし、状況の広がりや距離感を見せる構図）",
    "dynamic": "斜め／ダイナミック（画面を傾け、動き・スピード感・勢いを出す構図）",
    "establishing": "状況説明ショット（全体の舞台と状況を広く示す構図）",
}

def find_char_sheet(char_id, search_dirs):
    """キャラシート画像を探してパスを返す"""
    candidates = [
        f"build/characters/{char_id}/sheet_py.png",
        f"build/characters/{char_id}/sheet.png",
        f"build/characters/{char_id}/sheet.jpg",
        f"examples/psd/{char_id}/sheet_py.png",
        f"examples/BACK_TO_SHIBUYA/{char_id}/sheet_py.png",
        f"examples/kurorekishi/{char_id}.png",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    for sdir in search_dirs:
        p = Path(sdir)
        if not p.is_dir():
            continue
        for ext in ["png", "jpg", "jpeg", "webp"]:
            matches = list(p.glob(f"**/{char_id}*sheet*.{ext}")) + list(p.glob(f"**/{char_id}.{ext}"))
            if matches:
                return str(matches[0])
    return None

def encode_image_base64(path):
    """画像ファイルを Base64 Data URI に変換"""
    if not path or not os.path.isfile(path):
        return None
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    mime = "image/png" if ext == "png" else "image/jpeg" if ext in ["jpg", "jpeg"] else "image/webp"
    with open(path, "rb") as f:
        data = f.read()
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"

def extract_aspect_label(panel):
    layout = panel.get("layout", {})
    rect = layout.get("rect", {})
    w = rect.get("w", 1)
    h = rect.get("h", 1)
    vis = panel.get("visual", {})
    vw = vis.get("width")
    vh = vis.get("height")
    if vw and vh:
        ratio = vw / vh
        px_desc = f"{vw}×{vh}px"
    else:
        ratio = w / h if h else 1
        px_desc = "レイアウト枠"

    if ratio >= 1.6:
        return f"横長 16:9〜21:9 相当（{px_desc}）"
    elif ratio >= 1.2:
        return f"横長 4:3〜3:2 相当（{px_desc}）"
    elif ratio >= 0.85:
        return f"正方形 1:1 相当（{px_desc}）"
    elif ratio >= 0.65:
        return f"縦長 3:4 相当（{px_desc}）"
    else:
        return f"縦長 9:16 相当（{px_desc}）"

def format_panel_prompt(master, page, panel, prev_panel, next_panel, char_catalog, available_sheets, episode_num, episode_title):
    """Gemini 向けのプロンプト本文を組み立てる"""
    visual = panel.get("visual", {})
    bg = panel.get("background", {})
    char_id = visual.get("character", "")
    shot = visual.get("shot", "medium")
    shot_text = SHOT_LABELS.get(shot, shot)
    aspect_label = extract_aspect_label(panel)
    direction = panel.get("direction", "")

    # 登場人物の抽出（主役＋会話スピーカー）
    present_char_ids = []
    if char_id and char_id not in ["unknown", "system", "narrator"]:
        present_char_ids.append(char_id)
    for d in panel.get("dialogue", []):
        spk = d.get("speaker")
        if spk and spk not in ["unknown", "system", "narrator"] and spk not in present_char_ids:
            present_char_ids.append(spk)

    # シートが存在するキャラ
    sheet_chars = [cid for cid in present_char_ids if cid in available_sheets]

    lines = []
    lines.append("日本の商業モノクロ漫画の「1コマ完成原稿（背景込み）」を1枚だけ生成してください。")
    page_num = page.get("page_number", page.get("id", "").replace("page_", ""))
    lines.append(f"場面：{episode_title} / P{page_num} コマ{panel.get('id', '')}（{direction.split(']')[0].lstrip('[') if ']' in direction else 'コマ演出'}）")

    # キャラシート使用ガイド（シートがある場合）
    if sheet_chars:
        char_names = [char_catalog.get(cid, {}).get("name", cid) for cid in sheet_chars]
        lines.append("【★添付キャラシートの使い方（棒立ちコピー厳禁・演技最優先）】")
        lines.append(f"- 添付画像は『{'／'.join(char_names)}』の外見デザイン資料（公式設定資料）です。")
        lines.append("- **キャラシートの直立ポーズ・正面顔・複数図の並べ方・枠線は絶対にそのままコピーしないでください。**")
        lines.append("- キャラクターの服装・髪型・顔パーツの特徴だけをシートから厳密に引き継ぎつつ、姿勢・体の傾き・手足の動き・カメラ角度・表情は**下の演技指示どおりに大胆に描き直してください**。")
    else:
        lines.append("【キャラクター統一（テキスト指定）】")
        lines.append("- 添付シートがないキャラクターは、下の【登場人物と演技指示】の固定外見を厳密に守って統一して描いてください。")

    lines.append("")
    lines.append("【カメラ・構図・画風】")
    lines.append(f"- 画風：{master.get('style', {}).get('visual', 'Gペンの強弱ある明瞭な黒インク主線、メリハリのある黒ベタ、均一な網点スクリーントーンで仕上げた現代日本の商業漫画調（原則モノクロ白黒）')}。")
    lines.append(f"- 画角：{shot_text}")
    lines.append(f"- 画面比率の目安：{aspect_label}")
    if direction:
        lines.append(f"- 演出意図：{direction}")

    if len(present_char_ids) > 1:
        names_str = ", ".join([char_catalog.get(cid, {}).get("name", cid) for cid in present_char_ids])
        lines.append(f"- **複数キャラ同席（重要）**：このコマには {names_str} の{len(present_char_ids)}人が登場します。1人だけ抜けないよう、位置関係・掛け合いで全員を描き分けてください。")

    lines.append("")
    lines.append("【登場人物と演技指示（生き生きと動かす）】")
    if not present_char_ids:
        # 人物なし（情景・背景のみ）
        lines.append("● （人物なし／情景・背景・小物アップのコマ）")
    else:
        for cid in present_char_ids:
            cinfo = char_catalog.get(cid, {})
            cname = cinfo.get("name", cid)
            cprompt = cinfo.get("prompt", "外見設定を維持")
            has_sheet = cid in available_sheets
            tag = "【添付キャラシートあり・外見厳守】" if has_sheet else "【テキスト指定・外見厳守】"
            lines.append(f"● {cname}（{cid}） {tag}")
            lines.append(f"  - 固定外見：{cprompt}")
            if cid == char_id:
                # 主役のポーズ・表情
                pose = visual.get("pose", "")
                expr = visual.get("expression", "")
                if pose:
                    lines.append(f"  - ★このコマでの動き・姿勢（演技）：{pose}")
                if expr:
                    lines.append(f"  - ★このコマでの表情・目線：{expr}")
            else:
                lines.append("  - ★このコマでの演技：会話相手として自然な姿勢・表情で同席")

    # セリフ・空気感（※文字は描かない指示）
    dialogues = panel.get("dialogue", [])
    if dialogues:
        lines.append("")
        lines.append("【この瞬間の空気・会話のニュアンス（※文字・吹き出し・UI文字列は絶対に描かず、表情と仕草の参考にだけ使う）】")
        for d in dialogues:
            spk = char_catalog.get(d.get("speaker"), {}).get("name", d.get("speaker", "話者"))
            txt = d.get("text", "").replace("\n", " ")
            lines.append(f"  - {spk}の台詞イメージ：「{txt}」")
    elif panel.get("isSilent", False) or not dialogues:
        lines.append("")
        lines.append("【この瞬間の空気（※無言コマ）】")
        lines.append("  - セリフのない無言の「間」。キャラクターの表情・姿勢・空気感の落差を際立たせる。")

    # 背景・空間演出
    bg_type = bg.get("type", "image")
    bg_prompt = bg.get("prompt", "")
    lines.append("")
    if bg_type == "white":
        lines.append("【背景・空間演出（白背景・急冷／抜きの間）】")
        lines.append("- 背景の描き込みは省き、**完全な純白の余白（白抜き）**にしてキャラクターの表情・違和感・緊張の間だけを際立たせる。")
    elif bg_type == "tone":
        lines.append("【背景・空間演出（スクリーントーン心理背景）】")
        lines.append("- 具体的な背景建物や家具は省き、**網点スクリーントーン（または心情に合う縦線・グラデーション・集中線）**のみを背景にしてキャラクターの心理・空気感を強調する。")
    else:
        lines.append("【背景・空間演出（背景込みの1コマ絵）】")
        lines.append(f"- 舞台：{bg_prompt or 'シーンに合わせた室内または路地の背景'}")
        lines.append("- 人物と背景を同じGペン線画・網点スクリーントーンのトーン感で自然になじませ、奥行きの馴染んだ1枚の完成漫画コマにする。")
        lines.append("- **重要**：看板・プレート・端末UI・スマホ画面・本等が登場する場合も、**読める日本語・英語・文字は絶対に描き込まない**（無地の板、光る枠、読めない抽象線のみにする）。")

    # 連続性
    lines.append("")
    lines.append("【前後の連続性】")
    if prev_panel:
        prev_dir = prev_panel.get("direction", "")
        lines.append(f"- 直前のコマ：{prev_dir.split('/')[0].strip() if prev_dir else '前のコマ'}")
    if next_panel:
        next_dir = next_panel.get("direction", "")
        lines.append(f"- 次のコマへの流れ：{next_dir.split('/')[0].strip() if next_dir else '次のコマ'}")

    # 添付リファレンス画像（3Dプリビズ / 手描きラフ / 既存画像）
    enabled_refs = [r for r in panel.get("reference_assets", []) if isinstance(r, dict) and r.get("enabled") is True and r.get("purpose") != "control"]
    if enabled_refs:
        lines.append("")
        lines.append("【コマ参照画像（3Dプリビズ・手描きラフ）】")
        for idx, ref in enumerate(enabled_refs, start=1):
            role = ref.get("role") or ref.get("purpose")
            origin = ref.get("origin") or "image"
            fname = Path(str(ref.get("path", ref.get("id", "")))).name
            ch = f" / 人物: {ref['character_id']}" if ref.get("character_id") else ""
            lines.append(f"  {idx}. [{origin} / {role}{ch}] {fname}")
        if any(r.get("origin") == "blender" for r in enabled_refs):
            lines.append("  ※3Dプリビズの人物識別色は位置・遮蔽判定用であり、作画カラーに使わずモノクロ漫画原稿として描くこと。")

    # 禁止事項
    lines.append("")
    lines.append("【厳守・禁止事項】")
    lines.append("- **吹き出し、セリフ文字、モノローグ枠、効果音文字（オノマトペ）、ルビ、ページ番号、コマの外枠線、三面図の区切り線・ラベル文字は一切描かないこと。**")
    lines.append("- 1枚絵の枠いっぱいにシーンを描き、キャラクターの上下に余白の吹き出しスペースを少し意識しつつも漫画枠は描かない。")

    return "\n".join(lines)

def build_stepper_html(all_panels, char_sheets_b64, char_catalog, title="WORLD.psd Gemini コマ画像プロンプト・ステッパー"):
    panels_json = json.dumps(all_panels, ensure_ascii=False)
    sheets_json = json.dumps(char_sheets_b64, ensure_ascii=False)
    catalog_json = json.dumps(char_catalog, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
  <style>
    :root {{
      --bg: #f3f5f8;
      --surface: #ffffff;
      --border: #d8dee6;
      --text: #1c2430;
      --muted: #5b6778;
      --accent: #1d4ed8;
      --accent-hover: #1e40af;
      --accent-soft: #eff6ff;
      --ok: #15803d;
      --ok-soft: #dcfce7;
      --warn: #b45309;
      --warn-soft: #fef3c7;
      --danger: #b91c1c;
      --danger-soft: #fee2e2;
      --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, "Noto Sans Mono CJK JP", monospace;
      --sans: system-ui, -apple-system, "Segoe UI", "Hiragino Kaku Gothic ProN", "Yu Gothic UI", Meiryo, sans-serif;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 16px;
      background: var(--bg);
      color: var(--text);
      font-family: var(--sans);
      line-height: 1.5;
    }}
    .app {{
      max-width: 980px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px 16px;
      box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }}
    header.top {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }}
    h1 {{ font-size: 1.15rem; margin: 0; font-weight: 800; }}
    .subtitle {{ font-size: 0.82rem; color: var(--muted); margin-top: 2px; }}
    .header-actions {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
    .gemini-link {{
      display: inline-flex; align-items: center; gap: 6px;
      padding: 7px 14px; font-size: 0.85rem; font-weight: 700;
      color: var(--accent); background: var(--accent-soft);
      border: 1px solid #bfdbfe; border-radius: 8px; text-decoration: none;
    }}
    .gemini-link:hover {{ background: #dbeafe; }}

    .controls {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 10px;
      align-items: end;
    }}
    .field label {{
      display: block; font-size: 0.76rem; font-weight: 700; color: var(--muted); margin-bottom: 4px;
    }}
    select, input[type="text"], textarea {{
      width: 100%; font: inherit; font-size: 0.9rem; padding: 7px 10px;
      border: 1px solid var(--border); border-radius: 8px; background: #fff; color: var(--text);
    }}
    select:focus, textarea:focus {{ outline: 2px solid #93c5fd; border-color: var(--accent); }}
    .seg {{
      display: flex; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: #f8fafc;
    }}
    .seg button {{
      flex: 1; border: 0; background: transparent; padding: 8px; font: inherit;
      font-size: 0.84rem; font-weight: 700; color: var(--muted); cursor: pointer;
    }}
    .seg button.active {{ background: var(--accent); color: #fff; }}

    .progress-summary {{
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px;
      margin-bottom: 8px; font-size: 0.82rem; font-weight: 700; color: var(--muted);
    }}
    .progress-track {{
      height: 8px; border-radius: 999px; background: #e2e8f0; overflow: hidden; margin-bottom: 10px;
    }}
    .progress-fill {{ height: 100%; background: var(--ok); transition: width 0.2s ease; }}

    .page-groups {{ display: flex; flex-direction: column; gap: 6px; max-height: 140px; overflow-y: auto; padding-right: 4px; }}
    .page-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }}
    .page-label {{
      font-size: 0.74rem; font-weight: 800; color: var(--muted); min-width: 44px;
    }}
    .step-chip {{
      border: 1px solid var(--border); background: #f8fafc; color: var(--muted);
      border-radius: 999px; padding: 3px 9px; font-size: 0.75rem; font-weight: 700;
      cursor: pointer; display: inline-flex; align-items: center; gap: 3px;
    }}
    .step-chip.done {{ background: var(--ok-soft); border-color: #86efac; color: var(--ok); }}
    .step-chip.current {{
      background: var(--accent); border-color: var(--accent); color: #fff;
      box-shadow: 0 0 0 2px #bfdbfe;
    }}

    .step-head {{
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 10px;
    }}
    .step-title {{ font-size: 1.15rem; font-weight: 800; }}
    .step-badges {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
    .step-counter {{
      font-size: 0.82rem; font-weight: 700; color: var(--muted); background: #f1f5f9;
      padding: 3px 10px; border-radius: 999px;
    }}

    /* リファレンス画像カード */
    .ref-banner {{
      display: flex; flex-direction: column; gap: 10px; padding: 12px; border-radius: 8px;
      background: var(--accent-soft); border: 1px solid #bfdbfe; margin-bottom: 12px;
    }}
    .ref-banner.has-missing {{ background: var(--warn-soft); border-color: #fcd34d; }}
    .ref-header {{ display: flex; justify-content: space-between; align-items: center; font-size: 0.86rem; }}
    .ref-cards {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 10px;
    }}
    .char-card {{
      display: flex; align-items: center; gap: 10px; background: #fff;
      padding: 8px 10px; border-radius: 8px; border: 1px solid #cbd5e1;
      box-shadow: 0 1px 2px rgba(0,0,0,0.03);
    }}
    .char-thumb {{
      width: 54px; height: 54px; border-radius: 6px; object-fit: cover;
      background: #e2e8f0; border: 1px solid #cbd5e1; flex-shrink: 0; cursor: pointer;
    }}
    .char-thumb:hover {{ transform: scale(1.05); transition: transform 0.15s; }}
    .char-info {{ flex: 1; min-width: 0; }}
    .char-name {{ font-weight: 800; font-size: 0.92rem; margin-bottom: 2px; }}
    .char-status {{ font-size: 0.74rem; color: var(--muted); }}
    .btn-copy-img {{
      background: #0284c7; color: #fff; border: 0; padding: 7px 12px;
      border-radius: 6px; font-weight: 700; font-size: 0.82rem; cursor: pointer;
      display: inline-flex; align-items: center; gap: 5px; flex-shrink: 0;
    }}
    .btn-copy-img:hover {{ background: #0369a1; }}
    .btn-copy-img:active {{ transform: scale(0.97); }}

    .badge {{
      display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 0.75rem;
      font-weight: 700; background: rgba(255,255,255,0.9); border: 1px solid rgba(0,0,0,0.1);
    }}
    .badge-ok {{ color: var(--ok); border-color: #86efac; background: var(--ok-soft); }}
    .badge-warn {{ color: var(--warn); border-color: #fcd34d; background: #fffbeb; }}

    .context-strip {{
      font-size: 0.82rem; color: #334155; background: #f8fafc; border: 1px solid #e2e8f0;
      border-radius: 8px; padding: 8px 10px; margin-bottom: 10px;
    }}
    .save-row {{
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
      background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 8px; padding: 7px 10px; margin-bottom: 10px;
      font-size: 0.8rem;
    }}
    .path-code {{
      font-family: var(--mono); font-size: 0.82rem; background: rgba(255,255,255,0.9);
      padding: 2px 7px; border-radius: 5px; border: 1px solid rgba(0,0,0,0.12);
    }}

    textarea.prompt-box {{
      font-family: var(--mono); font-size: 0.82rem; line-height: 1.55;
      min-height: 340px; resize: vertical; background: #fcfdff;
    }}
    .actions-main {{
      display: grid; grid-template-columns: 1fr 2fr; gap: 10px; margin-top: 12px;
    }}
    @media (max-width: 560px) {{ .actions-main {{ grid-template-columns: 1fr; }} }}
    .btn {{
      border: 1px solid var(--border); background: #fff; color: var(--text);
      padding: 10px 14px; border-radius: 8px; font: inherit; font-size: 0.9rem; font-weight: 700;
      cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 6px; white-space: nowrap;
    }}
    .btn:hover {{ background: #f8fafc; }}
    .btn:disabled {{ opacity: 0.45; cursor: not-allowed; }}
    .btn-primary {{ background: var(--accent); border-color: var(--accent); color: #fff; font-size: 0.98rem; padding: 12px 16px; }}
    .btn-primary:hover {{ background: var(--accent-hover); }}
    .btn-sm {{ padding: 5px 9px; font-size: 0.78rem; font-weight: 600; }}
    .actions-sub {{
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
      margin-top: 10px; padding-top: 10px; border-top: 1px solid #eef2f6;
    }}
    .actions-sub-group {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
    .shortcut-hint {{ font-size: 0.75rem; color: var(--muted); }}

    details.sheet-guide summary {{ cursor: pointer; font-weight: 700; font-size: 0.88rem; user-select: none; }}
    .sheet-table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 0.8rem; }}
    .sheet-table th, .sheet-table td {{ border-bottom: 1px solid #eef2f6; padding: 6px 8px; text-align: left; vertical-align: top; }}
    .sheet-table th {{ color: var(--muted); font-size: 0.75rem; }}

    .toast {{
      position: fixed; bottom: 20px; right: 20px; background: #111827; color: #fff;
      padding: 10px 18px; border-radius: 8px; font-size: 0.88rem; font-weight: 700;
      box-shadow: 0 8px 24px rgba(0,0,0,0.25); opacity: 0; transform: translateY(8px);
      pointer-events: none; transition: opacity 0.16s ease, transform 0.16s ease; z-index: 999;
    }}
    .toast.show {{ opacity: 1; transform: translateY(0); }}
    .toast.warn {{ background: #b45309; }}

    /* サムネイルモーダル */
    .modal-overlay {{
      display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.7);
      align-items: center; justify-content: center; z-index: 1000; padding: 20px;
    }}
    .modal-overlay.open {{ display: flex; }}
    .modal-img {{ max-width: 90vw; max-height: 90vh; border-radius: 8px; box-shadow: 0 10px 30px rgba(0,0,0,0.5); }}
  </style>
</head>
<body>
  <div class="app">
    <header class="card top">
      <div>
        <h1>{title}</h1>
        <div class="subtitle">キャラシート画像＆プロンプトをワンクリックでコピーして Gemini に貼り付けられます（規約完全準拠・安全手動運用）</div>
      </div>
      <div class="header-actions">
        <a class="gemini-link" href="https://gemini.google.com/app" target="_blank" rel="noopener noreferrer">Gemini Web を開く ↗</a>
      </div>
    </header>

    <section class="card controls">
      <div class="field">
        <label>話数</label>
        <div class="seg" id="epSeg" role="group" aria-label="話数選択"></div>
      </div>
      <div class="field">
        <label for="pageFilter">ページ絞り込み</label>
        <select id="pageFilter">
          <option value="all">全ページ</option>
          <option value="todo">未完了コマのみ</option>
        </select>
      </div>
      <div class="field">
        <label>クイック移動</label>
        <button type="button" class="btn btn-sm" id="jumpNextTodoBtn" style="width:100%;padding:8px;">次の未完了コマへジャンプ →</button>
      </div>
    </section>

    <section class="card">
      <div class="progress-summary">
        <span id="epProgressText">進捗：0 / 0</span>
        <span id="totalProgressText">全体合計：0 / 0</span>
      </div>
      <div class="progress-track"><div class="progress-fill" id="progressFill" style="width:0%"></div></div>
      <div class="page-groups" id="stepsBar"></div>
    </section>

    <main class="card">
      <div class="step-head">
        <div class="step-title" id="stepTitle">—</div>
        <div class="step-badges">
          <span class="badge" id="aspectBadge">—</span>
          <span class="step-counter" id="stepCounter">0 / 0</span>
        </div>
      </div>

      <!-- キャラシート添付ガイド ＆ コピーボタン -->
      <div class="ref-banner" id="refBanner">
        <div class="ref-header">
          <strong>📎 Gemini へ添付するキャラシート（Ctrl+V で直接ペースト可能！）</strong>
          <span class="badge" id="bgTypeBadge">背景：—</span>
        </div>
        <div class="ref-cards" id="refCards"></div>
      </div>

      <div class="context-strip" id="contextStrip">—</div>

      <div class="save-row">
        <div>
          💾 推奨ファイル名：<code class="path-code" id="saveNameCode">panel.jpg</code>
          <span style="color:var(--muted);">（ダウンロード後の整理用）</span>
        </div>
        <button type="button" class="btn btn-sm" id="copySaveNameBtn">ファイル名コピー</button>
      </div>

      <textarea id="promptBox" class="prompt-box" spellcheck="false"></textarea>

      <div class="actions-main">
        <button type="button" class="btn" id="copyBtn">📋 プロンプトをコピー [C]</button>
        <button type="button" class="btn btn-primary" id="copyNextBtn">📋 コピーして完了 → 次へ [N]</button>
      </div>

      <div class="actions-sub">
        <div class="actions-sub-group">
          <button type="button" class="btn btn-sm" id="prevBtn">← 前へ [←]</button>
          <button type="button" class="btn btn-sm" id="nextBtn">スキップして次へ [→]</button>
          <button type="button" class="btn btn-sm" id="toggleDoneBtn">✓ 完了切替 [Space]</button>
        </div>
        <div class="actions-sub-group">
          <span class="shortcut-hint">キー: [1][2] 画像コピー / [C] プロンプトコピー / [N] 完了して次 / [←][→] 移動</span>
          <button type="button" class="btn btn-sm" id="resetPromptBtn">本文戻す</button>
          <button type="button" class="btn btn-sm" id="resetProgressBtn">進捗リセット</button>
        </div>
      </div>
    </main>

    <details class="card sheet-guide">
      <summary>📂 登録キャラクター＆外見設定一覧</summary>
      <table class="sheet-table" id="sheetTable"></table>
    </details>
  </div>

  <div class="toast" id="toast">コピーしました</div>
  <div class="modal-overlay" id="modalOverlay"><img class="modal-img" id="modalImg" alt="拡大表示" /></div>

  <script>
    const ALL_PANELS = {panels_json};
    const CHAR_SHEETS = {sheets_json};
    const CHAR_CATALOG = {catalog_json};

    const STORAGE_KEY = 'manga-gitflow-stepper-v3';
    let state = {{
      episode: ALL_PANELS[0]?.episode || 1,
      pageFilter: 'all',
      stepIdx: 0,
      doneMap: {{}},
    }};

    try {{
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) {{
        const parsed = JSON.parse(saved);
        if (parsed.doneMap) state.doneMap = parsed.doneMap;
        if (parsed.episode) state.episode = parsed.episode;
      }}
    }} catch (e) {{ console.warn(e); }}

    function saveState() {{
      try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); }} catch(e) {{}}
    }}

    const els = {{
      epSeg: document.getElementById('epSeg'),
      pageFilter: document.getElementById('pageFilter'),
      jumpNextTodoBtn: document.getElementById('jumpNextTodoBtn'),
      epProgressText: document.getElementById('epProgressText'),
      totalProgressText: document.getElementById('totalProgressText'),
      progressFill: document.getElementById('progressFill'),
      stepsBar: document.getElementById('stepsBar'),
      stepTitle: document.getElementById('stepTitle'),
      aspectBadge: document.getElementById('aspectBadge'),
      stepCounter: document.getElementById('stepCounter'),
      refBanner: document.getElementById('refBanner'),
      refCards: document.getElementById('refCards'),
      bgTypeBadge: document.getElementById('bgTypeBadge'),
      contextStrip: document.getElementById('contextStrip'),
      saveNameCode: document.getElementById('saveNameCode'),
      copySaveNameBtn: document.getElementById('copySaveNameBtn'),
      promptBox: document.getElementById('promptBox'),
      copyBtn: document.getElementById('copyBtn'),
      copyNextBtn: document.getElementById('copyNextBtn'),
      prevBtn: document.getElementById('prevBtn'),
      nextBtn: document.getElementById('nextBtn'),
      toggleDoneBtn: document.getElementById('toggleDoneBtn'),
      resetPromptBtn: document.getElementById('resetPromptBtn'),
      resetProgressBtn: document.getElementById('resetProgressBtn'),
      sheetTable: document.getElementById('sheetTable'),
      toast: document.getElementById('toast'),
      modalOverlay: document.getElementById('modalOverlay'),
      modalImg: document.getElementById('modalImg'),
    }};

    let toastTimer = null;
    function showToast(msg, isWarn = false) {{
      clearTimeout(toastTimer);
      els.toast.textContent = msg;
      els.toast.className = 'toast show' + (isWarn ? ' warn' : '');
      toastTimer = setTimeout(() => {{ els.toast.className = 'toast'; }}, 3000);
    }}

    async function copyText(text) {{
      try {{
        await navigator.clipboard.writeText(text);
        return true;
      }} catch (err) {{
        els.promptBox.select();
        document.execCommand('copy');
        return true;
      }}
    }}

    // 画像をクリップボードにコピー（Base64 -> Blob -> ClipboardItem）
    async function copyImageToClipboard(charId) {{
      const dataUrl = CHAR_SHEETS[charId];
      if (!dataUrl) {{
        showToast(`キャラ「${{charId}}」の画像データがありません`, true);
        return;
      }}
      try {{
        const arr = dataUrl.split(',');
        const mime = arr[0].match(/:(.*?);/)[1];
        const bstr = atob(arr[1]);
        let n = bstr.length;
        const u8arr = new Uint8Array(n);
        while (n--) {{
          u8arr[n] = bstr.charCodeAt(n);
        }}
        const blob = new Blob([u8arr], {{ type: mime }});
        await navigator.clipboard.write([
          new ClipboardItem({{ [mime]: blob }})
        ]);
        const cname = CHAR_CATALOG[charId]?.name || charId;
        showToast(`🖼️「${{cname}}」の画像をコピーしました！Geminiで Ctrl+V してください`);
      }} catch (err) {{
        console.error(err);
        showToast(`画像コピー失敗: ${{err.message}}（サムネイルをドラッグ＆ドロップしてください）`, true);
      }}
    }}

    // エピソードリストの取得
    const episodes = [...new Set(ALL_PANELS.map(p => p.episode))];

    function getEpPanels() {{
      return ALL_PANELS.filter(p => p.episode === state.episode);
    }}

    function getFilteredPanels() {{
      let list = getEpPanels();
      if (state.pageFilter === 'todo') {{
        list = list.filter(p => !state.doneMap[p.key]);
      }} else if (state.pageFilter !== 'all') {{
        const pnum = Number(state.pageFilter);
        list = list.filter(p => p.page === pnum);
      }}
      return list;
    }}

    function initControls() {{
      els.epSeg.innerHTML = '';
      episodes.forEach(ep => {{
        const epPanels = ALL_PANELS.filter(p => p.episode === ep);
        const epTitle = epPanels[0]?.episodeTitle || `第${{ep}}話`;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = `${{epTitle}} (${{epPanels.length}}コマ)`;
        btn.className = ep === state.episode ? 'active' : '';
        btn.addEventListener('click', () => {{
          state.episode = ep;
          state.pageFilter = 'all';
          state.stepIdx = 0;
          updatePageFilterOptions();
          saveState();
          render();
        }});
        els.epSeg.appendChild(btn);
      }});
      updatePageFilterOptions();
    }}

    function updatePageFilterOptions() {{
      const epPanels = getEpPanels();
      const pages = [...new Set(epPanels.map(p => p.page))].sort((a,b)=>a-b);
      const curVal = els.pageFilter.value;
      els.pageFilter.innerHTML = '<option value="all">全ページ</option><option value="todo">未完了コマのみ</option>';
      pages.forEach(p => {{
        const opt = document.createElement('option');
        opt.value = p;
        opt.textContent = `Page ${{p}} のみ`;
        els.pageFilter.appendChild(opt);
      }});
      els.pageFilter.value = pages.includes(Number(curVal)) || curVal === 'todo' ? curVal : 'all';
    }}

    function render() {{
      // 話数セグメントのアクティブ状態
      Array.from(els.epSeg.children).forEach((btn, idx) => {{
        btn.className = episodes[idx] === state.episode ? 'active' : '';
      }});

      const epPanels = getEpPanels();
      const filtered = getFilteredPanels();

      if (filtered.length === 0) {{
        els.stepTitle.textContent = '該当するコマがありません';
        els.promptBox.value = '';
        els.refCards.innerHTML = '';
        els.stepCounter.textContent = '0 / 0';
        return;
      }}

      if (state.stepIdx >= filtered.length) state.stepIdx = filtered.length - 1;
      if (state.stepIdx < 0) state.stepIdx = 0;

      const cur = filtered[state.stepIdx];

      // 進捗表示
      const epDone = epPanels.filter(p => state.doneMap[p.key]).length;
      const totalDone = ALL_PANELS.filter(p => state.doneMap[p.key]).length;
      els.epProgressText.textContent = `進捗：${{epDone}} / ${{epPanels.length}} (${{Math.round(epDone/epPanels.length*100)}}%)`;
      els.totalProgressText.textContent = `全話合計：${{totalDone}} / ${{ALL_PANELS.length}}`;
      els.progressFill.style.width = `${{(epDone / epPanels.length) * 100}}%`;

      // ステップバー描画
      const pageMap = {{}};
      epPanels.forEach(p => {{
        pageMap[p.page] = pageMap[p.page] || [];
        pageMap[p.page].push(p);
      }});
      els.stepsBar.innerHTML = '';
      Object.keys(pageMap).sort((a,b)=>a-b).forEach(pnum => {{
        const row = document.createElement('div');
        row.className = 'page-row';
        const lbl = document.createElement('span');
        lbl.className = 'page-label';
        lbl.textContent = `P${{pnum}}`;
        row.appendChild(lbl);

        pageMap[pnum].forEach(p => {{
          const chip = document.createElement('button');
          chip.type = 'button';
          chip.className = 'step-chip' + (state.doneMap[p.key] ? ' done' : '') + (p.key === cur.key ? ' current' : '');
          chip.textContent = p.panelId.replace(/^p0*/, '');
          chip.addEventListener('click', () => {{
            state.pageFilter = 'all';
            els.pageFilter.value = 'all';
            const idx = filtered.findIndex(x => x.key === p.key);
            if (idx >= 0) state.stepIdx = idx;
            saveState();
            render();
          }});
          row.appendChild(chip);
        }});
        els.stepsBar.appendChild(row);
      }});

      // コマ情報
      els.stepTitle.textContent = `${{cur.episodeTitle}} P${{cur.page}} コマ${{cur.panelId}}`;
      els.aspectBadge.textContent = cur.aspect;
      els.stepCounter.textContent = `${{state.stepIdx + 1}} / ${{filtered.length}}`;
      els.saveNameCode.textContent = cur.saveName;
      els.bgTypeBadge.textContent = `背景：${{cur.bgType === 'white' ? '白抜き' : cur.bgType === 'tone' ? 'トーン' : '背景画'}}`;
      els.contextStrip.textContent = `【演出】${{cur.storyRole || cur.sceneName || 'なし'}}　【セリフ】${{cur.dialogueSummary || '（無言）'}}`;
      els.promptBox.value = cur.prompt;

      // リファレンス画像カードの構築
      els.refCards.innerHTML = '';
      const presentChars = cur.characters || [];
      if (presentChars.length === 0) {{
        els.refCards.innerHTML = '<div style="font-size:0.82rem;color:var(--muted)">このコマには人物指定がありません（背景・小物のみ）</div>';
      }} else {{
        presentChars.forEach((ch, idx) => {{
          const card = document.createElement('div');
          card.className = 'char-card';
          const hasSheet = !!CHAR_SHEETS[ch.id];
          const shortcutKey = idx < 9 ? ` [${{idx+1}}]` : '';

          if (hasSheet) {{
            const img = document.createElement('img');
            img.src = CHAR_SHEETS[ch.id];
            img.className = 'char-thumb';
            img.title = 'クリックで拡大 / ドラッグしてGeminiに貼ることも可能';
            img.addEventListener('click', () => {{
              els.modalImg.src = CHAR_SHEETS[ch.id];
              els.modalOverlay.classList.add('open');
            }});
            card.appendChild(img);
          }}

          const info = document.createElement('div');
          info.className = 'char-info';
          info.innerHTML = `<div class="char-name">${{ch.name}} (${{ch.id}})</div><div class="char-status">${{hasSheet ? '✓ シート内蔵（コピー可）' : '× シートなし（テキスト指定）'}}</div>`;
          card.appendChild(info);

          if (hasSheet) {{
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'btn-copy-img';
            btn.innerHTML = `🖼️ 画像コピー${{shortcutKey}}`;
            btn.addEventListener('click', () => copyImageToClipboard(ch.id));
            card.appendChild(btn);
          }}
          els.refCards.appendChild(card);
        }});
      }}

      els.toggleDoneBtn.textContent = state.doneMap[cur.key] ? '✓ 完了中（解除する）' : '〇 完了にする';
    }}

    // イベントリスナー
    els.copyBtn.addEventListener('click', async () => {{
      await copyText(els.promptBox.value);
      showToast('📋 プロンプトをコピーしました！Geminiに Ctrl+V してください');
    }});

    els.copyNextBtn.addEventListener('click', async () => {{
      const filtered = getFilteredPanels();
      const cur = filtered[state.stepIdx];
      if (!cur) return;
      await copyText(els.promptBox.value);
      state.doneMap[cur.key] = true;
      if (state.stepIdx < filtered.length - 1) {{
        state.stepIdx += 1;
        showToast(`📋 コピー完了＆チェック済 -> 次のコマ（${{filtered[state.stepIdx].panelId}}）へ`);
      }} else {{
        showToast('🎉 この話の最後のコマをコピーしました！');
      }}
      saveState();
      render();
    }});

    els.prevBtn.addEventListener('click', () => {{
      if (state.stepIdx > 0) {{
        state.stepIdx -= 1;
        saveState();
        render();
      }}
    }});

    els.nextBtn.addEventListener('click', () => {{
      const filtered = getFilteredPanels();
      if (state.stepIdx < filtered.length - 1) {{
        state.stepIdx += 1;
        saveState();
        render();
      }}
    }});

    els.toggleDoneBtn.addEventListener('click', () => {{
      const filtered = getFilteredPanels();
      const cur = filtered[state.stepIdx];
      if (!cur) return;
      state.doneMap[cur.key] = !state.doneMap[cur.key];
      saveState();
      render();
    }});

    els.copySaveNameBtn.addEventListener('click', async () => {{
      await copyText(els.saveNameCode.textContent);
      showToast('ファイル名をコピーしました');
    }});

    els.jumpNextTodoBtn.addEventListener('click', () => {{
      const epPanels = getEpPanels();
      const idx = epPanels.findIndex(p => !state.doneMap[p.key]);
      if (idx >= 0) {{
        state.pageFilter = 'all';
        els.pageFilter.value = 'all';
        state.stepIdx = idx;
        saveState();
        render();
        showToast(`未完了のコマ（${{epPanels[idx].panelId}}）へジャンプしました`);
      }} else {{
        showToast('この話のコマはすべて完了しています！');
      }}
    }});

    els.pageFilter.addEventListener('change', () => {{
      state.pageFilter = els.pageFilter.value;
      state.stepIdx = 0;
      saveState();
      render();
    }});

    els.resetPromptBtn.addEventListener('click', () => {{
      const filtered = getFilteredPanels();
      const cur = filtered[state.stepIdx];
      if (cur) els.promptBox.value = cur.prompt;
      showToast('プロンプトを初期状態に戻しました');
    }});

    els.resetProgressBtn.addEventListener('click', () => {{
      if (confirm('この話の完了チェックをすべてリセットしますか？')) {{
        const epPanels = getEpPanels();
        epPanels.forEach(p => delete state.doneMap[p.key]);
        saveState();
        render();
        showToast('進捗をリセットしました');
      }}
    }});

    els.modalOverlay.addEventListener('click', () => {{
      els.modalOverlay.classList.remove('open');
    }});

    // キーボードショートカット
    window.addEventListener('keydown', (e) => {{
      if (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT') return;
      if (e.key === 'c' || e.key === 'C') {{
        e.preventDefault();
        els.copyBtn.click();
      }} else if (e.key === 'n' || e.key === 'N') {{
        e.preventDefault();
        els.copyNextBtn.click();
      }} else if (e.key === 'ArrowRight') {{
        e.preventDefault();
        els.nextBtn.click();
      }} else if (e.key === 'ArrowLeft') {{
        e.preventDefault();
        els.prevBtn.click();
      }} else if (e.key === ' ') {{
        e.preventDefault();
        els.toggleDoneBtn.click();
      }} else if (['1','2','3','4','5'].includes(e.key)) {{
        const num = parseInt(e.key, 10);
        const filtered = getFilteredPanels();
        const cur = filtered[state.stepIdx];
        if (cur && cur.characters && cur.characters[num - 1]) {{
          e.preventDefault();
          copyImageToClipboard(cur.characters[num - 1].id);
        }}
      }}
    }});

    // キャラクター一覧表の構築
    Object.entries(CHAR_CATALOG).forEach(([cid, info]) => {{
      const tr = document.createElement('tr');
      const hasSheet = !!CHAR_SHEETS[cid];
      tr.innerHTML = `
        <td style="font-weight:700">${{info.name || cid}} (${{cid}})</td>
        <td><span class="badge ${{hasSheet ? 'badge-ok' : 'badge-warn'}}">${{hasSheet ? 'シートあり' : 'テキスト指定'}}</span></td>
        <td style="font-size:0.76rem;color:var(--muted)">${{info.prompt || '—'}}</td>
      `;
      els.sheetTable.appendChild(tr);
    }});

    // 初期化
    initControls();
    render();
  </script>
</body>
</html>
"""
    return html

def main():
    parser = argparse.ArgumentParser(description="Manga Gitflow: Gemini プロンプトステッパー HTML 生成ツール")
    parser.add_argument("--ep1", default=DEFAULT_EP1, help="第1話 master JSON パス")
    parser.add_argument("--ep2", default=DEFAULT_EP2, help="第2話 master JSON パス")
    parser.add_argument("--out", default=DEFAULT_OUT, help="出力先 HTML パス")
    parser.add_argument("--search-dir", action="append", default=["build/characters", "examples"], help="キャラシート探索ディレクトリ")
    args = parser.parse_args()

    episodes_data = []
    if os.path.isfile(args.ep1):
        with open(args.ep1, "r", encoding="utf-8") as f:
            episodes_data.append((1, json.load(f)))
    else:
        print(f"[WARN] ep1 file not found: {args.ep1}")

    if os.path.isfile(args.ep2):
        with open(args.ep2, "r", encoding="utf-8") as f:
            episodes_data.append((2, json.load(f)))

    if not episodes_data:
        print("[ERROR] No master JSON files found.")
        sys.exit(1)

    # 全エピソードからキャラクターカタログを収集
    char_catalog = {}
    for ep_num, ep_master in episodes_data:
        for c in ep_master.get("characters", []):
            cid = c.get("id")
            if cid and cid not in char_catalog:
                char_catalog[cid] = c

    # キャラシート画像を探索＆Base64エンコード
    char_sheets_b64 = {}
    available_sheets = set()
    for cid in char_catalog.keys():
        sheet_path = find_char_sheet(cid, args.search_dir)
        if sheet_path:
            b64 = encode_image_base64(sheet_path)
            if b64:
                char_sheets_b64[cid] = b64
                available_sheets.add(cid)
                print(f"[FOUND] Character sheet for '{cid}': {sheet_path} ({len(b64)//1024} KB b64)")
            else:
                print(f"[WARN] Failed to read sheet for '{cid}': {sheet_path}")
        else:
            print(f"[INFO] No sheet image found for '{cid}' (will use text prompt specification)")

    # パネルを展開
    all_panels = []
    for ep_num, ep_master in episodes_data:
        ep_title = ep_master.get("subtitle") or ep_master.get("title") or f"第{ep_num}話"
        pages = ep_master.get("pages", [])
        
        # 全コマをフラットに並べる
        flat_panels = []
        for p_idx, page in enumerate(pages):
            pnum = page.get("page_number", p_idx + 1)
            for pan_idx, panel in enumerate(page.get("panels", [])):
                flat_panels.append((page, pnum, panel, pan_idx + 1))

        for i, (page, pnum, panel, panel_order) in enumerate(flat_panels):
            pid = panel.get("id", f"p{panel_order:02d}")
            prev_panel = flat_panels[i - 1][2] if i > 0 else None
            next_panel = flat_panels[i + 1][2] if i < len(flat_panels) - 1 else None

            prompt_text = format_panel_prompt(
                ep_master, page, panel, prev_panel, next_panel,
                char_catalog, available_sheets, ep_num, ep_title
            )

            visual = panel.get("visual", {})
            char_id = visual.get("character", "")
            present_chars = []
            if char_id and char_id not in ["unknown", "system", "narrator"]:
                present_chars.append({"id": char_id, "name": char_catalog.get(char_id, {}).get("name", char_id)})
            for d in panel.get("dialogue", []):
                spk = d.get("speaker")
                if spk and spk not in ["unknown", "system", "narrator"] and not any(x["id"] == spk for x in present_chars):
                    present_chars.append({"id": spk, "name": char_catalog.get(spk, {}).get("name", spk)})

            dialogue_summary = " / ".join([
                f"{char_catalog.get(d.get('speaker'), {}).get('name', d.get('speaker'))}:「{d.get('text', '').replace(chr(10), ' ')}」"
                for d in panel.get("dialogue", [])
            ])

            aspect_label = extract_aspect_label(panel)
            save_name = f"ep{ep_num:02d}_{pid}.jpg"

            all_panels.append({
                "key": f"ep{ep_num:02d}_{pid}",
                "episode": ep_num,
                "episodeTitle": ep_title,
                "page": pnum,
                "panel": panel_order,
                "panelId": pid,
                "saveName": save_name,
                "storyRole": panel.get("direction", "").split("]")[0].lstrip("[") if "]" in panel.get("direction", "") else "",
                "sceneName": panel.get("direction", "").split("/")[0].strip(),
                "bgType": panel.get("background", {}).get("type", "image"),
                "aspect": aspect_label,
                "primaryChar": char_id,
                "characters": present_chars,
                "dialogueSummary": dialogue_summary,
                "prompt": prompt_text,
            })

    print(f"[OK] Total panels generated: {len(all_panels)}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    html_content = build_stepper_html(
        all_panels, char_sheets_b64, char_catalog,
        title=f"{episodes_data[0][1].get('title', 'Manga')} Gemini コマ画像プロンプト・ステッパー"
    )

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"[DONE] Stepper HTML successfully generated: {out_path.resolve()} ({os.path.getsize(out_path)//1024} KB)")

if __name__ == "__main__":
    main()
