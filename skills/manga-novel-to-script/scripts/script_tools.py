#!/usr/bin/env python3
"""
script_tools.py — 小説→日本語漫画台本スキル用の検証・パターン参照・変換ツール（Python標準ライブラリのみ）

機能:
  1. validate: 日本語漫画台本 JSON を検証し、認知負荷などの柔らかい助言（非ブロッキング）を出す
  2. render-md: 台本 JSON を人間向けの日本語台本 Markdown へ整形
  3. suggest-patterns: manga-name の patterns.yaml 等からビートに合う参考構造（前例候補）を引く
  4. to-master-skeleton: 台本 JSON から Manga Gitflow (master.schema.json) 準拠の雛形 JSON を生成
"""
import argparse
import json
import os
import re
import sys

VALID_BEATS = {
    "intro", "setup", "inciting", "escalation", "climax",
    "reaction", "comedic_turn", "cliffhanger", "resolution", "transition"
}
VALID_SCALES = {"large", "medium", "small"}
VALID_SHOT_HINTS = {"引き", "全身", "バストアップ", "アップ", "超アップ", "小物・風景", "なし"}
VALID_ANGLE_HINTS = {"アイレベル", "俯瞰", "あおり", "斜め"}
VALID_DIALOGUE_TYPES = {"speech", "thought", "narration"}
VALID_BALLOON_SHAPES = (
    "ellipse", "thought", "box", "rounded", "double_box",
    "jagged", "flash", "burst", "wavy", "dashed", "none"
)
VALID_TAIL_STYLES = ("none", "triangle", "curved", "dots", "zigzag")

SHOT_TO_MASTER = {
    "引き": "wide",
    "全身": "wide",
    "バストアップ": "medium",
    "アップ": "closeup",
    "超アップ": "extreme_closeup",
    "小物・風景": "closeup",
    "なし": "medium"
}


def strip_code_fences(raw_text):
    text = raw_text.lstrip("\ufeff").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", text)
        text = re.sub(r"\n?```\s*$", "", text)
    return text.strip()


def validate_script(doc):
    errors = []
    advisories = []

    if not isinstance(doc, dict):
        return ["root: オブジェクトが必要です"], advisories

    if doc.get("schema_version") != "1.0":
        errors.append("schema_version: '1.0' が必要です")
    if not isinstance(doc.get("title"), str) or not doc["title"].strip():
        errors.append("title: 空でない作品タイトルが必要です")

    chars = doc.get("characters")
    char_ids = set()
    if not isinstance(chars, list) or not chars:
        errors.append("characters: 1名以上のキャラクター配列が必要です")
    else:
        for idx, ch in enumerate(chars):
            cp = f"characters[{idx}]"
            if not isinstance(ch, dict):
                errors.append(f"{cp}: オブジェクトが必要です")
                continue
            cid = ch.get("id")
            if not isinstance(cid, str) or not re.match(r"^[a-zA-Z0-9_-]{1,60}$", cid):
                errors.append(f"{cp}.id: 英数字・_・- の1〜60文字が必要です")
            elif cid in char_ids:
                errors.append(f"{cp}.id: ID重複 ({cid})")
            else:
                char_ids.add(cid)
            if not isinstance(ch.get("name"), str) or not ch["name"].strip():
                errors.append(f"{cp}.name: キャラクター名が必要です")
            if not isinstance(ch.get("appearance_jp"), str) or not ch["appearance_jp"].strip():
                errors.append(f"{cp}.appearance_jp: 日本語の外見説明が必要です")

    pages = doc.get("pages")
    if not isinstance(pages, list) or not (1 <= len(pages) <= 200):
        errors.append("pages: 1〜200ページの配列が必要です")
        return errors, advisories

    seen_pages = set()
    for p_idx, page in enumerate(pages):
        pp = f"pages[{p_idx}]"
        if not isinstance(page, dict):
            errors.append(f"{pp}: オブジェクトが必要です")
            continue
        pno = page.get("page")
        if not isinstance(pno, int) or isinstance(pno, bool) or pno < 1:
            errors.append(f"{pp}.page: 1以上の整数が必要です")
        elif pno in seen_pages:
            errors.append(f"{pp}.page: ページ番号が重複しています ({pno})")
        else:
            seen_pages.add(pno)

        for req in ["scene_name", "context_before"]:
            if not isinstance(page.get(req), str) or not page[req].strip():
                errors.append(f"{pp}.{req}: 空でない文字列が必要です")

        sp = page.get("story_position")
        if not isinstance(sp, dict):
            errors.append(f"{pp}.story_position: オブジェクトが必要です")
        else:
            if sp.get("beat") not in VALID_BEATS:
                errors.append(f"{pp}.story_position.beat: 不正な値です ({sp.get('beat')})")
            if not isinstance(sp.get("summary"), str) or not sp["summary"].strip():
                errors.append(f"{pp}.story_position.summary: 要約が必要です")

        panels = page.get("panels")
        if not isinstance(panels, list) or not (1 <= len(panels) <= 12):
            errors.append(f"{pp}.panels: 1〜12コマの配列が必要です")
            continue

        narration_count = 0
        consecutive_narrations = 0
        seen_panels = set()
        for pn_idx, panel in enumerate(panels):
            pnp = f"{pp}.panels[{pn_idx}]"
            if not isinstance(panel, dict):
                errors.append(f"{pnp}: オブジェクトが必要です")
                continue
            pn_no = panel.get("panel")
            if not isinstance(pn_no, int) or isinstance(pn_no, bool) or pn_no < 1:
                errors.append(f"{pnp}.panel: 1以上の整数が必要です")
            elif pn_no in seen_panels:
                errors.append(f"{pnp}.panel: コマ番号が重複しています ({pn_no})")
            else:
                seen_panels.add(pn_no)

            if not isinstance(panel.get("story_role"), str) or not panel["story_role"].strip():
                errors.append(f"{pnp}.story_role: 物語上の役割が必要です")
            if panel.get("panel_scale") not in VALID_SCALES:
                errors.append(f"{pnp}.panel_scale: large / medium / small のいずれかが必要です")
            if not isinstance(panel.get("direction_intent"), str) or not panel["direction_intent"].strip():
                errors.append(f"{pnp}.direction_intent: 演出意図が必要です")

            vis = panel.get("visual_jp")
            if not isinstance(vis, dict):
                errors.append(f"{pnp}.visual_jp: オブジェクトが必要です")
            else:
                if vis.get("shot_hint") not in VALID_SHOT_HINTS:
                    errors.append(f"{pnp}.visual_jp.shot_hint: 不正な値です ({vis.get('shot_hint')})")
                if "angle_hint" in vis and vis["angle_hint"] not in VALID_ANGLE_HINTS:
                    errors.append(f"{pnp}.visual_jp.angle_hint: 不正な値です ({vis.get('angle_hint')})")
                if not isinstance(vis.get("background_jp"), str) or not vis["background_jp"].strip():
                    errors.append(f"{pnp}.visual_jp.background_jp: 日本語背景描写が必要です")
                vchars = vis.get("characters")
                if not isinstance(vchars, list):
                    errors.append(f"{pnp}.visual_jp.characters: 配列が必要です")
                else:
                    for ci, vc in enumerate(vchars):
                        if not isinstance(vc, dict):
                            errors.append(f"{pnp}.visual_jp.characters[{ci}]: オブジェクトが必要です")
                            continue
                        if vc.get("id") not in char_ids:
                            errors.append(f"{pnp}.visual_jp.characters[{ci}].id: characters に存在しないIDです ({vc.get('id')})")
                        for k in ["pose_jp", "expression_jp"]:
                            if not isinstance(vc.get(k), str) or not vc[k].strip():
                                errors.append(f"{pnp}.visual_jp.characters[{ci}].{k}: 日本語描写が必要です")

            dlgs = panel.get("dialogue")
            has_narration_in_panel = False
            if not isinstance(dlgs, list) or len(dlgs) > 10:
                errors.append(f"{pnp}.dialogue: 0〜10件の配列が必要です")
            else:
                for di, dlg in enumerate(dlgs):
                    dp = f"{pnp}.dialogue[{di}]"
                    if not isinstance(dlg, dict):
                        errors.append(f"{dp}: オブジェクトが必要です")
                        continue
                    if not isinstance(dlg.get("order"), int) or isinstance(dlg.get("order"), bool) or dlg["order"] < 1:
                        errors.append(f"{dp}.order: 1以上の整数が必要です")
                    spk = dlg.get("speaker")
                    if not isinstance(spk, str) or (spk not in char_ids and spk not in {"narrator", "unknown"}):
                        errors.append(f"{dp}.speaker: 登録済みキャラID または narrator/unknown が必要です ({spk})")
                    if dlg.get("type") not in VALID_DIALOGUE_TYPES:
                        errors.append(f"{dp}.type: speech / thought / narration のいずれかが必要です")
                    if "balloon_shape_hint" in dlg and dlg["balloon_shape_hint"] is not None:
                        if dlg["balloon_shape_hint"] not in VALID_BALLOON_SHAPES:
                            errors.append(f"{dp}.balloon_shape_hint: 不正な値です ({dlg['balloon_shape_hint']})")
                    if "tail_style_hint" in dlg and dlg["tail_style_hint"] is not None:
                        if dlg["tail_style_hint"] not in VALID_TAIL_STYLES:
                            errors.append(f"{dp}.tail_style_hint: 不正な値です ({dlg['tail_style_hint']})")
                    if dlg.get("type") == "narration":
                        narration_count += 1
                        has_narration_in_panel = True
                    if not isinstance(dlg.get("text"), str) or not dlg["text"].strip():
                        errors.append(f"{dp}.text: セリフ本文が必要です")

            if has_narration_in_panel:
                consecutive_narrations += 1
                if consecutive_narrations >= 2:
                    advisories.append(
                        f"Page {pno} コマ{pn_no}: 説明枠(narration)が連続しています。認知負荷を下げるため意図的な情報過多演出でなければ整理を検討できます。"
                    )
            else:
                consecutive_narrations = 0

            sfx_list = panel.get("sfx")
            if not isinstance(sfx_list, list) or len(sfx_list) > 20:
                errors.append(f"{pnp}.sfx: 0〜20件の配列が必要です")
            else:
                for si, sfx in enumerate(sfx_list):
                    if not isinstance(sfx, dict) or not isinstance(sfx.get("text"), str) or not sfx["text"].strip():
                        errors.append(f"{pnp}.sfx[{si}].text: 文字列が必要です")

        if narration_count > 2:
            advisories.append(
                f"Page {pno}: 説明枠(narration)が {narration_count} 個あります（目安: 1ページ2個程度。圧迫感・情報過多演出であれば維持可）。"
            )

    return errors, advisories


def render_script_markdown(doc):
    lines = [f"# {doc['title']}（日本語漫画台本）", ""]
    if doc.get("source_novel_excerpt"):
        lines.extend([f"> 原作抜粋: {doc['source_novel_excerpt']}", ""])

    char_names = {c["id"]: c["name"] for c in doc["characters"]}
    lines.append("## 登場人物")
    for c in doc["characters"]:
        lines.append(f"- **{c['name']}** (`{c['id']}`): {c['appearance_jp']}" + (f" — {c['personality_note']}" if c.get("personality_note") else ""))
    lines.append("")

    for page in doc["pages"]:
        sp = page["story_position"]
        lines.append(f"## Page {page['page']} · {page['scene_name']} (`{sp['beat']}` · {len(page['panels'])}コマ)")
        lines.append(f"- **前段までの状況**: {page['context_before']}")
        lines.append(f"- **ページ位置・狙い**: {sp['summary']}")
        if sp.get("page_end_hook"):
            lines.append(f"- **引き・余韻**: {sp['page_end_hook']}")
        if page.get("pacing_note"):
            lines.append(f"- **テンポメモ**: {page['pacing_note']}")
        lines.append("")

        for panel in page["panels"]:
            vis = panel["visual_jp"]
            lines.append(f"### コマ {panel['panel']}（サイズ感: `{panel['panel_scale']}` · ショット: `{vis['shot_hint']}`）")
            lines.append(f"- **物語上の役割**: {panel['story_role']}")
            if panel.get("context_up_to_here"):
                lines.append(f"- **直前からの流れ**: {panel['context_up_to_here']}")
            if vis["characters"]:
                cdesc = " / ".join(
                    f"{char_names.get(c['id'], c['id'])}: 表情=「{c['expression_jp']}」, 動作=「{c['pose_jp']}」"
                    for c in vis["characters"]
                )
                lines.append(f"- **人物描写**: {cdesc}")
            lines.append(f"- **背景**: {vis['background_jp']}" + (f"（効果: {vis['effect_hint']}）" if vis.get("effect_hint") else ""))
            if panel["dialogue"]:
                lines.append("- **セリフ・モノローグ**:")
                for dlg in panel["dialogue"]:
                    spk = char_names.get(dlg["speaker"], dlg["speaker"])
                    tone = f" / {dlg['tone_hint']}" if dlg.get("tone_hint") else ""
                    shape_h = f" / shape={dlg['balloon_shape_hint']}" if dlg.get("balloon_shape_hint") else ""
                    tail_h = f" / tail={dlg['tail_style_hint']}" if dlg.get("tail_style_hint") else ""
                    lines.append(f"  {dlg['order']}. **{spk}** [{dlg['type']}{shape_h}{tail_h}{tone}]: 「{dlg['text'].replace(chr(10), ' / ')}」")
            else:
                lines.append("- **セリフ**: （無言・間）")
            if panel["sfx"]:
                sdesc = "、".join(f"「{s['text']}」" + (f"({s['nuance']})" if s.get("nuance") else "") for s in panel["sfx"])
                lines.append(f"- **オノマトペ**: {sdesc}")
            lines.append(f"- **演出意図**: {panel['direction_intent']}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def parse_patterns_yaml(text):
    """patterns.yaml (export_outputs.py 生成形式) を標準ライブラリのみで簡易読み込みする。"""
    pages = []
    cur_page = None
    cur_panel = None
    in_panels = False

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped == "pages:":
            continue
        if line.startswith("  - page:"):
            cur_page = {"page": int(stripped.split(":", 1)[1].strip()), "panels": []}
            pages.append(cur_page)
            cur_panel = None
            in_panels = False
            continue
        if cur_page is None:
            continue
        if stripped == "panels:":
            in_panels = True
            continue
        if in_panels and line.startswith("      - panel:"):
            cur_panel = {"panel": int(stripped.split(":", 1)[1].strip())}
            cur_page["panels"].append(cur_panel)
            continue
        if ":" in stripped:
            k, v = [p.strip() for p in stripped.split(":", 1)]
            if v.startswith('"') or v.startswith("["):
                try:
                    v = json.loads(v)
                except json.JSONDecodeError:
                    pass
            elif v == "true":
                v = True
            elif v == "false":
                v = False
            elif re.match(r"^-?\d+(?:\.\d+)?$", v):
                v = float(v) if "." in v else int(v)
            if cur_panel is not None and line.startswith("        "):
                cur_panel[k] = v
            elif not in_panels and line.startswith("    "):
                cur_page[k] = v
    return pages


SKILLS_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STYLE_PATTERN_PATHS = {
    "surreal-gag": os.path.join(SKILLS_ROOT, "manga-style-surreal-gag", "references", "comedy_7p_patterns.yaml"),
}


def suggest_patterns(patterns_path=None, beat=None, limit=3, style=None):
    if patterns_path:
        target_path = patterns_path
    elif style:
        if style not in STYLE_PATTERN_PATHS:
            known = ", ".join(sorted(STYLE_PATTERN_PATHS))
            raise ValueError(f"未知の作風スタイル '{style}' です（利用可能: {known}）")
        target_path = STYLE_PATTERN_PATHS[style]
    else:
        raise ValueError("patterns パス または --style <style> を明示指定してください（未指定時の既定作風は適用しません）")

    with open(target_path, "r", encoding="utf-8-sig") as f:
        pages = parse_patterns_yaml(f.read())
    matched = [p for p in pages if not beat or p.get("beat") == beat]
    if not matched and beat:
        matched = pages
    selected = matched[:limit]
    if not selected:
        return "（参照可能な構造パターンがありません）"

    out = [f"# 参考構造パターン候補（絶対ルールではなく選択肢 · beat={beat or 'all'}）", ""]
    for p in selected:
        extra_bits = []
        if p.get("silent_panel_count") is not None:
            extra_bits.append(f"無言コマ={p['silent_panel_count']}")
        if p.get("max_to_min_area_ratio") is not None:
            extra_bits.append(f"面積落差={p['max_to_min_area_ratio']}x")
        extra = f", {', '.join(extra_bits)}" if extra_bits else ""
        out.append(
            f"- 参考Page {p.get('page')} (`beat={p.get('beat')}`, コマ数={p.get('panel_count')}, 総セリフ数={p.get('dialogue_count')}, 総文字数={p.get('total_dialogue_chars')}{extra}): {p.get('page_flow_note') or p.get('summary')}"
        )
        for pn in p.get("panels", []):
            silent_tag = " [無言]" if pn.get("is_silent") is True else ""
            tails_str = f", tails={pn.get('dialogue_tail_styles')}" if pn.get("dialogue_tail_styles") is not None else ""
            out.append(
                f"  - コマ{pn.get('panel')}{silent_tag}: 占有比={pn.get('area_ratio')}, shot={pn.get('shot')}, shapes={pn.get('dialogue_shapes')}{tails_str}, 文字数={pn.get('dialogue_char_counts')} ({pn.get('direction_note')})"
            )
    return "\n".join(out)


def scale_weight(scale):
    return {"large": 1.6, "medium": 1.0, "small": 0.65}.get(scale, 1.0)


def choose_layout_and_rects(panels):
    n = len(panels)
    if n == 1:
        return "full", [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}]
    if n == 2:
        return "2A", [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.35}, {"x": 0.0, "y": 0.365, "w": 1.0, "h": 0.635}]
    if n == 3:
        return "3step_emphasis", [
            {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.27},
            {"x": 0.0, "y": 0.285, "w": 1.0, "h": 0.27},
            {"x": 0.0, "y": 0.57, "w": 1.0, "h": 0.43}
        ]
    if n == 4:
        return "4_grid", [
            {"x": 0.51, "y": 0.0, "w": 0.49, "h": 0.493},
            {"x": 0.0, "y": 0.0, "w": 0.49, "h": 0.493},
            {"x": 0.51, "y": 0.507, "w": 0.49, "h": 0.493},
            {"x": 0.0, "y": 0.507, "w": 0.49, "h": 0.493}
        ]

    # 5コマ以上: custom で縦積みの比率割り当てを生成（後段で微調整前提）
    gutter = 0.015
    usable_h = max(0.2, 1.0 - gutter * (n - 1))
    weights = [scale_weight(p["panel_scale"]) for p in panels]
    total_w = sum(weights)
    rects = []
    cur_y = 0.0
    for idx, wgt in enumerate(weights):
        h = round(usable_h * (wgt / total_w), 4)
        if idx == n - 1:
            h = round(max(0.03, 1.0 - cur_y), 4)
        rects.append({"x": 0.0, "y": round(cur_y, 4), "w": 1.0, "h": h})
        cur_y += h + gutter
    return "custom", rects


def infer_balloon_presets(dlg):
    """台詞の type / tone_hint / 明示ヒントから balloon.shape(11種) と tail.style(5種) を推定する。"""
    dtype = dlg["type"]
    tone = dlg.get("tone_hint", "") or ""
    explicit_shape = dlg.get("balloon_shape_hint")
    explicit_tail = dlg.get("tail_style_hint")

    if explicit_shape in VALID_BALLOON_SHAPES:
        shape = explicit_shape
    elif any(k in tone for k in ["枠なし", "枠外", "浮き文字"]):
        shape = "none"
    elif dtype == "narration" and any(k in tone for k in ["回想", "過去", "記憶", "記録", "強調枠", "二重枠"]):
        shape = "double_box"
    elif dtype == "narration":
        shape = "box"
    elif dtype == "thought" and any(k in tone for k in ["心の叫び", "閃", "衝撃", "電撃", "気付き", "焦り", "パニック", "切迫"]):
        shape = "flash"
    elif dtype == "thought":
        shape = "thought"
    elif any(k in tone for k in ["絶叫", "爆笑", "激しいツッコミ", "炸裂"]):
        shape = "burst"
    elif any(k in tone for k in ["怒", "叫", "驚", "威圧", "ツッコミ"]):
        shape = "jagged"
    elif any(k in tone for k in ["小声", "ひそひそ", "内緒", "ささや"]):
        shape = "dashed"
    elif any(k in tone for k in ["震", "弱気", "不安", "動揺", "涙"]):
        shape = "wavy"
    elif any(k in tone for k in ["端末", "スマホ", "メール", "機械", "穏やか", "優し", "柔らか"]):
        shape = "rounded"
    else:
        shape = "ellipse"

    if explicit_tail in VALID_TAIL_STYLES:
        tail_style = explicit_tail
    elif shape in {"box", "double_box", "flash", "wavy", "dashed", "none"}:
        tail_style = "none"
    elif shape == "thought":
        tail_style = "dots"
    elif shape == "burst" or any(k in tone for k in ["稲妻", "電撃", "激し"]):
        tail_style = "zigzag"
    elif shape == "rounded" or any(k in tone for k in ["カーブ", "柔ら", "余韻"]):
        tail_style = "curved"
    else:
        tail_style = "triangle"

    return shape, tail_style


def infer_balloon_shape(dlg):
    return infer_balloon_presets(dlg)[0]


def to_master_skeleton(doc):
    """日本語漫画台本 JSON から Manga Gitflow (master.schema.json) 準拠の初期骨格JSONを生成する。"""
    chars = []
    char_ids = set()
    for ch in doc["characters"]:
        chars.append({
            "id": ch["id"],
            "name": ch["name"],
            "prompt": f"manga character {ch['name']}; {ch['appearance_jp']}; clean monochrome lineart"
        })
        char_ids.add(ch["id"])

    # speaker に narrator や unknown がある場合は master 契約上 characters[] へ登録必須
    needed_extra = set()
    for page in doc["pages"]:
        for panel in page["panels"]:
            if not panel["visual_jp"]["characters"]:
                needed_extra.add("unknown")
            for dlg in panel["dialogue"]:
                if dlg["speaker"] not in char_ids:
                    needed_extra.add(dlg["speaker"])
    for extra in sorted(needed_extra):
        chars.append({
            "id": extra,
            "name": "ナレーション" if extra == "narrator" else "不明",
            "prompt": "non-character narrator or silhouette, monochrome manga"
        })
        char_ids.add(extra)

    scenes = []
    master_pages = []
    seed_base = 60000

    for page in doc["pages"]:
        pno = page["page"]
        scene_id = f"scene_p{pno:03d}"
        sp = page["story_position"]
        scenes.append({
            "id": scene_id,
            "name": page["scene_name"],
            "direction": f"前段: {page['context_before']} / 位置({sp['beat']}): {sp['summary']}"
        })

        layout_id, rects = choose_layout_and_rects(page["panels"])
        master_panels = []
        for idx, panel in enumerate(page["panels"]):
            pid = f"p{pno:03d}_{panel['panel']:02d}"
            vis = panel["visual_jp"]
            vchars = vis["characters"]
            primary_char = vchars[0]["id"] if vchars else ("unknown" if "unknown" in char_ids else doc["characters"][0]["id"])
            pose_jp = vchars[0]["pose_jp"] if vchars else "なし"
            expr_jp = vchars[0]["expression_jp"] if vchars else "通常"

            dialogues = []
            d_count = max(1, len(panel["dialogue"]))
            for d_idx, dlg in enumerate(panel["dialogue"][:10]):
                did = f"d{pno:03d}_{panel['panel']:02d}_{d_idx + 1:02d}"
                # 右→左の初期仮配置（後段 manga-script-pack や Studio で調整）
                bx = round(max(0.04, 0.74 - d_idx * (0.68 / d_count)), 3)
                shape, tail_style = infer_balloon_presets(dlg)
                balloon_obj = {
                    "x": bx,
                    "y": 0.08,
                    "w": 0.2,
                    "h": 0.58,
                    "shape": shape
                }
                if tail_style != "none":
                    balloon_obj["tail"] = {
                        "x": round(min(0.96, bx + 0.1), 3),
                        "y": 0.72,
                        "style": tail_style
                    }
                dialogues.append({
                    "id": did,
                    "speaker": dlg["speaker"],
                    "text": dlg["text"],
                    "direction_note": dlg.get("tone_hint")
                        and f"[{panel['story_role']}] {dlg['tone_hint']} / {panel['direction_intent']}"
                        or f"[{panel['story_role']}] {panel['direction_intent']}",
                    "direction": "vertical",
                    "type": dlg["type"],
                    "balloon": balloon_obj
                })

            sfx_items = []
            for s_idx, sfx in enumerate(panel["sfx"][:20]):
                sfx_items.append({
                    "id": f"sfx{pno:03d}_{panel['panel']:02d}_{s_idx + 1:02d}",
                    "text": sfx["text"],
                    "image": None,
                    "x": 0.1,
                    "y": round(min(0.8, 0.12 + s_idx * 0.14), 3),
                    "w": 0.28,
                    "h": 0.14,
                    "rotation": -8,
                    "font_family": "rock"
                })

            master_panels.append({
                "id": pid,
                "direction": f"[{panel['story_role']}] {vis['background_jp']} / {panel['direction_intent']}",
                "visual": {
                    "character": primary_char,
                    "shot": SHOT_TO_MASTER.get(vis["shot_hint"], "medium"),
                    "pose": pose_jp,
                    "expression": expr_jp,
                    "prompt": f"TODO(manga-script-packで英語プロンプトへ展開): {vis['shot_hint']}, {pose_jp}, {expr_jp}, {vis['background_jp']}",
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
                    "rect": rects[idx]
                },
                "background": {"type": "white", "prompt": vis["background_jp"]},
                "effects": "none",
                "manual_override": False,
                "dialogue": dialogues,
                "sfx": sfx_items,
                "asset": {"source": "generated", "locked": False, "file": None}
            })

        master_pages.append({
            "id": f"page_{pno:03d}",
            "scene_id": scene_id,
            "layout_id": layout_id,
            "panels": master_panels
        })

    return {
        "schema_version": "1.0",
        "title": doc["title"],
        "subtitle": "第1話（台本からの骨格変換）",
        "page_size": {"width": 800, "height": 1120},
        "style": {
            "visual": "monochrome japanese manga, clean ink lineart, screentones, no lettering, no balloons, no panel borders",
            "text": {"font_size": 16, "line_height": 1.35, "font_family": "sans-serif"}
        },
        "characters": chars,
        "scenes": scenes,
        "pages": master_pages
    }


def main():
    # Windows の既定 stdout は cp932 なので、参考パターン中の「·」などが
    # UnicodeEncodeError になる。UnicodeEncodeError は ValueError の派生なので
    # 下の except ValueError に吸われて "[PATTERN ERROR]" として exit 2 してしまう。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="小説→日本語漫画台本スキル用ツール")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="日本語台本 JSON を検証")
    p_val.add_argument("input")
    p_val.add_argument("--clean-out")

    p_md = sub.add_parser("render-md", help="台本 JSON から日本語台本 Markdown を生成")
    p_md.add_argument("input")
    p_md.add_argument("--out")

    p_pat = sub.add_parser("suggest-patterns", help="patterns.yaml または --style から参考構造パターンを表示")
    p_pat.add_argument("patterns", nargs="?", help="パターンYAMLパス（--style 指定時は省略可）")
    p_pat.add_argument("--style", help="明示適用する作風スタイル名（例: surreal-gag）")
    p_pat.add_argument("--beat")
    p_pat.add_argument("--limit", type=int, default=3)

    p_sk = sub.add_parser("to-master-skeleton", help="Manga Gitflow 互換の骨格 master.json を生成")
    p_sk.add_argument("input")
    p_sk.add_argument("--out", required=True)

    args = ap.parse_args()

    if args.cmd == "suggest-patterns":
        try:
            print(suggest_patterns(args.patterns, beat=args.beat, limit=args.limit, style=args.style))
        except ValueError as exc:
            print(f"[PATTERN ERROR] {exc}", file=sys.stderr)
            sys.exit(2)
        return

    with open(args.input, "r", encoding="utf-8-sig") as f:
        data = json.loads(strip_code_fences(f.read()))

    errors, advisories = validate_script(data)
    if errors:
        print(f"[SCRIPT VALIDATION ERROR] {len(errors)}件:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        sys.exit(1)

    for adv in advisories:
        print(f"[ADVISORY] {adv}", file=sys.stderr)

    if args.cmd == "validate":
        if args.clean_out:
            os.makedirs(os.path.dirname(os.path.abspath(args.clean_out)), exist_ok=True)
            with open(args.clean_out, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        total_panels = sum(len(p["panels"]) for p in data["pages"])
        print(f"OK: pages={len(data['pages'])} panels={total_panels}")
    elif args.cmd == "render-md":
        md = render_script_markdown(data)
        if args.out:
            os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(md)
            print(args.out)
        else:
            print(md)
    elif args.cmd == "to-master-skeleton":
        master = to_master_skeleton(data)
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(master, f, ensure_ascii=False, indent=2)
        print(args.out)


if __name__ == "__main__":
    main()
