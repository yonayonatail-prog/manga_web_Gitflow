#!/usr/bin/env python3
"""
combat_extractor.py — 戦闘・演出文法抽出パイプラインの検証・監査・追跡・マージ・レビューツール

【責務】
1. validate: 観測事実・認知ビート・演出文法のスキーマ整合性チェック
2. audit: 出典不一致・原画像未検証・コマ順誤り・根拠不足を明確に区別した診断ログ出力
3. trace: 文法ルールから解釈・観測事実・コマ・実画像ファイルへの完全逆引きトレーサビリティ検証
4. merge: 検証済み文法のみを正本ライブラリへ統合（未検証データの混入を厳格に阻止）
5. review: 人間レビュアーによる承認・却下（原画像未確認データの承認を禁止）
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False


VALID_CATEGORIES = {
    "information_asymmetry",
    "prediction_and_reversal",
    "action_continuity",
    "delayed_reveal",
    "cognitive_overload",
    "spatial_anchoring",
    "tension_escalation"
}

VALID_ACTION_TYPES = {
    "perception",
    "tactical_analysis",
    "feint_attempt",
    "bait_setup",
    "decision",
    "execution",
    "counter_reaction",
    "consequence_reveal",
    "status_shift"
}

VALID_MAPPING_TYPES = {"one_to_one", "one_to_many", "many_to_one", "off_panel"}
VALID_REVIEW_STATUSES = {"pending", "approved", "rejected"}

# 主観・推論語彙の検出用ワード（観測事実への混入禁止）
SUBJECTIVE_WORDS = ["伏線", "油断", "焦り", "覚悟", "策略", "心理", "誘導するため", "企み", "意図的"]


def load_file(filepath):
    path = Path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {filepath}")
    text = path.read_text(encoding="utf-8")
    if path.suffix in [".yaml", ".yml"]:
        if HAS_YAML:
            return yaml.safe_load(text)
        else:
            try:
                return json.loads(text)
            except Exception:
                raise RuntimeError("PyYAML is required to parse .yaml files. Please install PyYAML or pass JSON.")
    return json.loads(text)


def save_file(data, filepath):
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix in [".yaml", ".yml"] and HAS_YAML:
        with open(path, "w", encoding="utf-8") as f:
            yaml.dump(data, f, allow_unicode=True, sort_keys=False, indent=2)
    else:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def validate_observation(data):
    errors = []
    if not isinstance(data, dict):
        return ["Observation data must be an object"]
    if "scene_id" not in data or not isinstance(data["scene_id"], str):
        errors.append("Missing or invalid 'scene_id'")
    
    # verification field check
    ver = data.get("verification")
    if not isinstance(ver, dict):
        errors.append("Missing 'verification' object in observation")
    else:
        if "source_verified" not in ver or not isinstance(ver["source_verified"], bool):
            errors.append("verification.source_verified must be a boolean")
        if "visual_verified" not in ver or not isinstance(ver["visual_verified"], bool):
            errors.append("verification.visual_verified must be a boolean")

    if "source" not in data or not isinstance(data["source"], dict):
        errors.append("Missing or invalid 'source'")
    elif "work_title" not in data["source"] or "author" not in data["source"]:
        errors.append("source must contain 'work_title' and 'author'")

    pages = data.get("pages", [])
    if not isinstance(pages, list) or len(pages) == 0:
        errors.append("pages must be a non-empty array")
    else:
        for p_idx, page in enumerate(pages):
            p_num = page.get("page_number")
            if not isinstance(p_num, int) or p_num < 1:
                errors.append(f"pages[{p_idx}]: invalid 'page_number'")
            panels = page.get("panels", [])
            if not isinstance(panels, list) or len(panels) == 0:
                errors.append(f"pages[{p_idx}]: must contain at least one panel")
            for pan_idx, panel in enumerate(panels):
                pan_id = panel.get("panel_id")
                if not pan_id or not re.match(r"^P[0-9]{2,3}_[0-9]{2}$", str(pan_id)):
                    errors.append(f"pages[{p_idx}].panels[{pan_idx}]: invalid panel_id format (must be Pxx_xx)")
                rect = panel.get("rect_ratio")
                if not isinstance(rect, list) or len(rect) != 4 or not all(isinstance(v, (int, float)) for v in rect):
                    errors.append(f"panel {pan_id}: rect_ratio must be [x, y, w, h] floats")
                if "shot" not in panel:
                    errors.append(f"panel {pan_id}: missing 'shot'")
                if "subjects" not in panel or not isinstance(panel["subjects"], list):
                    errors.append(f"panel {pan_id}: missing 'subjects' array")
                if "actions_observed" not in panel or not isinstance(panel["actions_observed"], list):
                    errors.append(f"panel {pan_id}: missing 'actions_observed' array")
    return errors


def validate_beats(data, observation_data=None):
    errors = []
    if not isinstance(data, dict):
        return ["Beats data must be an object"]
    if "scene_id" not in data or not isinstance(data["scene_id"], str):
        errors.append("Missing or invalid 'scene_id'")

    known_panels = set()
    if observation_data:
        for page in observation_data.get("pages", []):
            for panel in page.get("panels", []):
                known_panels.add(panel.get("panel_id"))

    beats = data.get("beats", [])
    if not isinstance(beats, list) or len(beats) == 0:
        errors.append("beats must be a non-empty array")
    else:
        for b_idx, beat in enumerate(beats):
            b_id = beat.get("beat_id")
            if not b_id or not re.match(r"^beat_[0-9]{2,3}$", str(b_id)):
                errors.append(f"beats[{b_idx}]: invalid beat_id (must be beat_xx)")
            if not beat.get("actor"):
                errors.append(f"beat {b_id}: missing 'actor'")
            act_type = beat.get("action_type")
            if act_type not in VALID_ACTION_TYPES:
                errors.append(f"beat {b_id}: invalid action_type '{act_type}'")
            if not beat.get("tactical_intent"):
                errors.append(f"beat {b_id}: missing 'tactical_intent'")
            
            # Information state check
            info = beat.get("information_state")
            if not isinstance(info, dict):
                errors.append(f"beat {b_id}: missing 'information_state' object")
            else:
                for req_key in ["actor_awareness", "opponent_awareness", "reader_awareness"]:
                    if req_key not in info:
                        errors.append(f"beat {b_id}: information_state missing '{req_key}'")

            # Mapping check
            mapping = beat.get("panel_mapping")
            if not isinstance(mapping, dict):
                errors.append(f"beat {b_id}: missing 'panel_mapping'")
            else:
                m_type = mapping.get("mapping_type")
                if m_type not in VALID_MAPPING_TYPES:
                    errors.append(f"beat {b_id}: invalid mapping_type '{m_type}'")
                p_ids = mapping.get("panel_ids", [])
                if m_type != "off_panel" and len(p_ids) == 0:
                    errors.append(f"beat {b_id}: mapping_type '{m_type}' requires at least one panel_id")
                if known_panels:
                    for pid in p_ids:
                        if pid not in known_panels:
                            errors.append(f"beat {b_id}: panel_id '{pid}' does not exist in observation")
    return errors


def validate_grammar(data):
    errors = []
    if not isinstance(data, dict):
        return ["Grammar data must be an object"]
    grammars = data.get("grammars", [])
    if not isinstance(grammars, list) or len(grammars) == 0:
        return ["'grammars' must be a non-empty array"]

    for g_idx, g in enumerate(grammars):
        gid = g.get("grammar_id")
        if not gid or not re.match(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$", str(gid)):
            errors.append(f"grammars[{g_idx}]: invalid grammar_id format '{gid}' (must be functional dot-notation like category.feature)")
        cat = g.get("category")
        if cat not in VALID_CATEGORIES:
            errors.append(f"grammar {gid}: invalid category '{cat}'")
        for req in ["name", "principle", "mechanism", "review_status"]:
            if not g.get(req):
                errors.append(f"grammar {gid}: missing '{req}'")
        
        status = g.get("review_status")
        if status not in VALID_REVIEW_STATUSES:
            errors.append(f"grammar {gid}: invalid review_status '{status}'")

        conds = g.get("applicable_conditions", [])
        if not isinstance(conds, list) or len(conds) == 0:
            errors.append(f"grammar {gid}: applicable_conditions must be a non-empty array")

        fails = g.get("failure_modes", [])
        if not isinstance(fails, list) or len(fails) == 0:
            errors.append(f"grammar {gid}: failure_modes must be a non-empty array (anti-patterns required)")

        sources = g.get("sources", [])
        if not isinstance(sources, list) or len(sources) == 0:
            errors.append(f"grammar {gid}: sources must be a non-empty array")
        else:
            all_verified = True
            for s_idx, src in enumerate(sources):
                sid = src.get("source_id")
                if not sid:
                    errors.append(f"grammar {gid}.sources[{s_idx}]: missing source_id")
                if not src.get("author") or not src.get("work_title"):
                    errors.append(f"grammar {gid} source {sid}: author and work_title are required")
                
                s_ver = src.get("source_verified")
                v_ver = src.get("visual_verified")
                if not isinstance(s_ver, bool) or not isinstance(v_ver, bool):
                    errors.append(f"grammar {gid} source {sid}: 'source_verified' and 'visual_verified' boolean flags are required")
                elif not s_ver or not v_ver:
                    all_verified = False

                conf = src.get("confidence")
                if not isinstance(conf, (int, float)) or conf < 0.0 or conf > 1.0:
                    errors.append(f"grammar {gid} source {sid}: confidence must be a float between 0.0 and 1.0")
                if not src.get("hypothesis"):
                    errors.append(f"grammar {gid} source {sid}: missing 'hypothesis'")
                if not src.get("referenced_panels") or len(src["referenced_panels"]) == 0:
                    errors.append(f"grammar {gid} source {sid}: referenced_panels must not be empty")
                if not src.get("observation_refs") or len(src["observation_refs"]) == 0:
                    errors.append(f"grammar {gid} source {sid}: observation_refs must not be empty (traceability required)")

            # 原画像・書誌未確認のデータが approved になっている場合は不正として弾く
            if status == "approved" and not all_verified:
                errors.append(f"grammar {gid}: review_status cannot be 'approved' because one or more sources are not fully verified (source_verified and visual_verified must both be true). Must be 'pending' or 'rejected'.")

    return errors


def audit_diagnostics(observation_data=None, beats_data=None, grammar_data=None):
    """
    観測の誤り、コマ順の誤り、解釈の根拠不足、出典不一致を明確に区別した診断ログを生成する。
    """
    diagnostics = {
        "status": "PASS",
        "SOURCE_MISMATCH": [],
        "VISUAL_UNVERIFIED": [],
        "OBSERVATION_ERROR": [],
        "READING_ORDER_ERROR": [],
        "INSUFFICIENT_EVIDENCE": []
    }

    # 1. 観測データの監査
    if observation_data:
        scene_id = observation_data.get("scene_id", "")
        src = observation_data.get("source", {})
        work = src.get("work_title", "")
        ch = src.get("chapter", "")
        ver = observation_data.get("verification", {})

        # 出典照合ルール: HUNTER×HUNTER No.108 と ヒソカvsカストロ の不一致検出
        if "HUNTER" in work.upper():
            has_no108 = "108" in ch or "その4" in ch
            has_hisoka_kastro = any(k in scene_id.lower() for k in ["hisoka", "kastro", "castro"])
            if not has_hisoka_kastro:
                # 観測テキストや被写体からも検査
                all_text = json.dumps(observation_data, ensure_ascii=False)
                if ("ヒソカ" in all_text or "カストロ" in all_text or "トランプ" in all_text) and has_no108:
                    has_hisoka_kastro = True

            if has_no108 and has_hisoka_kastro:
                diagnostics["SOURCE_MISMATCH"].append({
                    "target": f"source: {work} / {ch} / {scene_id}",
                    "detail": "HUNTER×HUNTER No.108（ヨークシン編『9月3日 その4』）と、天空闘技場編の『ヒソカvsカストロ戦』の内容が一致しません。No.108にカストロ戦は存在しません（カストロ戦はNo.51〜55）。書誌情報の不一致です。"
                })

        # visual_verified の確認
        if not ver.get("visual_verified"):
            diagnostics["VISUAL_UNVERIFIED"].append({
                "target": f"observation: {scene_id}",
                "detail": "原画像ピクセルとの照合（visual_verified）が行われていません。実画像が未確認のため実証済み扱いできません。"
            })

        # 各ページの画像実在チェックとコマ順（読順）チェック
        for page in observation_data.get("pages", []):
            p_num = page.get("page_number")
            img_file = page.get("image_file")
            if img_file:
                if not Path(img_file).exists():
                    diagnostics["VISUAL_UNVERIFIED"].append({
                        "target": f"page {p_num}: {img_file}",
                        "detail": f"指定された原画像ファイル '{img_file}' がディスク上に存在しません。"
                    })

            # コマ順チェック（日本の漫画の右開き読順: 右から左、上から下）
            panels = page.get("panels", [])
            for i in range(1, len(panels)):
                prev_rect = panels[i-1].get("rect_ratio", [0,0,0,0])
                curr_rect = panels[i].get("rect_ratio", [0,0,0,0])
                prev_x, prev_y = prev_rect[0], prev_rect[1]
                curr_x, curr_y = curr_rect[0], curr_rect[1]
                
                # 前のコマより明らかに右上にある場合は読順の誤り
                # （同一段で左から右に進んでいる、または下のコマから上のコマへ逆流している）
                if curr_y < prev_y - 0.1 and curr_x > prev_x + 0.2:
                    diagnostics["READING_ORDER_ERROR"].append({
                        "target": f"page {p_num}: {panels[i-1].get('panel_id')} -> {panels[i].get('panel_id')}",
                        "detail": f"コマ順が日本の漫画読順（右上から左下）に反しています。{panels[i].get('panel_id')} が前のコマより右上に配置されています。"
                    })

            # 観測の誤り（事実記述への主観語彙混入チェック）
            for pan in panels:
                pan_id = pan.get("panel_id")
                obs_texts = pan.get("actions_observed", [])
                for ot in obs_texts:
                    for sw in SUBJECTIVE_WORDS:
                        if sw in ot:
                            diagnostics["OBSERVATION_ERROR"].append({
                                "target": f"panel {pan_id}: {ot}",
                                "detail": f"観測事実の中に主観・演出推論語彙 '{sw}' が混入しています。推論は解釈フェーズに分離してください。"
                            })

    # 2. ビートデータの監査
    if beats_data:
        beats = beats_data.get("beats", [])
        for b in beats:
            bid = b.get("beat_id")
            mapping = b.get("panel_mapping", {})
            m_type = mapping.get("mapping_type")
            p_ids = mapping.get("panel_ids", [])
            if m_type == "one_to_many" and len(p_ids) < 2:
                diagnostics["OBSERVATION_ERROR"].append({
                    "target": f"beat {bid}",
                    "detail": f"mapping_type が 'one_to_many' ですが、panel_ids が {len(p_ids)} 件しか指定されていません。"
                })

    # 3. 文法データの監査
    if grammar_data:
        for g in grammar_data.get("grammars", []):
            gid = g.get("grammar_id")
            for src in g.get("sources", []):
                sid = src.get("source_id")
                conf = src.get("confidence", 0.0)
                obs_refs = src.get("observation_refs", [])
                alts = src.get("alternative_hypotheses", [])
                s_ver = src.get("source_verified", False)
                v_ver = src.get("visual_verified", False)

                if not v_ver:
                    diagnostics["VISUAL_UNVERIFIED"].append({
                        "target": f"grammar {gid} / source {sid}",
                        "detail": "原画像未確認 (visual_verified: false)。原画像との直接照合が行われていません。"
                    })
                if not s_ver:
                    diagnostics["SOURCE_MISMATCH"].append({
                        "target": f"grammar {gid} / source {sid}",
                        "detail": "書誌情報未確認または不一致 (source_verified: false)。"
                    })

                # 解釈の根拠不足チェック
                if conf >= 0.85 and len(obs_refs) < 2:
                    diagnostics["INSUFFICIENT_EVIDENCE"].append({
                        "target": f"grammar {gid} / source {sid}",
                        "detail": f"確信度が {conf} と高水準ですが、観測根拠(observation_refs)が {len(obs_refs)} 件しかありません。"
                    })
                if conf < 0.95 and len(alts) == 0:
                    diagnostics["INSUFFICIENT_EVIDENCE"].append({
                        "target": f"grammar {gid} / source {sid}",
                        "detail": f"確信度が {conf}（1.0未満）ですが、代替仮説(alternative_hypotheses)が記録されていません。推論の多角性が不足しています。"
                    })

    # ステータス判定
    has_issues = any(len(diagnostics[k]) > 0 for k in [
        "SOURCE_MISMATCH", "VISUAL_UNVERIFIED", "OBSERVATION_ERROR", "READING_ORDER_ERROR", "INSUFFICIENT_EVIDENCE"
    ])
    if has_issues:
        diagnostics["status"] = "FAIL"

    return diagnostics


def trace_grammar(grammar_data, observation_data=None, beats_data=None):
    report = {
        "status": "PASS",
        "total_grammars": len(grammar_data.get("grammars", [])),
        "total_sources": 0,
        "traced_sources": 0,
        "broken_traces": [],
        "image_traces": [],
        "provenance_summary": {}
    }

    obs_panels = {}
    page_images = {}
    if observation_data:
        for p in observation_data.get("pages", []):
            p_num = p.get("page_number")
            img = p.get("image_file")
            if img:
                page_images[p_num] = img
            for pan in p.get("panels", []):
                pid = pan.get("panel_id")
                obs_panels[pid] = {
                    "page": p_num,
                    "rect": pan.get("rect_ratio"),
                    "image_file": img
                }

    for g in grammar_data.get("grammars", []):
        gid = g.get("grammar_id")
        sources = g.get("sources", [])
        report["total_sources"] += len(sources)

        for src in sources:
            sid = src.get("source_id")
            author = src.get("author")
            work = src.get("work_title")
            panels = src.get("referenced_panels", [])
            obs_refs = src.get("observation_refs", [])
            v_ver = src.get("visual_verified", False)

            prov_key = f"{author} - {work}"
            report["provenance_summary"][prov_key] = report["provenance_summary"].get(prov_key, 0) + 1

            trace_errors = []
            if not obs_refs:
                trace_errors.append(f"文法 {gid} (出典 {sid}) に観測根拠(observation_refs)がありません")
            if not panels:
                trace_errors.append(f"文法 {gid} (出典 {sid}) に参照コマ(referenced_panels)がありません")
            
            # コマの実在および実画像追跡チェック
            if obs_panels:
                for pid in panels:
                    if pid not in obs_panels:
                        trace_errors.append(f"文法 {gid} の参照コマ '{pid}' が観測データ内に見つかりません")
                    else:
                        pan_info = obs_panels[pid]
                        img_path = pan_info.get("image_file")
                        img_exists = bool(img_path and Path(img_path).exists())
                        report["image_traces"].append({
                            "grammar_id": gid,
                            "source_id": sid,
                            "panel_id": pid,
                            "image_file": img_path,
                            "image_exists_on_disk": img_exists,
                            "status": "VERIFIED_WITH_IMAGE" if img_exists else ("VISUAL_UNVERIFIED" if not v_ver else "IMAGE_MISSING")
                        })

            if trace_errors:
                report["broken_traces"].extend(trace_errors)
            else:
                report["traced_sources"] += 1

    if report["broken_traces"]:
        report["status"] = "FAIL"
    return report


def merge_grammars(base_data, incoming_data, allow_unverified=False):
    """
    新規に抽出された文法を既存ライブラリにマージする。
    原画像未確認（visual_verified: false）のデータは、allow_unverified=True が明示されない限り拒絶する。
    """
    # 未確認データの検査
    unverified_sources = []
    for g in incoming_data.get("grammars", []):
        gid = g.get("grammar_id")
        for src in g.get("sources", []):
            if not src.get("visual_verified") or not src.get("source_verified"):
                unverified_sources.append(f"{gid} ({src.get('source_id')})")

    if unverified_sources and not allow_unverified:
        raise PermissionError(
            f"未確認データ（visual_verified: false または source_verified: false）の正本マージは禁止されています。\n"
            f"未検証の文法・出典: {', '.join(unverified_sources)}\n"
            f"原画像との目視照合を完了するか、--allow-unverified を指定してください。"
        )

    merged = dict(base_data)
    existing_map = {g["grammar_id"]: g for g in merged.get("grammars", [])}

    added_count = 0
    merged_sources_count = 0

    for g in incoming_data.get("grammars", []):
        gid = g["grammar_id"]
        if gid in existing_map:
            target = existing_map[gid]
            existing_src_ids = {s["source_id"] for s in target.get("sources", [])}
            for src in g.get("sources", []):
                if src["source_id"] not in existing_src_ids:
                    target["sources"].append(src)
                    merged_sources_count += 1
            for cond in g.get("applicable_conditions", []):
                if cond not in target["applicable_conditions"]:
                    target["applicable_conditions"].append(cond)
            for fail in g.get("failure_modes", []):
                if fail not in target["failure_modes"]:
                    target["failure_modes"].append(fail)
        else:
            merged.setdefault("grammars", []).append(g)
            existing_map[gid] = g
            added_count += 1

    return merged, added_count, merged_sources_count


def update_review_status(grammar_data, grammar_id, status, notes=None):
    if status not in VALID_REVIEW_STATUSES:
        raise ValueError(f"Invalid status: {status}. Must be one of {VALID_REVIEW_STATUSES}")
    found = False
    for g in grammar_data.get("grammars", []):
        if g.get("grammar_id") == grammar_id:
            # approved にする場合、原画像確認済み（visual_verified）かつ書誌照合済み（source_verified）を強制
            if status == "approved":
                for src in g.get("sources", []):
                    sid = src.get("source_id")
                    if not src.get("visual_verified") or not src.get("source_verified"):
                        raise PermissionError(
                            f"文法 '{grammar_id}' (出典 '{sid}') は原画像未確認（visual_verified: false）または書誌不一致のため、"
                            f"approved に設定できません。原画像との照合を完了するまで pending に留める必要があります。"
                        )
            g["review_status"] = status
            if notes:
                g["reviewer_notes"] = notes
            found = True
            break
    if not found:
        raise KeyError(f"grammar_id '{grammar_id}' not found in grammar library")
    return grammar_data


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Manga Combat Extractor CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # validate
    val_parser = subparsers.add_parser("validate", help="Validate schema of observation, beats, or grammar")
    val_parser.add_argument("--observation", help="Path to observation JSON")
    val_parser.add_argument("--beats", help="Path to beats JSON")
    val_parser.add_argument("--grammar", help="Path to grammar YAML/JSON")

    # audit
    aud_parser = subparsers.add_parser("audit", help="Audit observation, beats, and grammar for mismatches and errors")
    aud_parser.add_argument("--observation", help="Path to observation JSON")
    aud_parser.add_argument("--beats", help="Path to beats JSON")
    aud_parser.add_argument("--grammar", help="Path to grammar YAML/JSON")
    aud_parser.add_argument("--json", action="store_true", help="Output diagnostic report in JSON format")

    # trace
    tr_parser = subparsers.add_parser("trace", help="Verify traceability from grammar back to observations and images")
    tr_parser.add_argument("--grammar", required=True, help="Path to grammar YAML/JSON")
    tr_parser.add_argument("--observation", help="Path to observation JSON")
    tr_parser.add_argument("--beats", help="Path to beats JSON")

    # merge
    mg_parser = subparsers.add_parser("merge", help="Merge new grammar into base library")
    mg_parser.add_argument("--base", required=True, help="Base grammar YAML/JSON")
    mg_parser.add_argument("--incoming", required=True, help="Incoming grammar YAML/JSON")
    mg_parser.add_argument("--output", required=True, help="Output grammar YAML/JSON")
    mg_parser.add_argument("--allow-unverified", action="store_true", help="Allow merging unverified sources (NOT recommended)")

    # review
    rev_parser = subparsers.add_parser("review", help="Update human review status")
    rev_parser.add_argument("--grammar-file", required=True, help="Target grammar file")
    rev_parser.add_argument("--grammar-id", required=True, help="Grammar ID to update")
    rev_parser.add_argument("--status", choices=list(VALID_REVIEW_STATUSES), required=True)
    rev_parser.add_argument("--notes", help="Reviewer notes")

    args = parser.parse_args()

    try:
        if args.command == "validate":
            total_errors = []
            obs_data = None
            if args.observation:
                obs_data = load_file(args.observation)
                errs = validate_observation(obs_data)
                if errs:
                    total_errors.append(f"=== Observation Errors ({len(errs)}) ===")
                    total_errors.extend(errs)
                else:
                    print(f"✓ Observation valid: {args.observation}")

            if args.beats:
                beats_data = load_file(args.beats)
                errs = validate_beats(beats_data, obs_data)
                if errs:
                    total_errors.append(f"=== Beats Errors ({len(errs)}) ===")
                    total_errors.extend(errs)
                else:
                    print(f"✓ Beats valid: {args.beats}")

            if args.grammar:
                g_data = load_file(args.grammar)
                errs = validate_grammar(g_data)
                if errs:
                    total_errors.append(f"=== Grammar Errors ({len(errs)}) ===")
                    total_errors.extend(errs)
                else:
                    print(f"✓ Grammar valid: {args.grammar}")

            if total_errors:
                print("\n".join(total_errors), file=sys.stderr)
                sys.exit(1)
            print("All schemas passed validation successfully.")

        elif args.command == "audit":
            obs_data = load_file(args.observation) if args.observation else None
            beats_data = load_file(args.beats) if args.beats else None
            g_data = load_file(args.grammar) if args.grammar else None
            diag = audit_diagnostics(obs_data, beats_data, g_data)

            if args.json:
                print(json.dumps(diag, ensure_ascii=False, indent=2))
            else:
                print(f"[抽出監査レポート] 判定: {diag['status']}")
                for cat in ["SOURCE_MISMATCH", "VISUAL_UNVERIFIED", "OBSERVATION_ERROR", "READING_ORDER_ERROR", "INSUFFICIENT_EVIDENCE"]:
                    items = diag[cat]
                    print(f"\n● {cat} ({len(items)}件):")
                    if not items:
                        print("  (該当なし)")
                    for it in items:
                        print(f"  - [{it['target']}] {it['detail']}")

            if diag["status"] != "PASS":
                sys.exit(1)

        elif args.command == "trace":
            g_data = load_file(args.grammar)
            obs_data = load_file(args.observation) if args.observation else None
            beats_data = load_file(args.beats) if args.beats else None
            report = trace_grammar(g_data, obs_data, beats_data)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if report["status"] != "PASS":
                sys.exit(1)

        elif args.command == "merge":
            base = load_file(args.base)
            inc = load_file(args.incoming)
            merged, added, m_sources = merge_grammars(base, inc, allow_unverified=args.allow_unverified)
            save_file(merged, args.output)
            print(f"Merged successfully: added {added} new grammars, integrated {m_sources} sources into existing grammars -> {args.output}")

        elif args.command == "review":
            data = load_file(args.grammar_file)
            updated = update_review_status(data, args.grammar_id, args.status, args.notes)
            save_file(updated, args.grammar_file)
            print(f"Updated {args.grammar_id} to status '{args.status}' in {args.grammar_file}")

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
