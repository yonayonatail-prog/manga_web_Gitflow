"""Page composition renderer abstraction (Headless Chrome + Mock) & optional PSD export.

Bridges MangaGitFlow's official shared/renderer.mjs (`renderPageToCanvas`) to the
Python worker via scripts/render_pages_headless.mjs so only modified pages are
rendered to publication-grade PNGs and uploaded to Google Drive for mobile review.
"""
from __future__ import annotations

import abc
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Sequence

from worker.external_api import make_minimal_rgba_png
from worker.sheets_client import ERR_PAGE_RENDER_ERROR


ROOT = Path(__file__).resolve().parents[1]
HEADLESS_RENDER_SCRIPT = ROOT / "scripts" / "render_pages_headless.mjs"


class PageRenderError(RuntimeError):
    """Raised when headless page composition rendering fails (never silently mocked)."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.error_code = ERR_PAGE_RENDER_ERROR
        self.retryable = retryable


class BasePageRenderer(abc.ABC):
    """Abstract interface for rendering MangaGitFlow composed page PNGs."""

    @abc.abstractmethod
    def render_pages(
        self,
        *,
        page_ids: Sequence[str],
        master: Dict[str, Any],
        project_dir: Path,
        mgf_url: Optional[str] = None,
        scale: float = 2.0,
        locale: str = "ja",
    ) -> Dict[str, bytes]:
        """Render the specified page_ids and return {page_id: png_bytes}."""
        pass


class MockPageRenderer(BasePageRenderer):
    """Offline, browser-free deterministic page PNG renderer for unit/CI tests."""

    def __init__(self):
        self.calls: List[Dict[str, Any]] = []

    def render_pages(
        self,
        *,
        page_ids: Sequence[str],
        master: Dict[str, Any],
        project_dir: Path,
        mgf_url: Optional[str] = None,
        scale: float = 2.0,
        locale: str = "ja",
    ) -> Dict[str, bytes]:
        unique_ids = list(dict.fromkeys(str(p).strip() for p in page_ids if str(p).strip()))
        self.calls.append({"page_ids": unique_ids, "scale": scale, "locale": locale})
        pages_by_id = {
            str(p.get("id")): p
            for p in (master.get("pages") or [])
            if isinstance(p, dict) and p.get("id")
        }

        out: Dict[str, bytes] = {}
        for pid in unique_ids:
            page = pages_by_id.get(pid)
            if page is None:
                raise PageRenderError(f"組版対象ページが正本に存在しません: {pid}")
            out[pid] = self._render_mock_page_png(master, page)
        return out

    def _render_mock_page_png(self, master: Dict[str, Any], page: Dict[str, Any]) -> bytes:
        # Derive a deterministic color fingerprint from page content so layout/dialogue changes alter output hash
        digest_hex = hashlib.sha256(
            json.dumps(page, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        tint = int(digest_hex[:2], 16) % 40
        try:
            from PIL import Image, ImageDraw

            page_size = master.get("page_size") or {}
            w = max(120, min(400, int(page_size.get("width") or 800) // 4))
            h = max(160, min(560, int(page_size.get("height") or 1120) // 4))
            img = Image.new("RGBA", (w, h), (255, 254, 250, 255))
            draw = ImageDraw.Draw(img)
            panels = page.get("panels") or []
            n = max(1, len(panels))
            pad = 8
            slot_h = max(20, (h - pad * (n + 1)) // n)
            for idx, panel in enumerate(panels):
                y1 = pad + idx * (slot_h + pad)
                y2 = min(h - pad, y1 + slot_h)
                fill_v = 230 - ((idx * 15 + tint) % 50)
                draw.rectangle([pad, y1, w - pad, y2], fill=(fill_v, fill_v, fill_v, 255), outline=(37, 37, 37, 255), width=2)
                if panel.get("dialogue"):
                    draw.ellipse([w - pad - 44, y1 + 4, w - pad - 4, min(y2 - 4, y1 + 36)], fill=(255, 255, 255, 255), outline=(37, 37, 37, 255))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:
            return make_minimal_rgba_png(32, 44, (240 - tint, 240 - tint, 235 - tint, 255))


class HeadlessChromePageRenderer(BasePageRenderer):
    """Production headless renderer invoking scripts/render_pages_headless.mjs (shared/renderer.mjs)."""

    def __init__(
        self,
        *,
        node_executable: str = "node",
        chrome_path: Optional[str] = None,
        timeout_seconds: float = 90.0,
    ):
        self.node_executable = node_executable
        self.chrome_path = chrome_path
        self.timeout_seconds = float(timeout_seconds)

    def render_pages(
        self,
        *,
        page_ids: Sequence[str],
        master: Dict[str, Any],
        project_dir: Path,
        mgf_url: Optional[str] = None,
        scale: float = 2.0,
        locale: str = "ja",
    ) -> Dict[str, bytes]:
        unique_ids = list(dict.fromkeys(str(p).strip() for p in page_ids if str(p).strip()))
        if not unique_ids:
            return {}
        if not HEADLESS_RENDER_SCRIPT.exists():
            raise PageRenderError(f"ヘッドレス組版スクリプトが見つかりません: {HEADLESS_RENDER_SCRIPT}")

        proj_path = Path(project_dir).resolve()
        viewer_dir = proj_path / "build" / "viewer"
        assets_dir = proj_path / "build" / "assets"
        use_viewer_dir = (viewer_dir / "master.json").exists() and (viewer_dir / "build_manifest.json").exists()

        with tempfile.TemporaryDirectory(prefix="mgf-render-pages-") as tmp:
            out_dir = Path(tmp)
            master_tmp = out_dir / "_render_master.json"
            master_tmp.write_text(json.dumps(master, ensure_ascii=False), encoding="utf-8")
            cmd = [
                self.node_executable,
                str(HEADLESS_RENDER_SCRIPT),
                "--pages",
                ",".join(unique_ids),
                "--out-dir",
                str(out_dir),
                "--master-file",
                str(master_tmp),
                "--scale",
                str(scale),
                "--locale",
                locale,
                "--timeout-ms",
                str(int(self.timeout_seconds * 1000)),
            ]
            if assets_dir.exists():
                cmd.extend(["--assets-dir", str(assets_dir)])
            if use_viewer_dir:
                cmd.extend(["--viewer-dir", str(viewer_dir)])
            if mgf_url:
                cmd.extend(["--mgf-url", mgf_url])
            if not use_viewer_dir and not mgf_url and not assets_dir.exists():
                raise PageRenderError(
                    f"組版ソース (build/viewer または mgf_url) が見つかりません: {viewer_dir}"
                )

            if self.chrome_path:
                cmd.extend(["--chrome", str(self.chrome_path)])

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=self.timeout_seconds + 15.0,
                )
            except subprocess.TimeoutExpired as exc:
                raise PageRenderError(
                    f"ヘッドレスページ組版がタイムアウトしました ({','.join(unique_ids)})"
                ) from exc
            except OSError as exc:
                raise PageRenderError(f"ヘッドレス組版プロセス起動失敗: {exc}") from exc

            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()[-800:]
                raise PageRenderError(
                    f"ヘッドレスページ組版が失敗しました (exit={proc.returncode}): {detail}"
                )

            results: Dict[str, bytes] = {}
            for pid in unique_ids:
                png_path = out_dir / f"{pid}.png"
                if not png_path.exists():
                    raise PageRenderError(f"組版 PNG が出力されませんでした: {pid}")
                data = png_path.read_bytes()
                if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
                    raise PageRenderError(f"組版出力が有効な PNG ではありません: {pid}")
                results[pid] = data
            return results


def export_panel_psds(
    *,
    master: Dict[str, Any],
    panel_ids: Sequence[str],
    project_dir: Path,
    output_dir: Optional[Path] = None,
) -> Dict[str, str]:
    """Optionally export finish-ready layered PSD files for target panels using builder/export_psd.py."""
    try:
        from builder.export_psd import export_panel_to_psd
    except Exception as exc:
        raise PageRenderError(
            f"PSD 出力ライブラリ (pytoshop / builder.export_psd) が利用できません: {exc}"
        ) from exc

    proj = Path(project_dir).resolve()
    asset_dir = proj / "build" / "assets"
    psd_dir = Path(output_dir).resolve() if output_dir else (proj / "build" / "psd")
    psd_dir.mkdir(parents=True, exist_ok=True)

    target_set = set(panel_ids)
    exported: Dict[str, str] = {}
    for page in master.get("pages") or []:
        for panel in page.get("panels") or []:
            pid = str(panel.get("id") or "")
            if pid not in target_set:
                continue
            out_psd = psd_dir / f"{pid}.psd"
            export_panel_to_psd(panel=panel, master=master, asset_dir=asset_dir, output_psd_path=out_psd)
            exported[pid] = str(out_psd)
    return exported
