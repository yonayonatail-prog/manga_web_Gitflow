---
title: 添付画像から元画像を復元する（charsheet の source 確保）
tags: [concept, character-sheet, attachments, sqlite, opencode-desktop, source-image]
sourceRefs:
  - ~/.local/share/opencode/opencode.db
  - skills/manga-character-sheet/SKILL.md
lastReviewed: 2026-11-10
---

# 添付画像から元画像を復元する

発注が `キャラシート回して。元画像: <>` のように**パスが空**で来ても、チャットに添付された画像はディスクから復元できる。
`manga-character-sheet` は `--source` に実ファイルを要求する（Gemini へ `DOM.setFileInputFiles` で投げるため）ので、まずこれを解決する。

## 手順

```python
import sqlite3, os, json, base64
p = os.path.expanduser('~/.local/share/opencode/opencode.db')
c = sqlite3.connect('file:' + p + '?mode=ro', uri=True)
for (data,) in c.execute("select data from session_message where session_id=? and type='user' order by seq", (sid,)):
    for f in json.loads(data).get('files') or []:
        open(dest, 'wb').write(base64.b64decode(f['data']))
```

- 実体は `~/.local/share/opencode/opencode.db` → `session_message`（`type='user'`）→ `data` JSON の `files[N].data`（**base64 の JPEG 本体**）。
- `metadata.displayText` に本文、`text` にプレーンテキストも入っている。
- `blob` / `blob_ref` / `session_part` / `event` テーブルは空。探しても出てこない。
- `%TEMP%\opencode\attach_0.jpg` は**同時に走っている別セッションが上書きする**ので当てにしない（別セッションの画像を掴む事故になる）。復元先は最初から `build/characters/<id>/source.jpg` を指定し、`%TEMP%` を経由するなら直後にサイズ（1493x2000 など）を照合する。
- 2026-11 の DB では `metadata.attachments` は空配列で、本体は `files[]` 側にしかない。`attachments` を見て「添付なし」と判断しないこと。
- `files[N].data` は**接頭辞なしの生 base64**。`data:image/...;base64,` の正規表現で DB を走査しても空振りする（沼田 2026-11-10 はこれで一度「添付が無い」と誤診した）。`json.loads(data)['files'][i]['data']` を素直に `b64decode` する。`mime` が `image/jpeg` でも `name` は `image.png` になっていることがあるので、拡張子は `mime` から決める。
- `AppData\Roaming\ai.opencode.desktop\drafts.sqlite` の `blob` は「未送信ドラフト」だけ。送信済みメッセージの画像は無い。

## 復元できたかの確認

`describe_image` はこの環境で使えない（Ollama の vision モデル未導入）ので、**WinRT の `Windows.Media.Ocr`** で看板の語を拾って照合する。
縦書きの漫画ページは精度が低いが、「古書」「100円均一」のような短い語なら一致を見られる。
サイズ（例: 1493x2000）とバイト数も、候補ファイルとの同一性判定に使える。

## 関連

- [[entities/manga-character-sheet]] — `--source` を受け取る側のスキル
- [[concepts/manga-page-capture]] — 漫画ページを素材化する別ルート
