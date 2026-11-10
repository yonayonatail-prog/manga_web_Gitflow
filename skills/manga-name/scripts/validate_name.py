#!/usr/bin/env python3
"""
validate_name.py — VLモデル(Gemini等)から得たページ抽出JSONを検証する。

外部ライブラリ不要（Python標準ライブラリのみ）。
1ページJSONと複数ページ({"pages": [...]})JSONの両方に対応し、
量産時の壊れたJSON・必須欠損・範囲外比率を明確なパス付きで弾く。
"""
import argparse
import json
import re
import sys

VALID_BEATS = {
    "intro", "setup", "inciting", "escalation", "climax",
    "reaction", "comedic_turn", "cliffhanger", "resolution", "transition"
}
VALID_SHOTS = {"extreme_closeup", "closeup", "medium", "wide", "extreme_wide", "object", "none"}
VALID_ANGLES = {"eye", "high", "low", "bird", "dutch", "none"}
VALID_DIALOGUE_TYPES = {"speech", "thought", "narration", "caption"}
VALID_DIRECTIONS = {"vertical", "horizontal"}
VALID_BALLOON_SHAPES = {
    "ellipse", "thought", "box", "rounded", "double_box",
    "jagged", "flash", "burst", "wavy", "dashed", "none"
}
VALID_TAIL_STYLES = {"none", "triangle", "curved", "dots", "zigzag"}
VALID_SFX_STYLES = {"impact", "uneasy", "light", "handwritten", "speed"}


def strip_code_fences(raw_text):
    text = raw_text.lstrip("\ufeff").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", text)
        text = re.sub(r"\n?```\s*$", "", text)
    return text.strip()


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def check_rect_ratio(rect, path, errors, allow_overflow=False):
    if not isinstance(rect, list) or len(rect) != 4:
        errors.append(f"{path}: [x, y, w, h] の長さ4の配列が必要です")
        return
    for idx, val in enumerate(rect):
        if not is_num(val):
            errors.append(f"{path}[{idx}]: 数値が必要です")
            return
    x, y, w, h = rect
    lo, hi = (-0.5, 1.5) if allow_overflow else (0.0, 1.0)
    if not (lo <= x <= hi and lo <= y <= hi):
        errors.append(f"{path}: x/y が範囲外です ({x}, {y})")
    if not (0.0 < w <= 1.2 and 0.0 < h <= 1.2):
        errors.append(f"{path}: w/h は 0 より大きく 1 以下が必要です ({w}, {h})")
    if not allow_overflow and (x + w > 1.05 or y + h > 1.05):
        errors.append(f"{path}: x+w ({x + w:.3f}) または y+h ({y + h:.3f}) がページ範囲(1.0)を超えています")


def validate_page(page, prefix="page"):
    errors = []
    if not isinstance(page, dict):
        return [f"{prefix}: オブジェクトが必要です"]

    for req in ["page", "read_direction", "context_before", "story_position", "panels"]:
        if req not in page:
            errors.append(f"{prefix}.{req}: 必須項目がありません")

    if "page" in page and (not isinstance(page["page"], int) or isinstance(page["page"], bool) or page["page"] < 1):
        errors.append(f"{prefix}.page: 1以上の整数が必要です")

    if "read_direction" in page and page["read_direction"] not in {"rtl", "ltr"}:
        errors.append(f"{prefix}.read_direction: 'rtl' または 'ltr' が必要です")

    if "context_before" in page and (not isinstance(page["context_before"], str) or not page["context_before"].strip()):
        errors.append(f"{prefix}.context_before: 空でない文字列が必要です")

    sp = page.get("story_position")
    if sp is not None:
        if not isinstance(sp, dict):
            errors.append(f"{prefix}.story_position: オブジェクトが必要です")
        else:
            if sp.get("beat") not in VALID_BEATS:
                errors.append(f"{prefix}.story_position.beat: 不正な値です ({sp.get('beat')})")
            if not isinstance(sp.get("summary"), str) or not sp["summary"].strip():
                errors.append(f"{prefix}.story_position.summary: 空でない文字列が必要です")

    panels = page.get("panels")
    if not isinstance(panels, list) or not (1 <= len(panels) <= 20):
        errors.append(f"{prefix}.panels: 1〜20件の配列が必要です")
        return errors

    seen_panels = set()
    for idx, panel in enumerate(panels):
        pp = f"{prefix}.panels[{idx}]"
        if not isinstance(panel, dict):
            errors.append(f"{pp}: オブジェクトが必要です")
            continue

        for req in ["panel", "story_role", "rect_ratio", "area_ratio", "visual", "dialogue", "sfx", "direction", "confidence"]:
            if req not in panel:
                errors.append(f"{pp}.{req}: 必須項目がありません")

        pno = panel.get("panel")
        if not isinstance(pno, int) or isinstance(pno, bool) or pno < 1:
            errors.append(f"{pp}.panel: 1以上の整数が必要です")
        elif pno in seen_panels:
            errors.append(f"{pp}.panel: コマ番号が重複しています ({pno})")
        else:
            seen_panels.add(pno)

        if "story_role" in panel and (not isinstance(panel["story_role"], str) or not panel["story_role"].strip()):
            errors.append(f"{pp}.story_role: 空でない文字列が必要です")

        if "rect_ratio" in panel:
            check_rect_ratio(panel["rect_ratio"], f"{pp}.rect_ratio", errors, allow_overflow=False)

        area = panel.get("area_ratio")
        if area is not None and (not is_num(area) or not (0.001 <= area <= 1.0)):
            errors.append(f"{pp}.area_ratio: 0.001〜1.0 の数値が必要です")

        vis = panel.get("visual")
        if vis is not None:
            if not isinstance(vis, dict):
                errors.append(f"{pp}.visual: オブジェクトが必要です")
            else:
                for req in ["shot", "angle", "characters", "background", "visual_prompt_hint"]:
                    if req not in vis:
                        errors.append(f"{pp}.visual.{req}: 必須項目がありません")
                if vis.get("shot") not in VALID_SHOTS:
                    errors.append(f"{pp}.visual.shot: 不正な値です ({vis.get('shot')})")
                if vis.get("angle") not in VALID_ANGLES:
                    errors.append(f"{pp}.visual.angle: 不正な値です ({vis.get('angle')})")
                if not isinstance(vis.get("visual_prompt_hint"), str) or not vis["visual_prompt_hint"].strip():
                    errors.append(f"{pp}.visual.visual_prompt_hint: 英語ビジュアルプロンプトが必要です")
                chars = vis.get("characters")
                if not isinstance(chars, list):
                    errors.append(f"{pp}.visual.characters: 配列が必要です")
                else:
                    for ci, ch in enumerate(chars):
                        cp = f"{pp}.visual.characters[{ci}]"
                        if not isinstance(ch, dict):
                            errors.append(f"{cp}: オブジェクトが必要です")
                            continue
                        for req in ["id", "name", "appearance", "pose", "expression"]:
                            if not isinstance(ch.get(req), str):
                                errors.append(f"{cp}.{req}: 文字列が必要です")
                        if isinstance(ch.get("id"), str) and not re.match(r"^[a-zA-Z0-9_-]{1,60}$", ch["id"]):
                            errors.append(f"{cp}.id: 英数字・_・- の1〜60文字にしてください ({ch['id']})")

        dialogues = panel.get("dialogue")
        if dialogues is not None:
            if not isinstance(dialogues, list):
                errors.append(f"{pp}.dialogue: 配列が必要です")
            else:
                for di, dlg in enumerate(dialogues):
                    dp = f"{pp}.dialogue[{di}]"
                    if not isinstance(dlg, dict):
                        errors.append(f"{dp}: オブジェクトが必要です")
                        continue
                    for req in ["order", "speaker", "type", "text", "direction", "balloon_shape", "balloon_ratio"]:
                        if req not in dlg:
                            errors.append(f"{dp}.{req}: 必須項目がありません")
                    if "order" in dlg and (not isinstance(dlg["order"], int) or isinstance(dlg["order"], bool) or dlg["order"] < 1):
                        errors.append(f"{dp}.order: 1以上の整数が必要です")
                    if dlg.get("type") not in VALID_DIALOGUE_TYPES:
                        errors.append(f"{dp}.type: 不正な値です ({dlg.get('type')})")
                    if dlg.get("direction") not in VALID_DIRECTIONS:
                        errors.append(f"{dp}.direction: 不正な値です ({dlg.get('direction')})")
                    if dlg.get("balloon_shape") not in VALID_BALLOON_SHAPES:
                        errors.append(f"{dp}.balloon_shape: 不正な値です ({dlg.get('balloon_shape')})")
                    if "tail_style" in dlg and dlg["tail_style"] is not None and dlg["tail_style"] not in VALID_TAIL_STYLES:
                        errors.append(f"{dp}.tail_style: 不正な値です ({dlg.get('tail_style')})")
                    if "text" in dlg and not isinstance(dlg["text"], str):
                        errors.append(f"{dp}.text: 文字列が必要です")
                    if "speaker" in dlg and (not isinstance(dlg["speaker"], str) or not dlg["speaker"].strip()):
                        errors.append(f"{dp}.speaker: 文字列が必要です")
                    if "balloon_ratio" in dlg:
                        check_rect_ratio(dlg["balloon_ratio"], f"{dp}.balloon_ratio", errors, allow_overflow=True)

        sfx_list = panel.get("sfx")
        if sfx_list is not None:
            if not isinstance(sfx_list, list):
                errors.append(f"{pp}.sfx: 配列が必要です")
            else:
                for si, sfx in enumerate(sfx_list):
                    sp_path = f"{pp}.sfx[{si}]"
                    if not isinstance(sfx, dict):
                        errors.append(f"{sp_path}: オブジェクトが必要です")
                        continue
                    if not isinstance(sfx.get("text"), str) or not sfx["text"].strip():
                        errors.append(f"{sp_path}.text: 文字列が必要です")
                    if sfx.get("style_hint") not in VALID_SFX_STYLES:
                        errors.append(f"{sp_path}.style_hint: 不正な値です ({sfx.get('style_hint')})")

        if "direction" in panel and (not isinstance(panel["direction"], str) or not panel["direction"].strip()):
            errors.append(f"{pp}.direction: 演出メモ文字列が必要です")

        conf = panel.get("confidence")
        if conf is not None and (not is_num(conf) or not (0.0 <= conf <= 1.0)):
            errors.append(f"{pp}.confidence: 0.0〜1.0 の数値が必要です")

    return errors


def validate_document(doc):
    if isinstance(doc, dict) and isinstance(doc.get("pages"), list):
        if not doc["pages"]:
            return ["pages: 1ページ以上必要です"]
        errors = []
        for idx, page in enumerate(doc["pages"]):
            errors.extend(validate_page(page, prefix=f"pages[{idx}]"))
        return errors
    return validate_page(doc, prefix="root")


def main():
    ap = argparse.ArgumentParser(description="Gemini等から得たページ抽出JSONを検証する")
    ap.add_argument("input", nargs="?", help="JSONファイルパス（省略時は標準入力）")
    ap.add_argument("--clean-out", help="コードフェンス除去・整形したJSONを保存する出力先")
    args = ap.parse_args()

    if args.input:
        with open(args.input, "r", encoding="utf-8-sig") as f:
            raw = f.read()
    else:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8-sig")
        raw = sys.stdin.read()

    cleaned = strip_code_fences(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        print(f"[INVALID JSON] line {exc.lineno}, col {exc.colno}: {exc.msg}", file=sys.stderr)
        sys.exit(1)

    errors = validate_document(data)
    if errors:
        print(f"[SCHEMA ERROR] {len(errors)}件の不備が見つかりました:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        sys.exit(1)

    if args.clean_out:
        with open(args.clean_out, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    pages = data["pages"] if isinstance(data, dict) and isinstance(data.get("pages"), list) else [data]
    panel_total = sum(len(p["panels"]) for p in pages)
    dialogue_total = sum(len(pn["dialogue"]) for p in pages for pn in p["panels"])
    print(f"OK: pages={len(pages)} panels={panel_total} dialogues={dialogue_total}")


if __name__ == "__main__":
    main()
