---
title: 漫画ページのキャプチャ手順（少年ジャンプ＋）
tags: [browser, capture, reference-data, jumpplus]
sourceRefs: ["https://shonenjumpplus.com/episode/10833519556325022081", "https://shonenjumpplus.com/episode/13932016480028740137", "漫画教師データ/README.md"]
lastReviewed: 2026-11-10
---

# 漫画ページのキャプチャ手順（少年ジャンプ＋）

参照用の漫画ページ画像を OpenCode の `browser` ツールで収集したときの手順と落とし穴。
成果物は [[concepts/manga-teacher-data]] を参照。

## リーダーの構造

- ページは `<canvas class="page-image js-page-image">` に描画される。**クロスオリジン画像を描いているため taint されており
  `toDataURL()` は SecurityError**。ピクセルの直接エクスポートはできないので、取得はスクリーンショットのみ。
- キャンバスのバッファは **760×1200**、CSS 表示サイズは **476×752**（1.6 倍で supersample しているだけ）。
- レイアウトは RTL の見開き。`.image-container.js-viewer-content` の子が**12 個固定のスロット**で、
  `right` オフセットを 980px ずつ動かして見開きを切り替える。
- スライダー `.slider.js-slider` の `value` が見開き位置（1..max）、`max` が見開き数。
  位置 `p` はスロット `2p-2` と `2p-1` を表示する（例: `p=1` → スロット 0,1）。
- 右スロットが先のページ、左スロットが後のページ（RTL）。紙面ノンブルも右→左で小さくなる。
- 前後には**漫画ではないページ**が挟まる: スロット 0 = フロントのリンク/広告ページ、末尾側に `page-ad` と
  `back-matter-area`（「次の話を読む」）。ファイル化するのは `canvas` を持つスロットのみ。

## 落とし穴

1. **canvas は遠いページで破棄される**。DOM 上スロットは残るが中身が空になるので、撮る前にその見開き位置まで移動する。
2. 最後の見開きで `js-slide-forward` を押すと**次話へ遷移**してしまう。スライダーが `max` に達したら押さない。
3. ウィンドウが勝手にスクロールし（`scrollY` が 100 などになる）、ページ上部が欠ける。撮影前に `scrollTo(0,0)`。
4. `.json` エンドポイント（`data-json-url`）は直 `fetch` すると `{"error":{"message":"wrong feature"}}`。ページ数はスライダーから読む。
5. 表示サイズのまま撮ると 476×752 になる。原寸が要るならキャンバスの CSS を 760×1200 に固定し、
   上下 2 回（1 回目 0〜751px、2 回目は 620px 上へシフト）撮って結合する。重なり帯の差分が 0 なら位置合わせは成功。

## 手順（まとめ）

```js
// 1. 目的の見開きへ移動（クリックで value を合わせる）
for (let i=0;i<12 && +slider.value !== target;i++)
  document.querySelector(+slider.value < target ? '.js-slide-forward' : '.js-slide-backward').click();
// 2. 目的スロット以外を visibility:hidden、対象を position:fixed; left:0; top:0; 760x1200
// 3. screenshot → top:-620px にして再度 screenshot → PIL で結合して 760x1200
```

取得した 2 話はいずれも**1 話 7 ページ**（紙面ノンブルは誌面通し番号で 24/25、128/129 のように連番）。

## 権利面

画像はすべて著作物。ローカルの参照利用に留め、`漫画教師データ/README.md` に再配布不可である旨を明記している。
元画像ファイル（CDN のページ URL）を直接ダウンロードする方法は取っていない。
