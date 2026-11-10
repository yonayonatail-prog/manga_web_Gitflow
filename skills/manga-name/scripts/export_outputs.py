#!/usr/bin/env python3
"""
export_outputs.py — 検証済みのページ抽出JSONから以下の出力を同時生成する:
  1. 漫画台本向け出力 (--script-out): 前段状況・ストーリー位置・各コマの演出/表情/セリフ/SFX
  2. Manga Gitflow JSON向けドラフト (--master-out): master.schema.json (schema_version "1.0") 互換
  3. 抽象構造パターン候補 (--patterns-out): 固有名詞やセリフ全文を除いた演出構造データ(個人知識ベース用)
"""
import argparse
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from validate_name import strip_code_fences, validate_document


def safe_id(raw, fallback):
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw or "")).strip("_")
    return (cleaned[:60] or fallback)


def clamp(val, lo, hi):
    return max(lo, min(hi, float(val)))


def normalize_pages(data):
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        return data["pages"]
    return [data]


def render_script_markdown(pages, title="抽出ネーム台本（個人分析用）"):
    lines = [
        f"# {title}",
        "",
        "> 注意: この台本は構造分析および「小説→漫画台本」設計参照用の個人メモです。",
        ""
    ]
    for page in pages:
        pno = page["page"]
        sp = page["story_position"]
        lines.append(f"## Page {pno} ({sp['beat']} · {len(page['panels'])}コマ)")
        lines.append("")
        lines.append(f"- **前段までの状況**: {page['context_before']}")
        lines.append(f"- **ストーリー上の位置**: `{sp['beat']}` — {sp['summary']}")
        if sp.get("page_end_hook"):
            lines.append(f"- **次ページへの引き**: {sp['page_end_hook']}")
        if page.get("page_flow_note"):
            lines.append(f"- **ページ構成・リズム**: {page['page_flow_note']}")
        lines.append("")

        for panel in page["panels"]:
            x, y, w, h = panel["rect_ratio"]
            area_pct = round(panel["area_ratio"] * 100, 1)
            vis = panel["visual"]
            lines.append(f"### コマ {panel['panel']}（占有比 {area_pct}% · 位置 [{x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}]）")
            lines.append(f"- **物語上の役割**: {panel['story_role']}")
            if panel.get("context_up_to_here"):
                lines.append(f"- **このコマ直前までの状況**: {panel['context_up_to_here']}")
            lines.append(f"- **カメラ**: shot=`{vis['shot']}`, angle=`{vis['angle']}`")
            if vis.get("characters"):
                chars_desc = " / ".join(
                    f"{c['name']}({c['id']}): 表情={c['expression']}, 動作={c['pose']}"
                    for c in vis["characters"]
                )
                lines.append(f"- **人物・表情**: {chars_desc}")
            lines.append(f"- **背景**: {vis['background']}")
            lines.append(f"- **ビジュアルプロンプト要素**: `{vis['visual_prompt_hint']}`")
            if panel["dialogue"]:
                lines.append("- **セリフ・モノローグ**:")
                for dlg in panel["dialogue"]:
                    text_one = dlg["text"].replace("\n", " / ")
                    bx, by, bw, bh = dlg["balloon_ratio"]
                    tail_part = f" · tail={dlg['tail_style']}" if dlg.get("tail_style") else ""
                    lines.append(
                        f"  {dlg['order']}. **{dlg['speaker']}** [{dlg['type']} · {dlg['balloon_shape']}{tail_part} · ratio=({bx:.2f},{by:.2f},{bw:.2f}x{bh:.2f})]: 「{text_one}」"
                    )
            else:
                lines.append("- **セリフ**: （無言コマ）")
            if panel["sfx"]:
                sfx_desc = "、".join(
                    f"「{s['text']}」({s['style_hint']}{', ' + s['placement_note'] if s.get('placement_note') else ''})"
                    for s in panel["sfx"]
                )
                lines.append(f"- **オノマトペ (SFX)**: {sfx_desc}")
            lines.append(f"- **演出メモ**: {panel['direction']}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def map_shot(shot):
    return {
        "extreme_closeup": "extreme_closeup",
        "closeup": "closeup",
        "medium": "medium",
        "wide": "wide",
        "extreme_wide": "wide",
        "object": "closeup",
        "none": "medium"
    }.get(shot, "medium")


def map_sfx_font(style_hint):
    return {
        "impact": "gothic",
        "speed": "rock",
        "uneasy": "reggae",
        "handwritten": "rampart",
        "light": "rampart"
    }.get(style_hint, "rock")


def build_master_draft(pages, title="抽出ネームドラフト"):
    characters_map = {}
    for page in pages:
        for panel in page["panels"]:
            for ch in panel["visual"].get("characters", []):
                cid = safe_id(ch["id"], "char")
                if cid not in characters_map:
                    characters_map[cid] = {
                        "id": cid,
                        "name": ch.get("name") or cid,
                        "prompt": ch.get("appearance") or f"manga character {cid}"
                    }
    if "unknown" not in characters_map:
        characters_map["unknown"] = {
            "id": "unknown",
            "name": "不明・語り手",
            "prompt": "manga character, monochrome ink lineart"
        }

    scenes = []
    master_pages = []
    seed_base = 50000

    for page in pages:
        pno = page["page"]
        scene_id = f"scene_p{pno:03d}"
        scenes.append({
            "id": scene_id,
            "name": f"Page {pno} ({page['story_position']['beat']})",
            "direction": f"前段: {page['context_before']} / 位置: {page['story_position']['summary']}"
        })

        master_panels = []
        for idx, panel in enumerate(page["panels"]):
            pid = f"p{pno:03d}_{panel['panel']:02d}"
            vis = panel["visual"]
            chars = vis.get("characters", [])
            primary_char = safe_id(chars[0]["id"], "unknown") if chars else "unknown"
            if primary_char not in characters_map:
                primary_char = "unknown"

            x, y, w, h = panel["rect_ratio"]
            x = round(clamp(x, 0.0, 0.98), 4)
            y = round(clamp(y, 0.0, 0.98), 4)
            w = round(clamp(w, 0.02, 1.0 - x), 4)
            h = round(clamp(h, 0.02, 1.0 - y), 4)

            dialogues = []
            for d_idx, dlg in enumerate(panel["dialogue"][:10]):
                did = f"d{pno:03d}_{panel['panel']:02d}_{d_idx + 1:02d}"
                spk = safe_id(dlg.get("speaker"), "unknown")
                if spk not in characters_map:
                    characters_map[spk] = {
                        "id": spk,
                        "name": dlg.get("speaker") or spk,
                        "prompt": f"manga character {spk}, monochrome ink lineart"
                    }
                bx, by, bw, bh = dlg["balloon_ratio"]
                balloon_obj = {
                    "x": round(clamp(bx, -2.0, 2.0), 4),
                    "y": round(clamp(by, -2.0, 2.0), 4),
                    "w": round(clamp(bw, 0.02, 2.0), 4),
                    "h": round(clamp(bh, 0.02, 2.0), 4),
                    "shape": dlg["balloon_shape"]
                }
                tstyle = dlg.get("tail_style")
                if tstyle and tstyle != "none":
                    balloon_obj["tail"] = {
                        "x": round(clamp(bx + bw * 0.5, -2.0, 2.0), 4),
                        "y": round(clamp(by + bh + 0.08, -2.0, 2.0), 4),
                        "style": tstyle
                    }
                dialogues.append({
                    "id": did,
                    "speaker": spk,
                    "text": dlg["text"][:2000],
                    "direction": dlg["direction"],
                    "type": "narration" if dlg["type"] == "caption" else dlg["type"],
                    "direction_note": f"[{panel['story_role']}] {panel['direction']}"[:2000],
                    "balloon": balloon_obj
                })

            sfx_items = []
            for s_idx, sfx in enumerate(panel["sfx"][:20]):
                sid = f"sfx{pno:03d}_{panel['panel']:02d}_{s_idx + 1:02d}"
                sfx_items.append({
                    "id": sid,
                    "text": sfx["text"][:200],
                    "image": None,
                    "x": 0.12,
                    "y": round(min(0.8, 0.1 + s_idx * 0.14), 3),
                    "w": 0.28,
                    "h": 0.14,
                    "rotation": -8,
                    "font_family": map_sfx_font(sfx["style_hint"])
                })

            master_panels.append({
                "id": pid,
                "direction": f"[{panel['story_role']}] {panel['direction']}",
                "visual": {
                    "character": primary_char,
                    "shot": map_shot(vis["shot"]),
                    "pose": chars[0]["pose"] if chars else "none",
                    "expression": chars[0]["expression"] if chars else "neutral",
                    "prompt": vis["visual_prompt_hint"],
                    "seed": seed_base + pno * 100 + idx,
                    "model": "workflow_default",
                    "width": 768,
                    "height": 1024
                },
                "line": {"width": 1.0},
                "segment": {"target": "person", "invert": False, "feather": 1.0},
                "layout": {
                    "slot": idx + 1,
                    "x": 0.5,
                    "y": 0.0,
                    "scale": 1.0,
                    "flip": False,
                    "rect": {"x": x, "y": y, "w": w, "h": h}
                },
                "background": {"type": "white", "prompt": vis["background"]},
                "effects": "none",
                "manual_override": False,
                "dialogue": dialogues,
                "sfx": sfx_items,
                "asset": {"source": "generated", "locked": False, "file": None}
            })

        master_pages.append({
            "id": f"page_{pno:03d}",
            "scene_id": scene_id,
            "layout_id": "custom",
            "panels": master_panels
        })

    return {
        "schema_version": "1.0",
        "title": title,
        "subtitle": "構成抽出ドラフト",
        "page_size": {"width": 800, "height": 1120},
        "style": {
            "visual": "monochrome japanese manga, clean ink lineart, screentones, no text, no speech balloons, no panel borders",
            "text": {"font_size": 14, "line_height": 1.35, "font_family": "sans-serif"}
        },
        "characters": list(characters_map.values()),
        "scenes": scenes,
        "pages": master_pages
    }


def render_abstract_patterns_yaml(pages):
    """固有名詞・原文セリフを除いた構造パターン（将来の小説→台本スキル参照用）をYAML文字列で出力する。"""
    lines = [
        "# 抽象化されたコマ割り・演出構造パターン（固有名詞・セリフ原文除外）",
        "schema_version: \"1.0\"",
        "status: \"hypothesis\"",
        "pages:"
    ]
    for page in pages:
        sp = page["story_position"]
        panels = page["panels"]
        total_chars = sum(len(d["text"]) for p in panels for d in p["dialogue"])
        total_dialogues = sum(len(p["dialogue"]) for p in panels)
        silent_panels = sum(1 for p in panels if len(p["dialogue"]) == 0)
        areas = [float(p["area_ratio"]) for p in panels if p.get("area_ratio")]
        max_area = max(areas) if areas else 0.0
        min_area = min(areas) if areas else 0.0
        contrast_ratio = round(max_area / min_area, 2) if min_area > 0 else 1.0
        lines.extend([
            f"  - page: {page['page']}",
            f"    beat: {json.dumps(sp['beat'])}",
            f"    panel_count: {len(panels)}",
            f"    silent_panel_count: {silent_panels}",
            f"    dialogue_count: {total_dialogues}",
            f"    total_dialogue_chars: {total_chars}",
            f"    max_panel_area_ratio: {round(max_area, 4)}",
            f"    min_panel_area_ratio: {round(min_area, 4)}",
            f"    max_to_min_area_ratio: {contrast_ratio}",
            f"    summary: {json.dumps(sp['summary'], ensure_ascii=False)}",
            f"    page_flow_note: {json.dumps(page.get('page_flow_note', ''), ensure_ascii=False)}",
            "    panels:"
        ])
        for p in panels:
            vis = p["visual"]
            is_silent = len(p["dialogue"]) == 0
            lines.extend([
                f"      - panel: {p['panel']}",
                f"        story_role: {json.dumps(p['story_role'], ensure_ascii=False)}",
                f"        area_ratio: {round(p['area_ratio'], 4)}",
                f"        rect_ratio: [{', '.join(str(round(v, 4)) for v in p['rect_ratio'])}]",
                f"        shot: {json.dumps(vis['shot'])}",
                f"        angle: {json.dumps(vis['angle'])}",
                f"        character_count: {len(vis.get('characters', []))}",
                f"        is_silent: {'true' if is_silent else 'false'}",
                f"        dialogue_types: [{', '.join(json.dumps(d['type']) for d in p['dialogue'])}]",
                f"        dialogue_shapes: [{', '.join(json.dumps(d['balloon_shape']) for d in p['dialogue'])}]",
                f"        dialogue_tail_styles: [{', '.join(json.dumps(d.get('tail_style') or 'none') for d in p['dialogue'])}]",
                f"        dialogue_char_counts: [{', '.join(str(len(d['text'])) for d in p['dialogue'])}]",
                f"        sfx_count: {len(p['sfx'])}",
                f"        direction_note: {json.dumps(p['direction'], ensure_ascii=False)}"
            ])
    return "\n".join(lines) + "\n"


def write_text(path, content):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def main():
    ap = argparse.ArgumentParser(description="検証済み抽出JSONから台本Markdown・MangaGitflow互換JSON・抽象パターンYAMLを生成")
    ap.add_argument("input", help="検証済みページ抽出JSONパス")
    ap.add_argument("--title", default="抽出ネーム分析", help="出力タイトル")
    ap.add_argument("--script-out", help="漫画台本向け出力 (.md)")
    ap.add_argument("--master-out", help="Manga Gitflow 互換 JSON 出力 (.json)")
    ap.add_argument("--patterns-out", help="抽象化構造パターン出力 (.yaml)")
    args = ap.parse_args()

    with open(args.input, "r", encoding="utf-8-sig") as f:
        data = json.loads(strip_code_fences(f.read()))

    errors = validate_document(data)
    if errors:
        print(f"[VALIDATION FAILED] {len(errors)}件:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        sys.exit(1)

    pages = normalize_pages(data)
    if args.script_out:
        write_text(args.script_out, render_script_markdown(pages, title=args.title))
        print(f"script: {args.script_out}")
    if args.master_out:
        draft = build_master_draft(pages, title=args.title)
        write_text(args.master_out, json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
        print(f"master: {args.master_out}")
    if args.patterns_out:
        write_text(args.patterns_out, render_abstract_patterns_yaml(pages))
        print(f"patterns: {args.patterns_out}")


if __name__ == "__main__":
    main()
