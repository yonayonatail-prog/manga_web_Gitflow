"""Gemma 4 Revision, Vision Re-Review, and Dual-Track Skill JSONL Generator.

Design contract (strictly separated from initial `RUN_GEMMA4` script generation):
1. Smartphone user is Editor-in-Chief (`2_Review`: decision, revision_instruction, human `reason_why`).
2. Gemma 4 (OpenRouter Crusoe BF16 + ZDR, or deterministic offline Mock) acts as:
   a) Revision director: converts Japanese revision instructions + human Why + previs
      into clean monochrome Qwen-Image-Edit English prompts (and optional dialogue polish).
   b) Vision re-reviewer: inspects the newly composed page PNG against the human revision
      instruction and Why, emitting structured Japanese findings (PASS / WARN / NEEDS_REVISION)
      without uncontrolled auto-retry loops.
   c) Dual-track Skill candidate splitter: produces JSONL candidates strictly separated into:
      - `learning/gemma4_only_skills.jsonl` (Gemma 4 only: explicit/detailed depiction rules,
        isolated from Neon and OpenCode)
      - `learning/shared_skills.jsonl` (Neon + Gemma 4 shared: abstract camera, pacing,
        composition, gaze, and dialogue rhythm rules — policy-safe)
3. Non-negotiable guardrails enforced deterministically (Layer 1):
   - Human `reason_why` is MANDATORY for any Skill candidate. If empty, zero Skill
     candidates are emitted (Gemma 4 is forbidden from inventing failure reasons).
   - Passing Vision re-review NEVER auto-promotes a Skill. Every candidate stays
     `approval_status="Candidate"`, `enabled=False`, `promotion_eligible=False` until
     verified across multiple revision cases (`min_cases_for_promotion=2`) and explicitly
     approved by a human (and audited by OpenCode for shared/general skills).
   - Any policy-sensitive / explicit term detected in a `shared` candidate is deterministically
     blocked from `learning/shared_skills.jsonl` and quarantined into `gemma4_only_skills.jsonl`.
"""
from __future__ import annotations

import abc
import base64
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from gemma4_module.scripts.openrouter_client import (
    DEFAULT_POLICY_PATH,
    GuardedOpenRouterClient,
    load_policy,
)
from worker.sheets_client import (
    SKILL_APPROVED,
    SKILL_CANDIDATE,
    SKILL_SCOPE_AGNOSTIC,
    SKILL_SCOPE_COMFY_SDXL,
    SKILL_SCOPE_GEMINI,
    SKILL_SCOPE_QWEN_EDIT,
    SKILL_SCOPE_SPECIFIC,
    SKILL_TONE_ALL,
    SKILL_TONE_BATTLE,
    SKILL_TONE_EXPLICIT,
    SKILL_TONE_GAG,
    SKILL_TONE_ROMANCE,
    SKILL_TONE_SERIOUS,
    normalize_skill_scope,
    normalize_skill_tone,
)
from worker.state_store import atomic_write_json, utc_now_iso


def extract_approved_skill_rules(
    skill_rows: Sequence[Dict[str, Any]],
    *,
    target_model: Optional[str] = None,
    scene_tone: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Extract strictly human-approved & enabled rules, optionally filtered by model scope and scene tone."""
    norm_model = normalize_skill_scope(target_model) if target_model else None
    norm_tone = normalize_skill_tone(scene_tone) if scene_tone else None
    approved: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for idx, row in enumerate(skill_rows or [], start=1):
        if not isinstance(row, dict):
            continue
        status = str(row.get("approval_status") or "").strip()
        raw_enabled = row.get("enabled")
        enabled = raw_enabled if isinstance(raw_enabled, bool) else str(raw_enabled or "").strip().upper() in ("TRUE", "1", "YES")
        if status != SKILL_APPROVED or not enabled:
            continue
        rid = str(row.get("rule_id") or f"rule_{idx:04d}").strip()
        body = str(row.get("rule_body") or "").strip()
        if not rid or not body or rid in seen:
            continue
        rule_scope = normalize_skill_scope(row.get("rule_scope") or row.get("適用スコープ"))
        rule_tone = normalize_skill_tone(row.get("scene_tone") or row.get("場面トーン"))
        if norm_model and norm_model != SKILL_SCOPE_AGNOSTIC:
            if rule_scope not in (SKILL_SCOPE_AGNOSTIC, norm_model):
                continue
        if norm_tone and norm_tone != SKILL_TONE_ALL:
            if rule_tone not in (SKILL_TONE_ALL, norm_tone):
                continue
        seen.add(rid)
        cat = str(row.get("category") or "general").strip().lower()
        if cat not in VALID_SKILL_CATEGORIES:
            cat = "general"
        approved.append(
            {
                "rule_id": rid,
                "category": cat,
                "rule_body": body,
                "target_skill": str(row.get("target_skill") or "Gemma4_Skill").strip(),
                "rule_scope": rule_scope,
                "scene_tone": rule_tone,
            }
        )
    return approved


MIN_HUMAN_WHY_CHARS = 4
MIN_CASES_FOR_PROMOTION = 2

VALID_VERDICTS = {"PASS", "WARN", "NEEDS_REVISION"}
VALID_SKILL_CATEGORIES = {
    "general",
    "dialogue",
    "camera",
    "acting",
    "composition",
    "layout",
    "sfx",
    "prompt",
    "continuity",
}

# Deterministic Layer-1 leak-prevention patterns for `shared_skills.jsonl` (Neon / OpenCode safe channel).
# Any candidate matching these patterns is strictly quarantined to `gemma4_only_skills.jsonl`.
POLICY_SENSITIVE_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(性交|性器|陰部|陰茎|ペニス|ヴァギナ|クリトリス|乳首|乳房|おっぱい|裸体|全裸|半裸|"
        r"愛撫|挿入|射精|絶頂|オーガズム|フェラ|クンニ|手コキ|パイズリ|官能|エロ|濡れ場|喘ぎ|潮吹き|"
        r"下着を脱|服を脱が|肌を露出|結合部|秘部|勃起|愛液)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(nsfw|nude|naked|nipple|nipples|breast|breasts|genital|genitals|penis|vagina|clitoris|"
        r"orgasm|ejaculation|intercourse|penetration|erotic|hentai|explicit\s+sex|topless|undress|lingerie\s+off)\b",
        re.IGNORECASE,
    ),
)

# Contamination patterns forbidden in Qwen-Image-Edit character foreground prompts
PROMPT_CONTAMINATION_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(speech\s+balloon|speech\s+bubble|text\s+overlay|panel\s+border|manga\s+frame)\b", re.IGNORECASE),
    re.compile(r"(吹き出しを描|フキダシを描|セリフ文字を描|コマ枠を描)"),
)


class RevisionGuardrailError(RuntimeError):
    """Raised when a Gemma 4 revision payload violates deterministic contracts."""


def has_valid_human_why(reason_why: Any) -> bool:
    """Return True only when an explicit, non-trivial human Why was provided."""
    text = str(reason_why or "").strip()
    return len(text) >= MIN_HUMAN_WHY_CHARS


def detect_policy_sensitive_terms(text: str) -> List[str]:
    """Deterministically detect policy-sensitive / explicit expressions unsuitable for Neon/shared skills."""
    if not text:
        return []
    hits: List[str] = []
    for pat in POLICY_SENSITIVE_PATTERNS:
        for m in pat.finditer(text):
            val = m.group(0)
            if val not in hits:
                hits.append(val)
    return hits


def infer_skill_scope(text: str, *, model_provider: str = "", explicit_scope: Any = None) -> str:
    """Classify whether a rule is model-agnostic (universal manga direction) or model/service-specific."""
    if explicit_scope is not None and str(explicit_scope).strip():
        return normalize_skill_scope(explicit_scope)
    low = str(text or "").lower()
    prov = str(model_provider or "").lower()
    if any(k in low for k in ("qwen", "i2i", "qwen-image", "qwen_edit")):
        return SKILL_SCOPE_QWEN_EDIT
    if any(k in low for k in ("comfy", "sdxl", "animagine", "lora", "controlnet", "ksampler")):
        return SKILL_SCOPE_COMFY_SDXL
    if any(k in low for k in ("gemini", "imagen")):
        return SKILL_SCOPE_GEMINI
    if any(k in low for k in ("プロンプト", "ネガティブ", "negative prompt", "cfg", "seed", "シード", "ステップ数", "sam3", "切り抜きマスク")):
        if "qwen" in prov:
            return SKILL_SCOPE_QWEN_EDIT
        if "comfy" in prov or "sdxl" in prov:
            return SKILL_SCOPE_COMFY_SDXL
        if "gemini" in prov:
            return SKILL_SCOPE_GEMINI
        return SKILL_SCOPE_SPECIFIC
    return SKILL_SCOPE_AGNOSTIC


def infer_scene_tone(text: str, *, tone_hint: Any = None) -> str:
    """Classify scene/genre tone condition so genre-specific norms (gag/battle/romance/explicit) stay separated."""
    if detect_policy_sensitive_terms(text):
        return SKILL_TONE_EXPLICIT
    if tone_hint is not None and str(tone_hint).strip():
        norm = normalize_skill_tone(tone_hint)
        if norm != SKILL_TONE_ALL:
            return norm
    low = str(text or "").lower()
    if any(k in low for k in ("ギャグ", "コメディ", "ツッコミ", "ボケ", "デフォルメ", "笑い", "コミカル", "gag", "comedy")):
        return SKILL_TONE_GAG
    if any(k in low for k in ("バトル", "戦闘", "アクション", "打撃", "斬撃", "スピード線", "激突", "battle", "action")):
        return SKILL_TONE_BATTLE
    if any(k in low for k in ("恋愛", "告白", "照れ", "頬を染", "ドキ", "ロマンス", "甘酸っぱ", "romance")):
        return SKILL_TONE_ROMANCE
    if any(k in low for k in ("シリアス", "サスペンス", "緊迫", "不穏", "恐怖", "重苦し", "serious")):
        return SKILL_TONE_SERIOUS
    return SKILL_TONE_ALL


def infer_skill_category(text: str, *, decision: str = "", raw_category: str = "") -> str:
    """Infer normalized skill category including layout and sfx."""
    cat = str(raw_category or "").strip().lower()
    if cat in VALID_SKILL_CATEGORIES and cat != "general":
        return cat
    low = str(text or "").lower()
    if any(k in low for k in ("効果音", "オノマトペ", "擬音", "sfx", "描き文字")):
        return "sfx"
    if any(k in low for k in ("レイアウト", "フキダシ", "吹き出し", "余白", "文字サイズ", "改行", "配置", "しっぽ", "組版", "layout")):
        return "layout"
    if any(k in low for k in ("セリフ", "台詞", "テンポ", "間合い", "語尾", "口調")):
        return "dialogue"
    if any(k in low for k in ("カメラ", "アングル", "寄り", "引き", "俯瞰", "煽り")):
        return "camera"
    if any(k in low for k in ("構図", "視線誘導", "コマ割り", "プリビズ")):
        return "composition"
    if any(k in low for k in ("プロンプト", "ネガティブ", "cfg", "lora", "seed", "qwen", "sdxl")):
        return "prompt"
    if any(k in low for k in ("前後", "連続", "一貫性", "前コマ", "次コマ")):
        return "continuity"
    if decision == "組版のみ":
        return "dialogue"
    if decision == "プリビズ":
        return "composition"
    if cat in VALID_SKILL_CATEGORIES:
        return cat
    return "acting"


def _normalize_principle_key(category: str, rule_body: str) -> str:
    compact = re.sub(r"[\s。、.,・!！?？「」『』（）()\[\]]+", "", str(rule_body or "").lower())
    digest = hashlib.sha256(f"{category}:{compact}".encode("utf-8")).hexdigest()[:12]
    return f"{category}_{digest}"


def _sanitize_foreground_prompt(prompt: str) -> str:
    cleaned = str(prompt or "").strip()
    for pat in PROMPT_CONTAMINATION_PATTERNS:
        cleaned = pat.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.;")
    anchor = "monochrome black-and-white Japanese manga illustration, clean ink lineart, white background, no speech balloons, no text, no panel borders"
    if "monochrome" not in cleaned.lower():
        cleaned = f"{anchor}. {cleaned}" if cleaned else anchor
    return cleaned


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = str(raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise RevisionGuardrailError("Gemma 4 応答から有効な JSON オブジェクトを解析できませんでした")


def _abstract_human_why_for_shared(reason_why: str, decision: str) -> Optional[str]:
    """Derive a policy-safe abstract direction rule from human Why in offline mock mode."""
    text = str(reason_why or "").strip()
    if not has_valid_human_why(text):
        return None
    if not detect_policy_sensitive_terms(text):
        return text
    # When human Why contains explicit/sensitive terms, abstract to pure cinematography/pacing guidance
    if decision == "組版のみ":
        return "セリフの間と視線誘導のテンポを調整し、感情の起伏を明確に伝える"
    if decision == "プリビズ":
        return "カメラ角度と人物の重心・視線方向をプリビズ構図に合わせて統一する"
    return "被写体へのカメラ距離・視線誘導・表情の緩急を整理し、演出意図を明確にする"


class Gemma4RevisionClient(abc.ABC):
    """Abstract Gemma 4 interface for revision prompting, Vision re-review, and Skill candidate splitting."""

    @abc.abstractmethod
    def plan_panel_revision(
        self,
        *,
        panel_id: str,
        panel: Dict[str, Any],
        master: Dict[str, Any],
        decision: str,
        revision_instruction: str,
        human_why: str,
        approved_skill_rules: Sequence[Dict[str, Any]],
        previs_images: Sequence[bytes] = (),
    ) -> Dict[str, Any]:
        """Translate human revision instruction + Why into a monochrome Qwen-Image-Edit prompt."""
        pass

    @abc.abstractmethod
    def review_composed_page(
        self,
        *,
        panel_id: str,
        page_id: str,
        decision: str,
        revision_instruction: str,
        human_why: str,
        composed_page_png: bytes,
        panel_cutout_png: Optional[bytes] = None,
    ) -> Dict[str, Any]:
        """Inspect newly composed page PNG via Vision against the human revision intent."""
        pass

    @abc.abstractmethod
    def split_skill_candidates(
        self,
        *,
        panel_id: str,
        decision: str,
        revision_instruction: str,
        human_why: str,
        target_skill_hint: str,
        re_review_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Generate dual-track Skill candidates strictly grounded in human_why."""
        pass


class MockGemma4RevisionClient(Gemma4RevisionClient):
    """Deterministic offline Gemma 4 revision/review/skill-split mock (zero network, zero GPU)."""

    def __init__(
        self,
        *,
        inject_shared_leak: bool = False,
        forced_verdict: str = "PASS",
    ):
        self.inject_shared_leak = bool(inject_shared_leak)
        self.forced_verdict = forced_verdict if forced_verdict in VALID_VERDICTS else "PASS"
        self.plan_calls: List[Dict[str, Any]] = []
        self.review_calls: List[Dict[str, Any]] = []
        self.split_calls: List[Dict[str, Any]] = []

    def plan_panel_revision(
        self,
        *,
        panel_id: str,
        panel: Dict[str, Any],
        master: Dict[str, Any],
        decision: str,
        revision_instruction: str,
        human_why: str,
        approved_skill_rules: Sequence[Dict[str, Any]],
        previs_images: Sequence[bytes] = (),
    ) -> Dict[str, Any]:
        self.plan_calls.append(
            {
                "panel_id": panel_id,
                "decision": decision,
                "revision_instruction": revision_instruction,
                "human_why": human_why,
                "previs_count": len(previs_images),
                "approved_rule_ids": [str(r.get("rule_id") or "") for r in approved_skill_rules],
            }
        )
        visual = panel.get("visual") or {}
        char_id = str(visual.get("character") or "")
        char_obj = next((c for c in (master.get("characters") or []) if c.get("id") == char_id), {})
        char_desc = str(char_obj.get("prompt") or char_id or "character")
        shot = str(visual.get("shot") or "medium")
        pose = str(visual.get("pose") or "standing")
        expr = str(visual.get("expression") or "neutral")
        base_prompt = (
            f"monochrome black-and-white Japanese manga illustration, crisp ink lineart, subtle screentone, "
            f"pure white background, no speech balloons, no text, no panel borders. "
            f"Character: {char_desc}. Shot: {shot}. Pose: {pose}. Expression: {expr}."
        )
        if revision_instruction.strip():
            base_prompt += f" Revision focus: {revision_instruction.strip()}."
        if human_why.strip():
            base_prompt += f" Direction intent: {human_why.strip()}."

        return {
            "panel_id": panel_id,
            "qwen_prompt": _sanitize_foreground_prompt(base_prompt),
            "negative_prompt": (
                "color, colored, photorealistic, 3d render, speech balloons, text, lettering, panel borders, blurry"
            ),
            "acting_note_ja": f"[Gemma4修正] {revision_instruction.strip() or human_why.strip() or decision}",
            "applied_rule_ids": [str(r.get("rule_id") or "") for r in approved_skill_rules if r.get("rule_id")],
            "adapter": "mock_gemma4_revision",
        }

    def review_composed_page(
        self,
        *,
        panel_id: str,
        page_id: str,
        decision: str,
        revision_instruction: str,
        human_why: str,
        composed_page_png: bytes,
        panel_cutout_png: Optional[bytes] = None,
    ) -> Dict[str, Any]:
        page_sha = hashlib.sha256(composed_page_png).hexdigest()[:16]
        self.review_calls.append(
            {
                "panel_id": panel_id,
                "page_id": page_id,
                "decision": decision,
                "page_sha16": page_sha,
                "has_cutout": panel_cutout_png is not None,
            }
        )
        return {
            "panel_id": panel_id,
            "page_id": page_id,
            "verdict": self.forced_verdict,
            "checks": {
                "revision_intent_reflected": self.forced_verdict == "PASS",
                "character_consistency": True,
                "cutout_clean": True,
                "balloon_readability": True,
            },
            "summary_ja": (
                f"[{self.forced_verdict}] {panel_id} の修正結果（{decision}）を Vision 検収しました。"
                "最終採用および Skill 昇格は人間編集長が判断してください。"
            ),
            "recommended_next_action": "human_review" if self.forced_verdict == "PASS" else "consider_revision",
            "page_sha256": page_sha,
            "adapter": "mock_gemma4_vision_review",
        }

    def split_skill_candidates(
        self,
        *,
        panel_id: str,
        decision: str,
        revision_instruction: str,
        human_why: str,
        target_skill_hint: str,
        re_review_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self.split_calls.append(
            {
                "panel_id": panel_id,
                "decision": decision,
                "human_why": human_why,
                "target_skill_hint": target_skill_hint,
            }
        )
        if not has_valid_human_why(human_why):
            return {"gemma4_only_candidates": [], "shared_candidates": [], "skipped_reason": "MISSING_HUMAN_WHY"}

        category = infer_skill_category(f"{revision_instruction} {human_why}", decision=decision)
        rule_scope = infer_skill_scope(f"{revision_instruction} {human_why}")
        scene_tone = infer_scene_tone(f"{revision_instruction} {human_why}")
        sensitive_hits = detect_policy_sensitive_terms(f"{revision_instruction} {human_why}")

        gemma4_only: List[Dict[str, Any]] = []
        shared: List[Dict[str, Any]] = []

        if sensitive_hits or scene_tone == SKILL_TONE_EXPLICIT or target_skill_hint == "Gemma4_Skill":
            gemma4_only.append(
                {
                    "category": category,
                    "rule_body": f"修正指針（Gemma4専用）: {human_why.strip()}",
                    "applicability_note": "詳細作画・濃厚演出向け（Gemma 4 専用隔離）",
                    "rule_scope": rule_scope,
                    "scene_tone": scene_tone,
                    "based_on_human_why": True,
                }
            )

        abstract_rule = _abstract_human_why_for_shared(human_why, decision)
        if self.inject_shared_leak:
            # Test hook simulating an LLM accidentally leaking sensitive text into shared track
            shared.append(
                {
                    "category": category,
                    "rule_body": f"{human_why.strip()}（全裸の肌を露出させて強調）",
                    "applicability_note": "injected leak test",
                    "rule_scope": rule_scope,
                    "scene_tone": SKILL_TONE_EXPLICIT,
                    "based_on_human_why": True,
                }
            )
        elif abstract_rule and target_skill_hint in ("Neon_Skill", "Shared_Neon_Gemma4", "Gemma4_Skill"):
            shared_tone = SKILL_TONE_ALL if scene_tone == SKILL_TONE_EXPLICIT else scene_tone
            shared.append(
                {
                    "category": category,
                    "rule_body": abstract_rule,
                    "applicability_note": "カメラ・構図・間・表情演出として他シーンにも再利用可能な抽象原則",
                    "rule_scope": rule_scope,
                    "scene_tone": shared_tone,
                    "based_on_human_why": True,
                }
            )

        return {
            "gemma4_only_candidates": gemma4_only,
            "shared_candidates": shared,
            "adapter": "mock_gemma4_skill_splitter",
        }


class LiveGemma4RevisionClient(Gemma4RevisionClient):
    """Guarded OpenRouter client calling Gemma 4 (Crusoe BF16 + ZDR) for revision, Vision review, and Skill split."""

    def __init__(
        self,
        *,
        policy_path: Path = DEFAULT_POLICY_PATH,
        allow_live_api: bool = False,
        env: Optional[Dict[str, str]] = None,
        client_override: Optional[GuardedOpenRouterClient] = None,
    ):
        self.policy = load_policy(policy_path)
        self.client = client_override or GuardedOpenRouterClient(
            self.policy,
            allow_live_api_flag=allow_live_api,
            env=env,
        )

    def _call_json(self, system_prompt: str, user_content: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        gen_spec = self.policy["models"]["generator"]
        resp = self.client.chat_completion(
            model_spec=gen_spec,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            response_format_json=True,
        )
        parsed = _extract_json_object(resp.content)
        meta = {
            "model": resp.model,
            "provider": resp.provider,
            "token_usage": resp.token_usage.to_dict(),
            "estimated_cost_usd": resp.estimated_cost_usd,
        }
        return parsed, meta

    def plan_panel_revision(
        self,
        *,
        panel_id: str,
        panel: Dict[str, Any],
        master: Dict[str, Any],
        decision: str,
        revision_instruction: str,
        human_why: str,
        approved_skill_rules: Sequence[Dict[str, Any]],
        previs_images: Sequence[bytes] = (),
    ) -> Dict[str, Any]:
        system_prompt = (
            "あなたは MangaGitFlow の演出・作画指示担当（Gemma 4）です。"
            "人間編集長からの修正指示と演出意図（Why）を受け取り、Qwen-Image-Edit 用の英語作画プロンプトを生成します。\n"
            "厳守ルール:\n"
            "1. 出力は純粋な JSON オブジェクト1つのみ（コードフェンス禁止）。\n"
            "2. qwen_prompt は英語で書き、必ず monochrome black-and-white Japanese manga, clean ink lineart, "
            "pure white background, no speech balloons, no text, no panel borders を維持する。\n"
            "3. 吹き出し・文字・コマ枠・カラー描写をプロンプトに含めない。\n"
            "4. approved_skill_rules に含まれるルールのみ参照し、存在しない rule_id を書かない。\n"
            '出力JSON形式: {"qwen_prompt":"...","negative_prompt":"...","acting_note_ja":"...","applied_rule_ids":["..."]}'
        )
        visual = panel.get("visual") or {}
        char_id = str(visual.get("character") or "")
        char_obj = next((c for c in (master.get("characters") or []) if c.get("id") == char_id), {})
        user_payload = {
            "panel_id": panel_id,
            "decision": decision,
            "current_direction": panel.get("direction", ""),
            "character": {"id": char_id, "name": char_obj.get("name", ""), "prompt": char_obj.get("prompt", "")},
            "current_visual": {
                "shot": visual.get("shot", ""),
                "pose": visual.get("pose", ""),
                "expression": visual.get("expression", ""),
                "prompt": visual.get("prompt", ""),
            },
            "human_revision_instruction": revision_instruction,
            "human_why": human_why,
            "approved_skill_rules": list(approved_skill_rules),
        }
        text_block = json.dumps(user_payload, ensure_ascii=False, indent=2)
        if previs_images:
            content: Any = [{"type": "text", "text": text_block}]
            for idx, img_bytes in enumerate(previs_images):
                b64 = base64.b64encode(img_bytes).decode("ascii")
                content.append({"type": "text", "text": f"[Previs Image #{idx + 1} for {panel_id}]"})
                content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        else:
            content = text_block

        parsed, meta = self._call_json(system_prompt, content)
        qwen_prompt = _sanitize_foreground_prompt(str(parsed.get("qwen_prompt") or ""))
        allowed_rule_ids = {str(r.get("rule_id") or "") for r in approved_skill_rules if r.get("rule_id")}
        applied = [str(rid) for rid in (parsed.get("applied_rule_ids") or []) if str(rid) in allowed_rule_ids]
        return {
            "panel_id": panel_id,
            "qwen_prompt": qwen_prompt,
            "negative_prompt": str(
                parsed.get("negative_prompt")
                or "color, colored, photorealistic, 3d render, speech balloons, text, lettering, panel borders, blurry"
            ),
            "acting_note_ja": str(parsed.get("acting_note_ja") or revision_instruction or human_why),
            "applied_rule_ids": applied,
            "adapter": "live_gemma4_revision",
            "meta": meta,
        }

    def review_composed_page(
        self,
        *,
        panel_id: str,
        page_id: str,
        decision: str,
        revision_instruction: str,
        human_why: str,
        composed_page_png: bytes,
        panel_cutout_png: Optional[bytes] = None,
    ) -> Dict[str, Any]:
        system_prompt = (
            "あなたは MangaGitFlow の一次検収担当（Gemma 4 Vision）です。"
            "添付された組版済み漫画ページ PNG を目視確認し、人間編集長の修正指示と Why が反映されているか検証してください。\n"
            "厳守ルール:\n"
            "1. 純粋な JSON オブジェクト1つのみを返す。\n"
            "2. verdict は PASS / WARN / NEEDS_REVISION のいずれか。\n"
            "3. summary_ja は日本語で簡潔（120文字以内）に所見を書く。\n"
            "4. あなたの検収は一次参考所見であり、最終採用と Skill 昇格は人間編集長が行う。\n"
            '出力JSON形式: {"verdict":"PASS|WARN|NEEDS_REVISION","checks":{"revision_intent_reflected":true,"character_consistency":true,"cutout_clean":true,"balloon_readability":true},"summary_ja":"...","recommended_next_action":"human_review|consider_revision"}'
        )
        req_text = json.dumps(
            {
                "panel_id": panel_id,
                "page_id": page_id,
                "decision": decision,
                "human_revision_instruction": revision_instruction,
                "human_why": human_why,
            },
            ensure_ascii=False,
            indent=2,
        )
        content: List[Dict[str, Any]] = [
            {"type": "text", "text": req_text},
            {"type": "text", "text": f"[Composed Page PNG page_id={page_id}]"},
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{base64.b64encode(composed_page_png).decode('ascii')}"},
            },
        ]
        if panel_cutout_png:
            content.append({"type": "text", "text": f"[Character Cutout PNG panel_id={panel_id}]"})
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{base64.b64encode(panel_cutout_png).decode('ascii')}"},
                }
            )

        parsed, meta = self._call_json(system_prompt, content)
        verdict = str(parsed.get("verdict") or "WARN").strip().upper()
        if verdict not in VALID_VERDICTS:
            verdict = "WARN"
        checks = parsed.get("checks") if isinstance(parsed.get("checks"), dict) else {}
        return {
            "panel_id": panel_id,
            "page_id": page_id,
            "verdict": verdict,
            "checks": {
                "revision_intent_reflected": bool(checks.get("revision_intent_reflected", verdict == "PASS")),
                "character_consistency": bool(checks.get("character_consistency", True)),
                "cutout_clean": bool(checks.get("cutout_clean", True)),
                "balloon_readability": bool(checks.get("balloon_readability", True)),
            },
            "summary_ja": str(parsed.get("summary_ja") or f"[{verdict}] Vision一次検収完了")[:300],
            "recommended_next_action": str(
                parsed.get("recommended_next_action") or ("human_review" if verdict == "PASS" else "consider_revision")
            ),
            "page_sha256": hashlib.sha256(composed_page_png).hexdigest()[:16],
            "adapter": "live_gemma4_vision_review",
            "meta": meta,
        }

    def split_skill_candidates(
        self,
        *,
        panel_id: str,
        decision: str,
        revision_instruction: str,
        human_why: str,
        target_skill_hint: str,
        re_review_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not has_valid_human_why(human_why):
            return {"gemma4_only_candidates": [], "shared_candidates": [], "skipped_reason": "MISSING_HUMAN_WHY"}

        system_prompt = (
            "あなたは Skill 編集候補の仕分け担当（Gemma 4）です。\n"
            "人間編集長が記述した演出意図（human_why）のみを根拠として、再利用可能な Skill 候補を2系統に分離してください。\n"
            "厳守ルール:\n"
            "1. 推測した失敗理由や human_why に含まれない創作理由を勝手に追加しない。\n"
            "2. gemma4_only_candidates: 濃厚描写・具体的ポーズ・衣装の乱れ・ポリシー抵触し得る詳細作画ルール（Gemma 4 専用・完全隔離）。\n"
            "3. shared_candidates: カメラ距離・視線誘導・間の取り方・コマ割り・テンポなど、完全に抽象化されポリシー違反リスクがゼロの演出原則（Neon・Gemma 4 共通）。\n"
            "4. shared_candidates には露骨な身体表現・性的表現・衣装露出表現を絶対に書かない。\n"
            "5. category は general / dialogue / camera / acting / composition / layout / sfx / prompt / continuity のいずれか。\n"
            "6. rule_scope は model_agnostic（演出・組版の普遍ルール）または qwen_edit / comfy_sdxl / gemini / model_specific（特定生成モデル固有制約）のいずれか。\n"
            "7. scene_tone は all / gag / battle / romance / serious / explicit のいずれか。\n"
            '出力JSON形式: {"gemma4_only_candidates":[{"category":"...","rule_scope":"...","scene_tone":"...","rule_body":"...","applicability_note":"..."}],'
            '"shared_candidates":[{"category":"...","rule_scope":"...","scene_tone":"...","rule_body":"...","applicability_note":"..."}]}'
        )
        user_text = json.dumps(
            {
                "panel_id": panel_id,
                "decision": decision,
                "human_revision_instruction": revision_instruction,
                "human_why": human_why,
                "target_skill_hint": target_skill_hint,
                "re_review_verdict": (re_review_result or {}).get("verdict"),
            },
            ensure_ascii=False,
            indent=2,
        )
        parsed, meta = self._call_json(system_prompt, user_text)
        return {
            "gemma4_only_candidates": parsed.get("gemma4_only_candidates") or [],
            "shared_candidates": parsed.get("shared_candidates") or [],
            "adapter": "live_gemma4_skill_splitter",
            "meta": meta,
        }


def validate_and_partition_skill_candidates(
    *,
    raw_split: Dict[str, Any],
    job_id: str,
    panel_id: str,
    decision: str,
    human_why: str,
    re_review_verdict: Optional[str],
    min_cases_for_promotion: int = MIN_CASES_FOR_PROMOTION,
    episode_id: str = "",
    model_provider: str = "",
    tone_hint: str = "",
    source_type: str = "review_revision",
) -> Dict[str, Any]:
    """Layer-1 deterministic guardrail over Gemma 4 dual-track Skill candidates.

    Enforces:
    1. Mandatory human_why: if missing/empty, emits ZERO candidates.
    2. Leak prevention: any `shared` candidate matching POLICY_SENSITIVE_PATTERNS or
       `scene_tone == "explicit"` is blocked from `shared` and quarantined to `gemma4_only`.
    3. Orthogonal scope & tone classification (`rule_scope`, `scene_tone`) separating
       universal manga direction from model-specific constraints and genre norms.
    4. No auto-promotion: every candidate is pinned to `approval_status="Candidate"`,
       `enabled=False`, `promotion_eligible=False`, `min_cases_for_promotion>=2`,
       even when Vision re-review verdict is PASS.
    """
    if not has_valid_human_why(human_why):
        return {
            "gemma4_only": [],
            "shared": [],
            "quarantined_from_shared": [],
            "skipped_reason": "MISSING_HUMAN_WHY",
        }

    human_why_clean = str(human_why).strip()
    human_why_sha = hashlib.sha256(human_why_clean.encode("utf-8")).hexdigest()
    case_id = f"{job_id}:{panel_id}"
    episode_clean = str(episode_id or "").strip()
    now = utc_now_iso()

    gemma4_only_out: List[Dict[str, Any]] = []
    shared_out: List[Dict[str, Any]] = []
    quarantined: List[Dict[str, Any]] = []

    def _build_record(
        raw: Dict[str, Any],
        *,
        track: str,
        quarantined_reason: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            return None
        body = str(raw.get("rule_body") or "").strip()
        if len(body) < MIN_HUMAN_WHY_CHARS:
            return None
        cat = infer_skill_category(
            f"{body} {human_why_clean}",
            decision=decision,
            raw_category=str(raw.get("category") or ""),
        )
        note = str(raw.get("applicability_note") or "").strip()[:300]
        scope = infer_skill_scope(
            f"{body} {note} {human_why_clean}",
            model_provider=model_provider,
            explicit_scope=raw.get("rule_scope"),
        )
        raw_tone = raw.get("scene_tone")
        tone = infer_scene_tone(
            f"{body} {note}" if track == "shared_neon_gemma4" else f"{body} {note} {human_why_clean}",
            tone_hint=raw_tone if (raw_tone is not None and str(raw_tone).strip()) else tone_hint,
        )
        principle_key = _normalize_principle_key(cat, body)
        rec: Dict[str, Any] = {
            "schema_version": "1.1.0",
            "candidate_id": f"{track}_{principle_key}_{job_id[-6:]}",
            "principle_key": principle_key,
            "track": track,  # "gemma4_only" | "shared_neon_gemma4"
            "target_skill": "Gemma4_Skill" if track == "gemma4_only" else "Shared_Neon_Gemma4",
            "approval_status": SKILL_CANDIDATE,
            "enabled": False,
            "promotion_status": "candidate_pending_reuse_verification",
            "promotion_eligible": False,
            "min_cases_for_promotion": max(2, int(min_cases_for_promotion)),
            "reuse_verified_count": 1,
            "supporting_cases": [case_id],
            "supporting_episodes": [episode_clean] if episode_clean else [],
            "category": cat,
            "rule_scope": scope,
            "scope_kind": SKILL_SCOPE_AGNOSTIC if scope == SKILL_SCOPE_AGNOSTIC else SKILL_SCOPE_SPECIFIC,
            "model_target": "all" if scope == SKILL_SCOPE_AGNOSTIC else scope,
            "scene_tone": tone,
            "rule_body": body,
            "applicability_note": note,
            "human_why_present": True,
            "human_why_sha256": human_why_sha,
            # Store raw human_why ONLY in gemma4_only track; shared track stays strictly sanitized
            "human_why": human_why_clean if track == "gemma4_only" else "[REDACTED_USE_SHA256_FOR_TRACE]",
            "source_type": str(source_type or "review_revision"),
            "source_decision": decision,
            "source_panel_id": panel_id,
            "source_job_id": job_id,
            "re_review_verdict": re_review_verdict,
            "re_review_auto_promotion_blocked": True,
            "created_at": now,
        }
        if quarantined_reason:
            rec["quarantined_from_shared"] = True
            rec["quarantine_reason"] = quarantined_reason
        return rec

    for item in raw_split.get("gemma4_only_candidates") or []:
        rec = _build_record(item, track="gemma4_only")
        if rec:
            gemma4_only_out.append(rec)

    for item in raw_split.get("shared_candidates") or []:
        if not isinstance(item, dict):
            continue
        body = str(item.get("rule_body") or "")
        note = str(item.get("applicability_note") or "")
        item_tone = normalize_skill_tone(item.get("scene_tone")) if str(item.get("scene_tone") or "").strip() else SKILL_TONE_ALL
        leak_hits = detect_policy_sensitive_terms(f"{body} {note}")
        if leak_hits or item_tone == SKILL_TONE_EXPLICIT:
            reason_detail = (
                f"ERR_SHARED_SKILL_LEAK_BLOCKED (matched={len(leak_hits)} terms)"
                if leak_hits
                else "ERR_SHARED_SKILL_LEAK_BLOCKED (scene_tone=explicit)"
            )
            q_rec = _build_record(
                {**item, "scene_tone": SKILL_TONE_EXPLICIT},
                track="gemma4_only",
                quarantined_reason=reason_detail,
            )
            if q_rec:
                gemma4_only_out.append(q_rec)
                quarantined.append(
                    {
                        "candidate_id": q_rec["candidate_id"],
                        "reason": q_rec["quarantine_reason"],
                        "matched_count": len(leak_hits),
                    }
                )
            continue
        rec = _build_record(item, track="shared_neon_gemma4")
        if rec:
            shared_out.append(rec)

    return {
        "gemma4_only": gemma4_only_out,
        "shared": shared_out,
        "quarantined_from_shared": quarantined,
        "skipped_reason": None,
    }


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _append_jsonl_with_reuse_tracking(path: Path, candidates: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Idempotently persist JSONL candidates while aggregating cross-case reuse counts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_jsonl(path)

    seen_exact = {
        (str(e.get("source_job_id") or ""), str(e.get("source_panel_id") or ""), str(e.get("principle_key") or ""))
        for e in existing
    }
    cases_by_principle: Dict[str, List[str]] = {}
    episodes_by_principle: Dict[str, List[str]] = {}
    for e in existing:
        pk = str(e.get("principle_key") or "")
        if not pk:
            continue
        bucket = cases_by_principle.setdefault(pk, [])
        for cid in e.get("supporting_cases") or []:
            if cid not in bucket:
                bucket.append(cid)
        ep_bucket = episodes_by_principle.setdefault(pk, [])
        for ep in e.get("supporting_episodes") or []:
            if ep and ep not in ep_bucket:
                ep_bucket.append(ep)

    written: List[Dict[str, Any]] = []
    with open(path, "a", encoding="utf-8") as fh:
        for cand in candidates:
            exact_key = (
                str(cand.get("source_job_id") or ""),
                str(cand.get("source_panel_id") or ""),
                str(cand.get("principle_key") or ""),
            )
            if exact_key in seen_exact:
                continue
            seen_exact.add(exact_key)

            pk = str(cand.get("principle_key") or "")
            bucket = cases_by_principle.setdefault(pk, [])
            for cid in cand.get("supporting_cases") or []:
                if cid not in bucket:
                    bucket.append(cid)
            ep_bucket = episodes_by_principle.setdefault(pk, [])
            for ep in cand.get("supporting_episodes") or []:
                if ep and ep not in ep_bucket:
                    ep_bucket.append(ep)

            record = dict(cand)
            record["supporting_cases"] = list(bucket)
            record["supporting_episodes"] = list(ep_bucket)
            record["reuse_verified_count"] = len(bucket)
            min_cases = max(2, int(record.get("min_cases_for_promotion") or MIN_CASES_FOR_PROMOTION))
            record["min_cases_for_promotion"] = min_cases
            # NEVER auto-approve or auto-enable; only mark ready_for_human_audit once >= min_cases
            record["approval_status"] = SKILL_CANDIDATE
            record["enabled"] = False
            if len(bucket) >= min_cases:
                record["promotion_eligible"] = True
                record["promotion_status"] = "ready_for_human_and_opencode_audit"
            else:
                record["promotion_eligible"] = False
                record["promotion_status"] = "candidate_pending_reuse_verification"

            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            written.append(record)

    return {
        "path": str(path),
        "written_count": len(written),
        "written": written,
    }


def persist_dual_track_skill_jsonl(
    *,
    project_dir: Path,
    validated_split: Dict[str, Any],
) -> Dict[str, Any]:
    """Write validated dual-track candidates to learning/gemma4_only_skills.jsonl and learning/shared_skills.jsonl."""
    learning_dir = Path(project_dir) / "learning"
    gemma4_path = learning_dir / "gemma4_only_skills.jsonl"
    shared_path = learning_dir / "shared_skills.jsonl"

    g4_res = _append_jsonl_with_reuse_tracking(gemma4_path, validated_split.get("gemma4_only") or [])
    sh_res = _append_jsonl_with_reuse_tracking(shared_path, validated_split.get("shared") or [])
    return {
        "gemma4_only_jsonl": g4_res,
        "shared_jsonl": sh_res,
        "quarantined_from_shared": validated_split.get("quarantined_from_shared") or [],
        "skipped_reason": validated_split.get("skipped_reason"),
    }


def append_revision_audit_log(
    *,
    project_dir: Path,
    entry: Dict[str, Any],
) -> Path:
    """Append sanitized revision + Vision re-review audit entry under .manga/gemma4_revision_logs.jsonl."""
    log_path = Path(project_dir) / ".manga" / "gemma4_revision_logs.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return log_path


def append_learning_source(
    *,
    project_dir: Path,
    entry: Dict[str, Any],
) -> Path:
    """Append an approved human revision/reflection source event under .manga/learning_sources.jsonl."""
    log_path = Path(project_dir) / ".manga" / "learning_sources.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return log_path


def read_learning_sources(project_dir: Path) -> List[Dict[str, Any]]:
    """Read durable learning source events from .manga/learning_sources.jsonl."""
    return _read_jsonl(Path(project_dir) / ".manga" / "learning_sources.jsonl")
