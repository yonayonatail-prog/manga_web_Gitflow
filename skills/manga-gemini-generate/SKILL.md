---
name: manga-gemini-generate
description: Generate panel artwork for a Manga Gitflow episode pack with the Gemini web UI, driven over CDP (Chrome DevTools Protocol) attached to a user-launched Chrome. Use when the user wants episode01-style background-inclusive JPEG panels generated from a master JSON (e.g. kurorekishi), including character reference-sheet attachments and resumable batching.
---

Generate complete background-inclusive panel JPEGs for a Manga Gitflow source pack by driving the Gemini web app through CDP. The pack is the source of truth; this skill only turns panel data into Gemini prompts and images. It does not edit the pack.

## Prerequisites

1. A Chrome started by the user with a debug port and the user's Google login. Ask the user to run (or start it yourself only with explicit permission):

   `& "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="C:\Users\<user>\agentbrowser-chrome" https://gemini.google.com/app`

   Verify with `http://127.0.0.1:9222/json/version`. Playwright-launched browsers are rejected by Google login ("browser not safe") — never try to log in from them.

2. The episode master JSON (schema_version 1.0) with `pages[].panels[]` including `visual` (character, shot, pose, expression, prompt, size) and `background` prompts.

## Invocation

From the Manga Gitflow repository root:

```
node skills/manga-gemini-generate/tools/gemini_gen.mjs --master <episode.json> --out <dir> [options]
```

Options:

- `--out <dir>` (required) — output root; images land as `<panelID>.jpg`, logs/state under dotfiles inside it
- `--port <n>` — CDP port, default 9222
- `--only <p001_01,p002_02>` — restrict to specific panel IDs (implies ignore saved state)
- `--ref <charId>=<path>` — attach a character reference sheet; repeatable. A ref is attached only to panels whose `visual.character` matches the charId; a【添付リファレンス】clause is appended to those prompts
- `--retries <n>` — extra passes over failures, default 2
- `--spacing <ms>` — pause between panels, default 8000
- `--force` — ignore saved success marks

## What the script does

For every panel (new chat per panel):

1. Build the prompt with `public/guides.mjs → createPanelPrompt(master, page, panel, 'gemini')` — the same template the app's "指示をコピー" uses. Also write a `.txt` per prompt into `<out>/prompts/`.
2. Attach the mapped reference (CDP trusted click on the 「アップロードとツール」 button, then `DOM.setFileInputFiles`).
3. Insert the prompt into the editor (`Input.insertText`) after a trusted click focus guarantee, send with Enter.
4. Wait for completion: last `model-response` contains an `img` with `naturalWidth > 0` **and** the 「フルサイズの画像をダウンロード」 button exists (up to 5 min).
5. Trusted-click download; fall back to `Page.getResourceContent` and then canvas/blob capture if no file appears. Validate magic bytes (`ff d8` JPEG / `89 50` PNG …) and finalize `<panelID>.jpg`.
6. Record `ok` / `error` in `<out>/.gemini-gen-state.json`; failures save a `debug_<panelID>.jpg` screenshot for diagnosis.

The script is idempotent: successful panels are skipped on re-run. Hardened internals (CDP send timeout, ws-onclose rejection, connection re-establish, focus retry, upload-menu retry) are already built in — do not strip them to "simplify".

## Failure handling

- `editor never focused` / `file input not found` — SPA timing; retried automatically. Persistent cases show in `debug_*.jpg`; re-run when the tab is idle.
- `image not produced in time` — generation is slow or rate-limited (free Gemini quota resets on a rolling window). Re-running later resumes only the failures.
- Download location: browser-level `setDownloadBehavior` points at `<out>/.gemini-dl/`; the script also polls `%USERPROFILE%\Downloads` as a fallback because Gemini occasionally ignores it.
- Never open or click inside the Gemini tab while a batch runs; trusted CDP events interleave with real input.

## Output contract

- `<out>/<panelID>.jpg` — one background-inclusive panel per `panel.id`
- `<out>/prompts/<panelID>.txt` — the exact Gemini prompt used
- No dialogue, balloons, SFX, panel borders or page numbers are baked in; the renderer owns text. If an image violates this, regenerate that panel rather than editing it.

## Compliance

Real-model usage counts against the user's free Gemini quota; batches of ~24 panels take 1–2 hours. Prefer resuming over regenerating. Do not touch locked or `source: manual` assets in packs, and do not feed paid API keys — web UI only.
