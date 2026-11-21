---
name: manga-gemini-generate
description: Generate panel artwork for a Manga Gitflow episode pack with the Gemini web UI. Supports both safe manual generation via an all-in-one HTML prompt stepper (with one-click character sheet clipboard copy) and experimental headless batch generation over CDP.
---

# Manga Gemini Generate

Manga Gitflow の台本・ネーム（master JSON）から、Gemini Web UI 向けのコマ画像生成プロンプトを作成し、効率的に画像を制作するためのツール・スキルです。

---

## 運用モード（2つの方法）

### ① 安全・規約準拠：HTML プロンプトステッパー（推奨）
Google 利用規約に 100% 準拠した手動コピペ運用です。
「毎回ファイルピッカーからキャラシート画像を探して添付するのが面倒」という最大のネックを解決するため、**キャラシート画像データを HTML に Base64 で内蔵し、Clipboard API で画像 Blob をワンクリックで直接コピー**できます。

#### 1. ステッパー HTML の生成
```bash
npm run stepper
# または
python tools/generate_prompt_stepper.py --ep1 examples/psd/ep1/ep01_master_rev1.json --ep2 examples/psd/ep2/ep02_master.json
```
生成先: `build/panel-prompts/worldpsd/prompt_stepper.html`

#### 2. 生成と操作フロー（ファイル選択不要）
1. `build/panel-prompts/worldpsd/prompt_stepper.html` を通常のブラウザで開く。
2. ステッパー上で **`[1]`**（または「🖼️ 画像コピー」ボタン）を押す → クリップボードにキャラシート画像が入る。
3. Gemini Web UI で **`Ctrl + V`** → 入力欄にキャラ画像が直接添付される。
4. ステッパー上で **`[C]`**（または「📋 プロンプトをコピー」ボタン）を押す。
5. Gemini Web UI で **`Ctrl + V`** して **`Enter`** → 生成開始。
6. ステッパー上で **`[N]`** を押す → 完了チェックが付いて次のコマへ。

---

### ② 実験的：CDP による完全自動バッチ生成（非推奨・規約注意）
ログイン済み Chrome のデバッグポート（CDP）に裏から接続し、Gemini Web UI を自動操作して画像を連続生成・自動ダウンロードします。
※短時間での大量リクエストは Bot 検知やレート制限、Google アカウントの利用制限リスクを伴うため、本番・メインアカウントでの常用は推奨しません。

#### 起動手順
1. デバッグポート付きで Chrome を起動:
   ```powershell
   & "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="C:\Users\<user>\agentbrowser-chrome" https://gemini.google.com/app
   ```
2. スクリプト実行:
   ```bash
   node skills/manga-gemini-generate/tools/gemini_gen.mjs --master <episode.json> --out <dir> [options]
   ```
   - `--dry`: 画像生成を行わず、`<out>/prompts/*.txt` の書き出しのみ実行。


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
