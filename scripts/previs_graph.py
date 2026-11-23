#!/usr/bin/env python3
"""LangGraph human-in-the-loop orchestrator + local Web selector UI for previs manga panels.

Zero LLM tokens consumed: LangGraph drives deterministic ComfyUI generation, OpenCV post-processing,
local browser radio-button selection (via interrupt/Command), compositing, and future workflow handoffs.
"""

import argparse
import html
import json
import mimetypes
import random
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, TypedDict

import cv2
import numpy as np
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import previs_director as pd  # noqa: E402


class PrevisState(TypedDict, total=False):
    """State passed across LangGraph orchestration nodes."""

    work: str
    work_dir: str
    panel_id: str
    variants: int
    comfy_url: str
    workflow_path: str
    width: int
    height: int
    sam_threshold: float
    suffix: Optional[str]
    char_suffixes: Dict[str, str]
    mock_mode: bool
    resume_existing: bool
    black_level: float
    gamma: float
    white_level: float
    defringe: int
    fit_mode: str
    min_width: int
    output_scale: float
    discovered: Dict[str, Any]
    manifest: Dict[str, Any]
    regen_targets: List[str]
    picks: Dict[str, int]
    z_order: List[str]
    offsets: Dict[str, List[float]]
    action: str  # "compose" | "regen" | "inpaint" | "done"
    composed_meta: Dict[str, Any]
    handoff_file: str


def _generate_mock_candidates(char: Dict[str, Any], cdir: Path, variants: int, width: int, height: int) -> List[Dict[str, Any]]:
    """Create deterministic offline mock candidates (no GPU / no ComfyUI required)."""
    records: List[Dict[str, Any]] = []
    sx, sy, sw, sh = char.get("src_box") or [width // 4, height // 8, width // 2, (height * 3) // 4]
    sheet_items = []
    for idx in range(1, variants + 1):
        seed = 90000 + idx
        raw = np.full((height, width, 3), 246, dtype=np.uint8)
        mask = np.zeros((height, width), dtype=np.uint8)
        tone = 40 + (idx * 35) % 140
        cv2.rectangle(raw, (sx, sy), (sx + sw, sy + sh), (tone, tone + 5, max(0, tone - 8)), -1)
        cv2.rectangle(raw, (sx, sy), (sx + sw, sy + sh), (15, 15, 15), 4)
        cv2.putText(raw, f"MOCK #{idx}", (sx + 10, sy + 60), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
        cv2.rectangle(mask, (sx, sy), (sx + sw, sy + sh), 255, -1)

        raw_path = cdir / f"cand_{idx:02d}_raw.png"
        mask_path = cdir / f"cand_{idx:02d}_mask.png"
        rgba_path = cdir / f"cand_{idx:02d}_rgba.png"
        pd.imwrite_unicode(raw_path, raw)
        pd.imwrite_unicode(mask_path, mask)
        clean = pd.process_cutout_opencv(raw, mask)
        pd.imwrite_unicode(rgba_path, clean)
        sheet_items.append((idx, seed, clean))
        records.append({"index": idx, "seed": seed, "raw": str(raw_path), "mask": str(mask_path), "rgba": str(rgba_path)})

    sheet_img = pd.make_contact_sheet(sheet_items, title=f"MOCK / {char['char_name']}_{char['color']}")
    pd.imwrite_unicode(cdir / "sheet.png", sheet_img)
    return records


def node_discover(state: PrevisState) -> PrevisState:
    """Resolve work directory, scan prbz依頼, and compute previs bounding boxes."""
    work_dir = pd.resolve_work_dir(state["work"])
    width = state.get("width", 832)
    height = state.get("height", 1152)
    info = pd.discover_panels(work_dir, state["panel_id"], target_w=width, target_h=height)
    pdata = info["panels"][state["panel_id"]]
    if pdata["warnings"]:
        raise RuntimeError("素材不足・検出警告があります:\n- " + "\n- ".join(pdata["warnings"]))

    panel_dir = pd.build_panel_dir(work_dir, state["panel_id"])
    manifest_path = panel_dir / "candidates" / "manifest.json"
    manifest: Dict[str, Any] = {}
    regen_targets = [f"{c['char_name']}_{c['color']}" for c in pdata["characters"]]

    if state.get("resume_existing") and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        existing = set(manifest.get("characters", {}).keys())
        regen_targets = [k for k in regen_targets if k not in existing]
    else:
        manifest = {
            "panel_id": state["panel_id"],
            "work_dir": str(work_dir),
            "overall_previs": pdata["overall_previs"],
            "z_order_suggested": pdata["z_order_suggested"],
            "characters": {},
        }

    return {
        "work_dir": str(work_dir),
        "discovered": pdata,
        "manifest": manifest,
        "regen_targets": regen_targets,
        "z_order": state.get("z_order") or pdata["z_order_suggested"],
    }


def node_generate(state: PrevisState) -> PrevisState:
    """Generate character candidates via ComfyUI (or mock) for targets in regen_targets."""
    targets = set(state.get("regen_targets") or [])
    if not targets:
        return {}

    work_dir = Path(state["work_dir"])
    pdata = state["discovered"]
    panel_dir = pd.build_panel_dir(work_dir, state["panel_id"])
    cand_dir = panel_dir / "candidates"
    cand_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(json.dumps(state["manifest"]))

    width = state.get("width", 832)
    height = state.get("height", 1152)
    variants = state.get("variants", 4)
    mock_mode = bool(state.get("mock_mode"))

    client = None
    base_wf = None
    if not mock_mode:
        client = pd.ComfyClient(state.get("comfy_url", pd.DEFAULT_COMFY_URL))
        client.check_alive()
        base_wf = json.loads(Path(state.get("workflow_path", pd.DEFAULT_WORKFLOW)).read_text(encoding="utf-8"))

    char_suffixes = state.get("char_suffixes") or {}
    for char in pdata["characters"]:
        key = f"{char['char_name']}_{char['color']}"
        if key not in targets:
            continue
        cdir = cand_dir / key
        cdir.mkdir(parents=True, exist_ok=True)

        if mock_mode:
            cand_records = _generate_mock_candidates(char, cdir, variants, width, height)
        else:
            guide_name = client.upload_image(Path(char["guide_path"]))
            face_name = client.upload_image(Path(char["face_path"]))
            sheet_name = client.upload_image(Path(char["sheet_path"]))
            suffix_text = char_suffixes.get(char["char_name"]) or char_suffixes.get(key) or state.get("suffix")

            sheet_items = []
            cand_records = []
            base_seed = random.randint(100000, 99999999)
            for idx in range(1, variants + 1):
                seed = base_seed + idx - 1
                wf = json.loads(json.dumps(base_wf))
                wf["2"]["inputs"]["image"] = guide_name
                wf["58"]["inputs"]["image"] = face_name
                wf["80"]["inputs"]["image"] = sheet_name
                wf["46"]["inputs"]["width"] = width
                wf["46"]["inputs"]["height"] = height
                wf["60"]["inputs"]["width"] = width
                wf["60"]["inputs"]["height"] = height
                wf["41"]["inputs"]["seed"] = seed
                wf["94"]["inputs"]["threshold"] = state.get("sam_threshold", 0.35)
                if suffix_text is not None:
                    wf["68"]["inputs"]["text"] = suffix_text

                print(f"[LangGraph:generate] {key} {idx}/{variants} (seed={seed})", flush=True)
                outputs = client.run_workflow(wf, {"raw": "12", "cut": "97", "mask": "99"})
                raw_path = cdir / f"cand_{idx:02d}_raw.png"
                mask_path = cdir / f"cand_{idx:02d}_mask.png"
                rgba_path = cdir / f"cand_{idx:02d}_rgba.png"
                raw_path.write_bytes(outputs["raw"])
                mask_path.write_bytes(outputs["mask"])

                raw_img = pd.imread_unicode(raw_path, cv2.IMREAD_COLOR)
                mask_img = pd.imread_unicode(mask_path, cv2.IMREAD_GRAYSCALE)
                clean = pd.process_cutout_opencv(
                    raw_img, mask_img,
                    black_level=state.get("black_level", 12.0),
                    mid_gamma=state.get("gamma", 1.0),
                    white_level=state.get("white_level", 242.0),
                    defringe_px=state.get("defringe", 1),
                )
                pd.imwrite_unicode(rgba_path, clean)
                sheet_items.append((idx, seed, clean))
                cand_records.append({"index": idx, "seed": seed, "raw": str(raw_path), "mask": str(mask_path), "rgba": str(rgba_path)})

            sheet_img = pd.make_contact_sheet(sheet_items, title=f"{state['panel_id']} / {key}")
            pd.imwrite_unicode(cdir / "sheet.png", sheet_img)

        manifest["characters"][key] = {**char, "sheet_preview": str(cdir / "sheet.png"), "candidates": cand_records}

    (cand_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    default_picks = dict(state.get("picks") or {})
    for key in manifest["characters"]:
        default_picks.setdefault(key, 1)

    return {"manifest": manifest, "regen_targets": [], "picks": default_picks}


def node_human_review(state: PrevisState) -> PrevisState:
    """Pause graph execution using LangGraph interrupt() until the human chooses via UI/CLI."""
    decision = interrupt({
        "panel_id": state["panel_id"],
        "manifest": state["manifest"],
        "picks": state.get("picks", {}),
        "z_order": state.get("z_order", []),
        "composed_meta": state.get("composed_meta"),
    })
    updates: PrevisState = {"action": decision.get("action", "compose")}
    if "picks" in decision:
        updates["picks"] = {k: int(v) for k, v in decision["picks"].items()}
    if "z_order" in decision and decision["z_order"]:
        updates["z_order"] = [s.strip() for s in decision["z_order"] if s.strip()]
    if "regen_targets" in decision:
        updates["regen_targets"] = list(decision["regen_targets"])
    for num_key in ("black_level", "gamma", "white_level"):
        if num_key in decision and decision[num_key] is not None:
            updates[num_key] = float(decision[num_key])
    if "defringe" in decision and decision["defringe"] is not None:
        updates["defringe"] = int(decision["defringe"])
    return updates


def node_compose(state: PrevisState) -> PrevisState:
    """Composite selected character candidates according to the overall previs."""
    picks = state.get("picks") or {}
    picks_arg = [f"{k}={v}" for k, v in picks.items()]
    z_arg = ",".join(state.get("z_order") or []) or None
    args = argparse.Namespace(
        work=state["work_dir"],
        panel=state["panel_id"],
        picks=picks_arg,
        z_order=z_arg,
        offset=None,
        fit_mode=state.get("fit_mode", "avg"),
        output_scale=state.get("output_scale", 1.0),
        min_width=state.get("min_width", 1600),
        reprocess_raw=True,
        black_level=state.get("black_level", 12.0),
        gamma=state.get("gamma", 1.0),
        white_level=state.get("white_level", 242.0),
        defringe=state.get("defringe", 1),
        out_dir=None,
    )
    pd.cmd_compose(args)
    final_meta_path = pd.build_panel_dir(Path(state["work_dir"]), state["panel_id"]) / "final" / "compose_meta.json"
    meta = json.loads(final_meta_path.read_text(encoding="utf-8"))
    return {"composed_meta": meta}


def node_inpaint_handoff(state: PrevisState) -> PrevisState:
    """Export handoff payload for downstream inpaint/correction workflow."""
    panel_dir = pd.build_panel_dir(Path(state["work_dir"]), state["panel_id"])
    handoff_path = panel_dir / "handoff_inpaint.json"
    payload = {
        "workflow_next": "inpaint_correction",
        "panel_id": state["panel_id"],
        "work_dir": state["work_dir"],
        "picks": state.get("picks", {}),
        "z_order": state.get("z_order", []),
        "composed_meta": state.get("composed_meta") or {},
        "manifest_path": str(panel_dir / "candidates" / "manifest.json"),
    }
    handoff_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"handoff_file": str(handoff_path), "action": "done"}


def route_after_review(state: PrevisState) -> str:
    action = state.get("action", "compose")
    if action == "regen":
        return "generate"
    if action == "inpaint":
        return "inpaint_handoff"
    if action == "done":
        return END
    return "compose"


def route_after_compose(state: PrevisState) -> str:
    if state.get("action") == "compose_and_done":
        return END
    return "human_review"


def build_previs_graph():
    """Construct compiled LangGraph state machine with in-memory checkpointing."""
    builder = StateGraph(PrevisState)
    builder.add_node("discover", node_discover)
    builder.add_node("generate", node_generate)
    builder.add_node("human_review", node_human_review)
    builder.add_node("compose", node_compose)
    builder.add_node("inpaint_handoff", node_inpaint_handoff)

    builder.add_edge(START, "discover")
    builder.add_edge("discover", "generate")
    builder.add_edge("generate", "human_review")
    builder.add_conditional_edges("human_review", route_after_review, {
        "generate": "generate",
        "compose": "compose",
        "inpaint_handoff": "inpaint_handoff",
        END: END,
    })
    builder.add_conditional_edges("compose", route_after_compose, {
        "human_review": "human_review",
        END: END,
    })
    builder.add_edge("inpaint_handoff", END)
    return builder.compile(checkpointer=MemorySaver())


class SelectorUIController:
    """Thread-safe bridge between the LangGraph runner thread and local browser HTTP UI."""

    def __init__(self, graph: Any, config: Dict[str, Any]):
        self.graph = graph
        self.config = config
        self.lock = threading.Lock()
        self.decision_event = threading.Event()
        self.pending_decision: Optional[Dict[str, Any]] = None
        self.busy = False
        self.status_message = "待機中"
        self.finished = False
        self.error: Optional[str] = None
        self.latest_state: Dict[str, Any] = {}
        self.allowed_roots: List[Path] = [ROOT.resolve()]

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "busy": self.busy,
                "status": self.status_message,
                "finished": self.finished,
                "error": self.error,
                "state": self.latest_state,
            }

    def submit_decision(self, payload: Dict[str, Any]) -> None:
        with self.lock:
            if self.busy:
                raise RuntimeError("現在処理中です。完了までお待ちください。")
            self.pending_decision = payload
            self.busy = True
            self.status_message = f"実行中: {payload.get('action', 'compose')}"
            self.decision_event.set()


def render_selector_html(controller: SelectorUIController) -> str:
    """Render zero-dependency HTML selector UI for candidate picking, regen, and compositing."""
    snap = controller.snapshot()
    state = snap["state"]
    manifest = state.get("manifest") or {}
    chars = manifest.get("characters") or {}
    picks = state.get("picks") or {}
    z_order = ",".join(state.get("z_order") or [])
    composed = state.get("composed_meta") or {}
    overall_path = manifest.get("overall_previs") or ""

    def img_url(p: str) -> str:
        return "/file?path=" + urllib.parse.quote(p, safe="") if p else ""

    cards_html = []
    for key, cinfo in chars.items():
        cur_pick = int(picks.get(key, 1))
        cands_html = []
        for c in cinfo.get("candidates", []):
            idx = int(c["index"])
            checked = "checked" if idx == cur_pick else ""
            u = img_url(c["rgba"])
            cands_html.append(
                f"""
                <label class="cand-card {'selected' if checked else ''}" data-char="{html.escape(key)}">
                  <input type="radio" name="pick_{html.escape(key)}" value="{idx}" {checked} onchange="highlightPick(this)" />
                  <div class="cand-head"><span>#{idx}</span><small>seed:{c['seed']}</small></div>
                  <div class="checker"><img src="{u}" onclick="openZoom('{u}'); event.preventDefault();" /></div>
                </label>
                """
            )
        cards_html.append(
            f"""
            <section class="char-section">
              <div class="char-header">
                <h3>{html.escape(key)}</h3>
                <label class="regen-check">
                  <input type="checkbox" class="regen-box" value="{html.escape(key)}" /> 再生成対象に含める
                </label>
              </div>
              <div class="cand-grid">{''.join(cands_html)}</div>
            </section>
            """
        )

    composed_url = img_url(composed.get("composed_white", ""))
    overall_url = img_url(overall_path)
    panel_id = html.escape(str(state.get("panel_id", "")))
    done_banner = "<div class='banner ok'>完了しました！タブを閉じて構いません。</div>" if snap["finished"] else ""
    busy_banner = f"<div class='banner busy'>{html.escape(snap['status'])} — 自動更新中...</div>" if snap["busy"] else ""
    err_banner = f"<div class='banner err'>{html.escape(snap['error'])}</div>" if snap["error"] else ""

    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8" />
<title>Manga Previs Director - {panel_id}</title>
<style>
  body {{ font-family: "Segoe UI", "Yu Gothic UI", sans-serif; background: #16181d; color: #e8eaed; margin: 0; padding: 18px; }}
  h1, h2, h3 {{ margin: 0 0 8px; }}
  .topbar {{ display: flex; flex-wrap: wrap; gap: 16px; align-items: center; justify-content: space-between; border-bottom: 1px solid #2d313a; padding-bottom: 12px; margin-bottom: 16px; }}
  .banner {{ padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; font-weight: 600; }}
  .banner.ok {{ background: #164e33; border: 1px solid #22c55e; }}
  .banner.busy {{ background: #3b2f13; border: 1px solid #f59e0b; }}
  .banner.err {{ background: #5b1a1a; border: 1px solid #ef4444; }}
  .layout {{ display: grid; grid-template-columns: 360px 1fr; gap: 20px; align-items: start; }}
  .panel-box {{ background: #20242c; border: 1px solid #2d313a; border-radius: 10px; padding: 14px; position: sticky; top: 14px; }}
  .preview-img {{ width: 100%; border-radius: 6px; border: 1px solid #3c4250; cursor: zoom-in; background: #fff; }}
  .controls {{ display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }}
  label.field {{ font-size: 13px; color: #b5bac4; display: flex; flex-direction: column; gap: 4px; }}
  input[type=text], input[type=number] {{ background: #13151a; color: #fff; border: 1px solid #3c4250; border-radius: 6px; padding: 6px 8px; }}
  .row3 {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; }}
  .btn-group {{ display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }}
  button {{ border: none; border-radius: 8px; padding: 10px 14px; font-size: 14px; font-weight: 600; cursor: pointer; }}
  .btn-primary {{ background: #3b82f6; color: #fff; }}
  .btn-ok {{ background: #10b981; color: #fff; }}
  .btn-warn {{ background: #f59e0b; color: #111; }}
  .btn-sub {{ background: #4b5563; color: #fff; }}
  button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  .char-section {{ background: #20242c; border: 1px solid #2d313a; border-radius: 10px; padding: 14px; margin-bottom: 16px; }}
  .char-header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }}
  .cand-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 12px; }}
  .cand-card {{ border: 2px solid #2f3542; border-radius: 8px; padding: 8px; background: #17191f; cursor: pointer; display: block; }}
  .cand-card.selected {{ border-color: #3b82f6; box-shadow: 0 0 0 2px rgba(59,130,246,0.35); }}
  .cand-head {{ display: flex; justify-content: space-between; align-items: center; font-size: 13px; margin: 4px 0 6px; }}
  .checker {{ background-image: linear-gradient(45deg, #d8d8d8 25%, transparent 25%), linear-gradient(-45deg, #d8d8d8 25%, transparent 25%), linear-gradient(45deg, transparent 75%, #d8d8d8 75%), linear-gradient(-45deg, transparent 75%, #d8d8d8 75%); background-size: 16px 16px; background-position: 0 0, 0 8px, 8px -8px, -8px 0; background-color: #efefef; border-radius: 6px; overflow: hidden; }}
  .checker img {{ width: 100%; display: block; }}
  #zoomModal {{ display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.86); z-index: 99; align-items: center; justify-content: center; }}
  #zoomModal img {{ max-width: 92vw; max-height: 92vh; background: #fff; border-radius: 8px; }}
</style>
</head>
<body>
  <div class="topbar">
    <div>
      <h1>Manga Previs Director — {panel_id}</h1>
      <small>チェック・選択して「合成プレビュー」または「確定」を押してください（LLMトークン消費ゼロ）</small>
    </div>
  </div>
  {done_banner}{busy_banner}{err_banner}
  <div class="layout">
    <aside class="panel-box">
      <h3>合成結果プレビュー</h3>
      {f'<img class="preview-img" src="{composed_url}&t={random.randint(1,99999)}" onclick="openZoom(this.src)" />' if composed_url else '<p style="color:#9ca3af;font-size:13px;">まだ合成されていません。「プレビュー合成」で表示されます。</p>'}
      <h3 style="margin-top:14px;">全体プレビズ</h3>
      {f'<img class="preview-img" src="{overall_url}" onclick="openZoom(this.src)" />' if overall_url else ''}
      <div class="controls">
        <label class="field">Z順（奥 → 手前、カンマ区切り）
          <input type="text" id="zOrder" value="{html.escape(z_order)}" />
        </label>
        <div class="row3">
          <label class="field">黒締め
            <input type="number" id="blackLevel" value="{state.get('black_level', 12.0)}" step="1" />
          </label>
          <label class="field">白飛ばし
            <input type="number" id="whiteLevel" value="{state.get('white_level', 242.0)}" step="1" />
          </label>
          <label class="field">ガンマ
            <input type="number" id="gammaVal" value="{state.get('gamma', 1.0)}" step="0.05" />
          </label>
        </div>
        <div class="btn-group">
          <button class="btn-primary" onclick="sendDecision('compose')" {'disabled' if snap['busy'] or snap['finished'] else ''}>プレビュー合成（再選択可）</button>
          <button class="btn-warn" onclick="sendRegen()" {'disabled' if snap['busy'] or snap['finished'] else ''}>チェックしたキャラを再生成</button>
          <button class="btn-ok" onclick="sendDecision('compose_and_done')" {'disabled' if snap['busy'] or snap['finished'] else ''}>この選択で合成＆確定完了</button>
          <button class="btn-sub" onclick="sendDecision('inpaint')" {'disabled' if snap['busy'] or snap['finished'] else ''}>インペイント修正へハンドオフ</button>
        </div>
      </div>
    </aside>
    <main>
      {''.join(cards_html)}
    </main>
  </div>
  <div id="zoomModal" onclick="this.style.display='none'"><img id="zoomImg" /></div>
<script>
const IS_BUSY = {str(snap['busy']).lower()};
if (IS_BUSY) setTimeout(() => location.reload(), 2000);

function openZoom(src) {{
  document.getElementById('zoomImg').src = src;
  document.getElementById('zoomModal').style.display = 'flex';
}}
function highlightPick(radio) {{
  const k = radio.closest('.cand-card').dataset.char;
  document.querySelectorAll('.cand-card[data-char="' + CSS.escape(k) + '"]').forEach(el => el.classList.remove('selected'));
  radio.closest('.cand-card').classList.add('selected');
}}
function collectPicks() {{
  const picks = {{}};
  document.querySelectorAll('input[type=radio]:checked').forEach(r => {{
    picks[r.name.replace(/^pick_/, '')] = parseInt(r.value, 10);
  }});
  return picks;
}}
async function sendDecision(action) {{
  const payload = {{
    action,
    picks: collectPicks(),
    z_order: document.getElementById('zOrder').value.split(',').map(s => s.trim()).filter(Boolean),
    black_level: parseFloat(document.getElementById('blackLevel').value),
    white_level: parseFloat(document.getElementById('whiteLevel').value),
    gamma: parseFloat(document.getElementById('gammaVal').value)
  }};
  await postAction(payload);
}}
async function sendRegen() {{
  const targets = Array.from(document.querySelectorAll('.regen-box:checked')).map(el => el.value);
  if (!targets.length) {{ alert('再生成するキャラにチェックを入れてください'); return; }}
  await postAction({{ action: 'regen', picks: collectPicks(), regen_targets: targets }});
}}
async function postAction(payload) {{
  const res = await fetch('/action', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify(payload)
  }});
  if (!res.ok) {{ alert(await res.text()); return; }}
  location.reload();
}}
</script>
</body>
</html>"""


def start_ui_server(controller: SelectorUIController, host: str = "127.0.0.1", port: int = 8788) -> ThreadingHTTPServer:
    """Start lightweight local HTTP server serving the selector UI and local images."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                body = render_selector_html(controller).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/file":
                qs = urllib.parse.parse_qs(parsed.query)
                fpath = Path(qs.get("path", [""])[0]).resolve()
                if not fpath.is_file() or not any(fpath.is_relative_to(r) for r in controller.allowed_roots):
                    self.send_error(403, "Forbidden")
                    return
                data = fpath.read_bytes()
                mime, _ = mimetypes.guess_type(str(fpath))
                self.send_response(200)
                self.send_header("Content-Type", mime or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if parsed.path == "/status":
                body = json.dumps(controller.snapshot(), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def do_POST(self) -> None:
            if self.path != "/action":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
                controller.submit_decision(payload)
            except Exception as exc:
                msg = str(exc).encode("utf-8")
                self.send_response(400)
                self.end_headers()
                self.wfile.write(msg)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    server = ThreadingHTTPServer((host, port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def run_graph_interactive(initial_state: PrevisState, port: int = 8788, open_browser: bool = True) -> Dict[str, Any]:
    """Execute the LangGraph pipeline and pause on interrupts via the local Web selector UI."""
    graph = build_previs_graph()
    thread_id = f"{initial_state['work']}::{initial_state['panel_id']}"
    config = {"configurable": {"thread_id": thread_id}}
    controller = SelectorUIController(graph, config)

    work_dir = pd.resolve_work_dir(initial_state["work"])
    if work_dir not in controller.allowed_roots:
        controller.allowed_roots.append(work_dir)

    server = start_ui_server(controller, port=port)
    url = f"http://127.0.0.1:{port}/"
    print(f"[previs_graph] Selector UI running at: {url}", flush=True)

    current_input: Any = initial_state
    browser_opened = False
    try:
        while True:
            with controller.lock:
                controller.busy = True
                controller.error = None
                controller.status_message = "処理実行中（ComfyUI / OpenCV）"
            try:
                result = graph.invoke(current_input, config=config)
            except Exception as exc:
                with controller.lock:
                    controller.busy = False
                    controller.error = str(exc)
                    controller.status_message = "エラー発生"
                snap = graph.get_state(config)
                if not snap.next:
                    raise
                controller.decision_event.wait()
                controller.decision_event.clear()
                with controller.lock:
                    decision = controller.pending_decision or {"action": "done"}
                    controller.pending_decision = None
                current_input = Command(resume=decision)
                continue
            snap = graph.get_state(config)
            with controller.lock:
                controller.latest_state = dict(snap.values)
                controller.busy = False
                controller.status_message = "選択待ち"

            if not snap.next:
                # Graph reached END
                final_action = snap.values.get("action")
                if final_action == "compose_and_done":
                    # Finalize synchronously after compose_and_done
                    pass
                with controller.lock:
                    controller.finished = True
                    controller.status_message = "完了"
                print(json.dumps({
                    "status": "completed",
                    "panel_id": initial_state["panel_id"],
                    "composed_meta": result.get("composed_meta"),
                    "handoff_file": result.get("handoff_file"),
                }, ensure_ascii=False, indent=2), flush=True)
                time.sleep(1.5)
                break

            if open_browser and not browser_opened:
                webbrowser.open(url)
                browser_opened = True

            print(f"[previs_graph] Waiting for human selection on {url} ...", flush=True)
            controller.decision_event.wait()
            controller.decision_event.clear()
            with controller.lock:
                decision = controller.pending_decision or {"action": "compose_and_done"}
                controller.pending_decision = None
            current_input = Command(resume=decision)
    finally:
        server.shutdown()
        server.server_close()
    return dict(controller.latest_state)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LangGraph Previs Orchestrator")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Start LangGraph + Browser Selector UI for a panel")
    p_run.add_argument("--work", required=True)
    p_run.add_argument("--panel", required=True)
    p_run.add_argument("--variants", type=int, default=4)
    p_run.add_argument("--port", type=int, default=8788)
    p_run.add_argument("--no-browser", action="store_true")
    p_run.add_argument("--resume-existing", action="store_true", help="Reuse existing candidates without re-running ComfyUI")
    p_run.add_argument("--mock", action="store_true", help="Offline mock mode (no ComfyUI required)")
    p_run.add_argument("--suffix", help="Camera angle/pose suffix")
    p_run.add_argument("--char-suffix", action="append")
    p_run.add_argument("--comfy-url", default=pd.DEFAULT_COMFY_URL)
    p_run.add_argument("--workflow", default=str(pd.DEFAULT_WORKFLOW))
    p_run.add_argument("--black-level", type=float, default=12.0)
    p_run.add_argument("--white-level", type=float, default=242.0)
    p_run.add_argument("--gamma", type=float, default=1.0)
    p_run.add_argument("--min-width", type=int, default=1600)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "run":
        initial: PrevisState = {
            "work": args.work,
            "panel_id": args.panel,
            "variants": args.variants,
            "comfy_url": args.comfy_url,
            "workflow_path": args.workflow,
            "suffix": args.suffix,
            "char_suffixes": pd.parse_kv_arg(args.char_suffix),
            "mock_mode": args.mock,
            "resume_existing": args.resume_existing,
            "black_level": args.black_level,
            "white_level": args.white_level,
            "gamma": args.gamma,
            "defringe": 1,
            "min_width": args.min_width,
        }
        run_graph_interactive(initial, port=args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
