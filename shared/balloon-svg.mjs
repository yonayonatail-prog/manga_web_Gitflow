/**
 * Parametric single-outline SVG balloon generator and icon helpers.
 * Uses isotropic page-logical viewBox coordinates so stroke widths and
 * contours scale consistently across preview zoom and export resolution.
 */

import { BALLOON_SHAPES, TAIL_STYLES } from './model.mjs';

const NS = 'http://www.w3.org/2000/svg';

export const BALLOON_SHAPE_META = [
  { id: 'ellipse', label: '会話', title: '通常の会話（楕円）', paddingRatio: 0.11, iconTail: { style: 'triangle', tip: { x: 9, y: 36 } } },
  { id: 'thought', label: '思考', title: '心の声・思考（モコモコ雲）', paddingRatio: 0.14, iconTail: { style: 'dots', tip: { x: 8, y: 36 } } },
  { id: 'box', label: '枠', title: 'ナレーション・説明（四角）', paddingRatio: 0.08, iconTail: null },
  { id: 'rounded', label: '角丸', title: '柔らかい四角・端末音', paddingRatio: 0.09, iconTail: { style: 'curved', tip: { x: 9, y: 36 } } },
  { id: 'double_box', label: '二重枠', title: '回想・強調ナレーション', paddingRatio: 0.12, iconTail: null },
  { id: 'jagged', label: 'ギザギザ', title: '怒り・大声・驚き', paddingRatio: 0.17, iconTail: { style: 'triangle', tip: { x: 9, y: 36 } } },
  { id: 'flash', label: 'フラッシュ', title: '心の叫び・衝撃', paddingRatio: 0.18, iconTail: null },
  { id: 'burst', label: '爆発', title: '絶叫・ツッコミ', paddingRatio: 0.18, iconTail: { style: 'zigzag', tip: { x: 9, y: 36 } } },
  { id: 'wavy', label: '波線', title: '弱気・震え・不安', paddingRatio: 0.13, iconTail: null },
  { id: 'dashed', label: '破線', title: '小声・ひそひそ話', paddingRatio: 0.11, iconTail: null },
  { id: 'none', label: '枠なし', title: '枠なし（白フチ文字）', paddingRatio: 0.06, iconTail: null }
];

export const TAIL_STYLE_META = [
  { id: 'none', label: 'なし' },
  { id: 'triangle', label: '通常' },
  { id: 'curved', label: 'カーブ' },
  { id: 'dots', label: '思考点々' },
  { id: 'zigzag', label: '稲妻' }
];

const clamp = (v, min, max) => Math.max(min, Math.min(max, v));
const bounded = (v, min, max) => (min > max ? max : clamp(v, min, max));
const fmt = (n) => Number(n.toFixed(2));

function normAngle(a) {
  const twoPi = Math.PI * 2;
  return ((a % twoPi) + twoPi) % twoPi;
}

function angleDiff(a, b) {
  let d = normAngle(a - b);
  if (d > Math.PI) d -= Math.PI * 2;
  return d;
}

function pseudo(i) {
  const x = Math.sin(i * 127.1 + 311.7) * 43758.5453;
  return x - Math.floor(x);
}

export function normalizeBalloonShape(shape) {
  if (shape === 'cloud') return 'thought';
  return BALLOON_SHAPES.includes(shape) ? shape : 'ellipse';
}

export function resolveTailStyle(balloon) {
  if (!balloon?.tail) return 'none';
  if (balloon.tail.style && TAIL_STYLES.includes(balloon.tail.style)) return balloon.tail.style;
  const shape = normalizeBalloonShape(balloon.shape);
  return shape === 'thought' ? 'dots' : 'triangle';
}

export function balloonPaddingRatio(shape) {
  const canonical = normalizeBalloonShape(shape);
  return BALLOON_SHAPE_META.find((item) => item.id === canonical)?.paddingRatio ?? 0.11;
}

export function computeBalloonStrokeWidth(pageWidth) {
  return Math.max(1.2, Number(pageWidth || 800) * 0.003);
}

function buildEllipseSampler(cx, cy, rx, ry, count = 360) {
  const cum = new Float64Array(count + 1);
  let px = cx + rx;
  let py = cy;
  for (let i = 1; i <= count; i++) {
    const a = (i / count) * Math.PI * 2;
    const x = cx + rx * Math.cos(a);
    const y = cy + ry * Math.sin(a);
    cum[i] = cum[i - 1] + Math.hypot(x - px, y - py);
    px = x;
    py = y;
  }
  const total = cum[count];
  return {
    total,
    angleAt(frac) {
      const target = (((frac % 1) + 1) % 1) * total;
      let lo = 0;
      let hi = count;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (cum[mid] < target) lo = mid + 1;
        else hi = mid;
      }
      const i = Math.max(1, lo);
      const t = (target - cum[i - 1]) / Math.max(1e-6, cum[i] - cum[i - 1]);
      return ((i - 1 + t) / count) * Math.PI * 2;
    }
  };
}

function tailSegmentPath(pStart, pEnd, tip, tailStyle, minDim) {
  const mx = (pStart.x + pEnd.x) / 2;
  const my = (pStart.y + pEnd.y) / 2;
  const dx = tip.x - mx;
  const dy = tip.y - my;
  const len = Math.max(1, Math.hypot(dx, dy));
  const ux = dx / len;
  const uy = dy / len;
  const nx = -uy;
  const ny = ux;

  if (tailStyle === 'curved') {
    const bend = Math.min(len * 0.25, minDim * 0.22);
    const c1x = pStart.x + (tip.x - pStart.x) * 0.45 + nx * bend;
    const c1y = pStart.y + (tip.y - pStart.y) * 0.45 + ny * bend;
    const c2x = pEnd.x + (tip.x - pEnd.x) * 0.45 + nx * bend * 0.55;
    const c2y = pEnd.y + (tip.y - pEnd.y) * 0.45 + ny * bend * 0.55;
    return `Q ${fmt(c1x)} ${fmt(c1y)} ${fmt(tip.x)} ${fmt(tip.y)} Q ${fmt(c2x)} ${fmt(c2y)} ${fmt(pEnd.x)} ${fmt(pEnd.y)}`;
  }

  if (tailStyle === 'zigzag') {
    const amp = bounded(minDim * 0.08, 2.5, Math.min(len * 0.35, minDim * 0.16));
    const p1x = mx + ux * len * 0.36 + nx * amp;
    const p1y = my + uy * len * 0.36 + ny * amp;
    const p2x = mx + ux * len * 0.56 - nx * amp * 0.85;
    const p2y = my + uy * len * 0.56 - ny * amp * 0.85;
    const p3x = mx + ux * len * 0.60 - nx * amp * 0.35;
    const p3y = my + uy * len * 0.60 - ny * amp * 0.35;
    const p4x = mx + ux * len * 0.32 + nx * amp * 1.45;
    const p4y = my + uy * len * 0.32 + ny * amp * 1.45;
    return `L ${fmt(p1x)} ${fmt(p1y)} L ${fmt(p2x)} ${fmt(p2y)} L ${fmt(tip.x)} ${fmt(tip.y)} L ${fmt(p3x)} ${fmt(p3y)} L ${fmt(p4x)} ${fmt(p4y)} L ${fmt(pEnd.x)} ${fmt(pEnd.y)}`;
  }

  return `L ${fmt(tip.x)} ${fmt(tip.y)} L ${fmt(pEnd.x)} ${fmt(pEnd.y)}`;
}

function ellipseOutline(cx, cy, rx, ry, tail, sw) {
  const pt = (a) => ({ x: cx + rx * Math.cos(a), y: cy + ry * Math.sin(a) });
  const hasOutlineTail = tail && ['triangle', 'curved', 'zigzag'].includes(tail.style);
  const minDim = Math.min(rx, ry) * 2;

  if (hasOutlineTail && tail.tip) {
    const tip = tail.tip;
    if (Math.hypot((tip.x - cx) / rx, (tip.y - cy) / ry) > 1.08) {
      const tAngle = Math.atan2((tip.y - cy) / ry, (tip.x - cx) / rx);
      const speed = Math.hypot(rx * Math.sin(tAngle), ry * Math.cos(tAngle));
      const baseW = bounded(minDim * 0.16, sw * 3.2, minDim * 0.32);
      const dTheta = clamp((baseW / 2) / Math.max(speed, 1), 0.08, 0.42);
      const aStart = tAngle - dTheta;
      const aEnd = tAngle + dTheta;
      const pEnd = pt(aEnd);
      const pStart = pt(aStart);
      const span = Math.PI * 2 - dTheta * 2;
      const steps = Math.max(2, Math.ceil(span / (Math.PI / 2)));
      const step = span / steps;
      let d = `M ${fmt(pEnd.x)} ${fmt(pEnd.y)}`;
      for (let i = 0; i < steps; i++) {
        const a0 = aEnd + i * step;
        const a1 = a0 + step;
        const p0 = pt(a0);
        const p3 = pt(a1);
        const k = (4 / 3) * Math.tan((a1 - a0) / 4);
        d += ` C ${fmt(p0.x - k * rx * Math.sin(a0))} ${fmt(p0.y + k * ry * Math.cos(a0))} ${fmt(p3.x + k * rx * Math.sin(a1))} ${fmt(p3.y - k * ry * Math.cos(a1))} ${fmt(p3.x)} ${fmt(p3.y)}`;
      }
      return `${d} ${tailSegmentPath(pStart, pEnd, tip, tail.style, minDim)} Z`;
    }
  }

  let d = `M ${fmt(cx + rx)} ${fmt(cy)}`;
  for (let i = 0; i < 4; i++) {
    const a0 = (i * Math.PI) / 2;
    const a1 = ((i + 1) * Math.PI) / 2;
    const p0 = pt(a0);
    const p3 = pt(a1);
    const k = (4 / 3) * Math.tan(Math.PI / 8);
    d += ` C ${fmt(p0.x - k * rx * Math.sin(a0))} ${fmt(p0.y + k * ry * Math.cos(a0))} ${fmt(p3.x + k * rx * Math.sin(a1))} ${fmt(p3.y - k * ry * Math.cos(a1))} ${fmt(p3.x)} ${fmt(p3.y)}`;
  }
  return `${d} Z`;
}

function rectOutline(x0, y0, w, h, radius, tail, sw) {
  const x1 = x0 + w;
  const y1 = y0 + h;
  const cx = x0 + w / 2;
  const cy = y0 + h / 2;
  const r = Math.min(radius, w * 0.25, h * 0.25);
  const segs = [];
  if (w - 2 * r > 0) segs.push({ type: 'line', x0: x0 + r, y0, x1: x1 - r, y1: y0, len: w - 2 * r, side: 'top' });
  if (r > 0) segs.push({ type: 'arc', cx: x1 - r, cy: y0 + r, r, a0: -Math.PI / 2, a1: 0, len: (Math.PI * r) / 2 });
  if (h - 2 * r > 0) segs.push({ type: 'line', x0: x1, y0: y0 + r, x1, y1: y1 - r, len: h - 2 * r, side: 'right' });
  if (r > 0) segs.push({ type: 'arc', cx: x1 - r, cy: y1 - r, r, a0: 0, a1: Math.PI / 2, len: (Math.PI * r) / 2 });
  if (w - 2 * r > 0) segs.push({ type: 'line', x0: x1 - r, y0: y1, x1: x0 + r, y1, len: w - 2 * r, side: 'bottom' });
  if (r > 0) segs.push({ type: 'arc', cx: x0 + r, cy: y1 - r, r, a0: Math.PI / 2, a1: Math.PI, len: (Math.PI * r) / 2 });
  if (h - 2 * r > 0) segs.push({ type: 'line', x0, y0: y1 - r, x1: x0, y1: y0 + r, len: h - 2 * r, side: 'left' });
  if (r > 0) segs.push({ type: 'arc', cx: x0 + r, cy: y0 + r, r, a0: Math.PI, a1: Math.PI * 1.5, len: (Math.PI * r) / 2 });

  const ptAtSeg = (seg, t) => (seg.type === 'line'
    ? { x: seg.x0 + (seg.x1 - seg.x0) * t, y: seg.y0 + (seg.y1 - seg.y0) * t }
    : { x: seg.cx + seg.r * Math.cos(seg.a0 + (seg.a1 - seg.a0) * t), y: seg.cy + seg.r * Math.sin(seg.a0 + (seg.a1 - seg.a0) * t) });

  const emitSeg = (seg, t0, t1) => {
    if (seg.type === 'line') {
      const p = ptAtSeg(seg, t1);
      return ` L ${fmt(p.x)} ${fmt(p.y)}`;
    }
    const a0 = seg.a0 + (seg.a1 - seg.a0) * t0;
    const a1 = seg.a0 + (seg.a1 - seg.a0) * t1;
    const p0 = ptAtSeg(seg, t0);
    const p3 = ptAtSeg(seg, t1);
    const k = (4 / 3) * Math.tan((a1 - a0) / 4);
    return ` C ${fmt(p0.x - k * seg.r * Math.sin(a0))} ${fmt(p0.y + k * seg.r * Math.cos(a0))} ${fmt(p3.x + k * seg.r * Math.sin(a1))} ${fmt(p3.y - k * seg.r * Math.cos(a1))} ${fmt(p3.x)} ${fmt(p3.y)}`;
  };

  const hasOutlineTail = tail && ['triangle', 'curved', 'zigzag'].includes(tail.style);
  if (hasOutlineTail && tail.tip) {
    const tip = tail.tip;
    const dx = tip.x - cx;
    const dy = tip.y - cy;
    const sx = Math.abs(dx) > 1e-4 ? (w / 2) / Math.abs(dx) : 1e9;
    const sy = Math.abs(dy) > 1e-4 ? (h / 2) / Math.abs(dy) : 1e9;
    const scale = Math.min(sx, sy);
    if (scale < 0.94) {
      const hitX = cx + dx * scale;
      const hitY = cy + dy * scale;
      const targetSide = sx < sy ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'bottom' : 'top');
      const segIdx = segs.findIndex((s) => s.side === targetSide);
      if (segIdx >= 0) {
        const seg = segs[segIdx];
        const maxBase = seg.len * 0.72;
        const baseW = bounded(Math.min(w, h) * 0.16, Math.min(sw * 3.2, maxBase), maxBase);
        const hitT = clamp(Math.hypot(hitX - seg.x0, hitY - seg.y0) / Math.max(1, seg.len), 0, 1);
        const halfT = Math.min(0.42, (baseW / 2) / Math.max(1, seg.len));
        const t0 = clamp(hitT - halfT, 0.03, Math.max(0.03, 0.97 - halfT * 2));
        const t1 = clamp(t0 + halfT * 2, t0 + 0.02, 0.97);
        const pStart = ptAtSeg(seg, t0);
        const pEnd = ptAtSeg(seg, t1);
        let d = `M ${fmt(pEnd.x)} ${fmt(pEnd.y)}${emitSeg(seg, t1, 1)}`;
        for (let k = 1; k < segs.length; k++) d += emitSeg(segs[(segIdx + k) % segs.length], 0, 1);
        d += emitSeg(seg, 0, t0);
        return `${d} ${tailSegmentPath(pStart, pEnd, tip, tail.style, Math.min(w, h))} Z`;
      }
    }
  }

  const pFirst = ptAtSeg(segs[0], 0);
  let d = `M ${fmt(pFirst.x)} ${fmt(pFirst.y)}`;
  for (const s of segs) d += emitSeg(s, 0, 1);
  return `${d} Z`;
}

function periodicOutline(shape, cx, cy, rx, ry, tail, sw) {
  const minDim = Math.min(rx, ry) * 2;
  const sampler = buildEllipseSampler(cx, cy, rx, ry);
  const targetLen = shape === 'thought' ? bounded(minDim * 0.25, sw * 5, sw * 14)
    : shape === 'wavy' ? bounded(minDim * 0.16, sw * 3.5, sw * 9)
    : shape === 'flash' ? bounded(minDim * 0.11, sw * 2.5, sw * 6.5)
    : bounded(minDim * 0.17, sw * 4, sw * 10);

  let N = clamp(Math.round(sampler.total / Math.max(2, targetLen)), 8, shape === 'flash' ? 44 : 26);
  if (N % 2 === 1) N++;

  const anchors = Array.from({ length: N }, (_, i) => {
    const a = sampler.angleAt(i / N);
    return { x: cx + rx * Math.cos(a), y: cy + ry * Math.sin(a), a };
  });

  const units = anchors.map((p0, i) => {
    const p1 = anchors[(i + 1) % N];
    const dx = p1.x - p0.x;
    const dy = p1.y - p0.y;
    const len = Math.max(1, Math.hypot(dx, dy));
    const ux = dx / len;
    const uy = dy / len;
    const nx = uy;
    const ny = -ux;
    const midA = Math.atan2((p0.y + p1.y) / 2 - cy, (p0.x + p1.x) / 2 - cx);
    let cmd = '';

    if (shape === 'thought') {
      const h = len * (0.48 + 0.14 * pseudo(i));
      const c1x = p0.x + nx * h + ux * len * 0.08;
      const c1y = p0.y + ny * h + uy * len * 0.08;
      const c2x = p1.x + nx * h - ux * len * 0.08;
      const c2y = p1.y + ny * h - uy * len * 0.08;
      cmd = `C ${fmt(c1x)} ${fmt(c1y)} ${fmt(c2x)} ${fmt(c2y)} ${fmt(p1.x)} ${fmt(p1.y)}`;
    } else if (shape === 'wavy') {
      const amp = bounded(minDim * 0.055, Math.min(sw * 1.2, len * 0.4), len * 0.45);
      const mx = (p0.x + p1.x) / 2;
      const my = (p0.y + p1.y) / 2;
      const c1x = p0.x + ux * len * 0.25 + nx * amp;
      const c1y = p0.y + uy * len * 0.25 + ny * amp;
      const c2x = p0.x + ux * len * 0.75 - nx * amp;
      const c2y = p0.y + uy * len * 0.75 - ny * amp;
      cmd = `Q ${fmt(c1x)} ${fmt(c1y)} ${fmt(mx)} ${fmt(my)} Q ${fmt(c2x)} ${fmt(c2y)} ${fmt(p1.x)} ${fmt(p1.y)}`;
    } else if (shape === 'jagged' || shape === 'flash') {
      const mult = shape === 'flash' ? 0.65 + 0.55 * pseudo(i) : 0.78 + 0.35 * (i % 2);
      const maxSpike = len * (shape === 'flash' ? 1.5 : 1.15);
      const spike = bounded(minDim * (shape === 'flash' ? 0.14 : 0.13), Math.min(sw * 2.2, maxSpike), maxSpike) * mult;
      const px = (p0.x + p1.x) / 2 + nx * spike;
      const py = (p0.y + p1.y) / 2 + ny * spike;
      cmd = `L ${fmt(px)} ${fmt(py)} L ${fmt(p1.x)} ${fmt(p1.y)}`;
    } else {
      // burst
      const maxSpike = len * 1.35;
      const spike = bounded(minDim * 0.16, Math.min(sw * 3, maxSpike), maxSpike) * (i % 2 === 0 ? 1.1 : 0.72);
      const px = (p0.x + p1.x) / 2 + nx * spike;
      const py = (p0.y + p1.y) / 2 + ny * spike;
      const c1x = p0.x + (px - p0.x) * 0.45 - nx * spike * 0.12;
      const c1y = p0.y + (py - p0.y) * 0.45 - ny * spike * 0.12;
      const c2x = px + (p1.x - px) * 0.55 - nx * spike * 0.12;
      const c2y = py + (p1.y - py) * 0.55 - ny * spike * 0.12;
      cmd = `Q ${fmt(c1x)} ${fmt(c1y)} ${fmt(px)} ${fmt(py)} Q ${fmt(c2x)} ${fmt(c2y)} ${fmt(p1.x)} ${fmt(p1.y)}`;
    }
    return { p0, p1, midA, cmd, len };
  });

  const hasOutlineTail = tail && ['triangle', 'curved', 'zigzag'].includes(tail.style);
  if (hasOutlineTail && tail.tip) {
    const tip = tail.tip;
    if (Math.hypot((tip.x - cx) / rx, (tip.y - cy) / ry) > 1.2) {
      const tAngle = Math.atan2(tip.y - cy, tip.x - cx);
      let bestIdx = 0;
      let bestDiff = Infinity;
      units.forEach((u, idx) => {
        const diff = Math.abs(angleDiff(u.midA, tAngle));
        if (diff < bestDiff) {
          bestDiff = diff;
          bestIdx = idx;
        }
      });
      const targetBase = bounded(minDim * 0.15, sw * 3.2, minDim * 0.28);
      const skip = clamp(Math.round(targetBase / Math.max(1, units[bestIdx].len)), 1, Math.max(1, Math.floor(N / 5)));
      const startIdx = (bestIdx - Math.floor(skip / 2) + N) % N;
      const endIdx = (startIdx + skip) % N;
      const pStart = units[startIdx].p0;
      const pEnd = units[endIdx].p0;
      let d = `M ${fmt(pEnd.x)} ${fmt(pEnd.y)}`;
      for (let k = 0; k < N - skip; k++) d += ` ${units[(endIdx + k) % N].cmd}`;
      return `${d} ${tailSegmentPath(pStart, pEnd, tip, tail.style, minDim)} Z`;
    }
  }

  let d = `M ${fmt(units[0].p0.x)} ${fmt(units[0].p0.y)}`;
  for (const u of units) d += ` ${u.cmd}`;
  return `${d} Z`;
}

function boundaryPointForDots(shape, W, H, pad, tip) {
  const cx = W / 2;
  const cy = H / 2;
  const dx = tip.x - cx;
  const dy = tip.y - cy;
  if (shape === 'box' || shape === 'rounded' || shape === 'double_box') {
    const hw = Math.max(4, W / 2 - pad);
    const hh = Math.max(4, H / 2 - pad);
    const sx = Math.abs(dx) > 1e-4 ? hw / Math.abs(dx) : 1e9;
    const sy = Math.abs(dy) > 1e-4 ? hh / Math.abs(dy) : 1e9;
    const scale = Math.min(sx, sy);
    if (scale >= 0.94) return null;
    return { x: cx + dx * scale, y: cy + dy * scale };
  }
  const rx = Math.max(4, W / 2 - pad * 1.15);
  const ry = Math.max(4, H / 2 - pad * 1.15);
  if (Math.hypot(dx / rx, dy / ry) <= 1.1) return null;
  const a = Math.atan2(dy / ry, dx / rx);
  return { x: cx + rx * Math.cos(a), y: cy + ry * Math.sin(a) };
}

/**
 * Computes pure SVG geometry (viewBox + element specs) for a dialogue balloon.
 */
export function buildBalloonGeometry({ shape, width, height, tail, strokeWidth }) {
  const canonical = normalizeBalloonShape(shape);
  const W = Math.max(12, width);
  const H = Math.max(12, height);
  const sw = Math.max(0.8, strokeWidth);
  const pad = sw * 1.35;
  const cx = W / 2;
  const cy = H / 2;
  const baseAttrs = { fill: '#fffefa', stroke: '#252525', 'stroke-width': fmt(sw), 'stroke-linejoin': 'round' };
  const elements = [];

  if (canonical !== 'none') {
    if (canonical === 'box' || canonical === 'rounded' || canonical === 'double_box') {
      const radius = canonical === 'rounded' ? Math.min(W, H) * 0.16 : Math.min(1.5, Math.min(W, H) * 0.04);
      const d = rectOutline(pad, pad, Math.max(4, W - pad * 2), Math.max(4, H - pad * 2), radius, tail, sw);
      elements.push({ tag: 'path', attrs: { d, ...baseAttrs } });
      if (canonical === 'double_box') {
        const gap = Math.max(sw * 2.1, Math.min(W, H) * 0.065);
        const iw = W - (pad + gap) * 2;
        const ih = H - (pad + gap) * 2;
        if (iw > 3 && ih > 3) {
          elements.push({ tag: 'rect', attrs: { x: fmt(pad + gap), y: fmt(pad + gap), width: fmt(iw), height: fmt(ih), fill: 'none', stroke: '#252525', 'stroke-width': fmt(sw * 0.75) } });
        }
      }
    } else if (canonical === 'ellipse' || canonical === 'dashed') {
      const rx = Math.max(4, W / 2 - pad);
      const ry = Math.max(4, H / 2 - pad);
      const d = ellipseOutline(cx, cy, rx, ry, tail, sw);
      const attrs = canonical === 'dashed'
        ? { d, ...baseAttrs, 'stroke-dasharray': `${fmt(sw * 2.6)} ${fmt(sw * 1.9)}`, 'stroke-linecap': 'round' }
        : { d, ...baseAttrs };
      elements.push({ tag: 'path', attrs });
    } else {
      const insetFactor = canonical === 'thought' ? 0.105 : canonical === 'wavy' ? 0.06 : 0.15;
      const inset = Math.min(W, H) * insetFactor;
      const rx = Math.max(4, W / 2 - pad - inset);
      const ry = Math.max(4, H / 2 - pad - inset);
      const d = periodicOutline(canonical, cx, cy, rx, ry, tail, sw);
      elements.push({ tag: 'path', attrs: { d, ...baseAttrs } });
    }
  }

  if (tail && tail.style === 'dots' && tail.tip && canonical !== 'none') {
    const start = boundaryPointForDots(canonical, W, H, pad, tail.tip);
    if (start) {
      const rBase = bounded(Math.min(W, H) * 0.068, sw * 1.4, sw * 3.8);
      const scales = [1, 0.68, 0.42];
      [0.28, 0.62, 0.94].forEach((t, idx) => {
        const r = rBase * scales[idx];
        elements.push({
          tag: 'ellipse',
          attrs: {
            cx: fmt(start.x + (tail.tip.x - start.x) * t),
            cy: fmt(start.y + (tail.tip.y - start.y) * t),
            rx: fmt(r),
            ry: fmt(r * 0.85),
            ...baseAttrs
          }
        });
      });
    }
  }

  return { viewBox: `0 0 ${fmt(W)} ${fmt(H)}`, width: fmt(W), height: fmt(H), elements };
}

export function populateBalloonSVG(svg, geometry) {
  const doc = svg.ownerDocument ?? document;
  svg.replaceChildren();
  svg.setAttribute('viewBox', geometry.viewBox);
  svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
  for (const item of geometry.elements) {
    const el = doc.createElementNS(NS, item.tag);
    for (const [k, v] of Object.entries(item.attrs)) el.setAttribute(k, String(v));
    svg.append(el);
  }
  return svg;
}

/**
 * Generates an inline SVG string for miniature shape buttons in Studio UI.
 */
export function balloonIconHTML(shapeId, { width = 20, height = 13, strokeWidth = 2.8 } = {}) {
  const meta = BALLOON_SHAPE_META.find((item) => item.id === shapeId) ?? BALLOON_SHAPE_META[0];
  if (meta.id === 'none') {
    return `<svg class="balloon-shape-icon" width="${width}" height="${height}" viewBox="0 0 46 30" aria-hidden="true"><rect x="4" y="3" width="38" height="24" rx="3" fill="#fffefa" stroke="#555" stroke-width="2.4" stroke-dasharray="4 3"/><text x="23" y="19" text-anchor="middle" font-size="11" fill="#444" font-family="serif">文</text></svg>`;
  }
  const geometry = buildBalloonGeometry({ shape: meta.id, width: 46, height: 30, tail: meta.iconTail, strokeWidth });
  const body = geometry.elements
    .map((el) => `<${el.tag} ${Object.entries(el.attrs).map(([k, v]) => `${k}="${v}"`).join(' ')}/>`)
    .join('');
  return `<svg class="balloon-shape-icon" width="${width}" height="${height}" viewBox="${geometry.viewBox}" aria-hidden="true">${body}</svg>`;
}

/**
 * Estimates a clean tail tip coordinate in panel-normalized coordinates pointing
 * toward the dialogue speaker's character layer inside the panel.
 */
export function suggestSpeakerTail(panel, dialogue, characterLayers) {
  const box = dialogue.balloon;
  const bcx = box.x + box.w / 2;
  const bcy = box.y + box.h / 2;
  const layer = characterLayers.find((item) => (item.character_id ?? panel.visual.character) === dialogue.speaker) ?? characterLayers[0];
  const t = layer?.transform ?? panel.layout ?? { x: 0.5, y: 0, scale: 1 };
  const targetX = clamp(t.x ?? 0.5, -0.5, 1.5);
  const targetY = clamp((t.y ?? 0) + 0.24 * (t.scale ?? 1), 0.14, 0.85);

  let dx = targetX - bcx;
  let dy = targetY - bcy;
  const rx = Math.max(0.02, box.w / 2);
  const ry = Math.max(0.02, box.h / 2);
  let normDist = Math.hypot(dx / rx, dy / ry);

  if (normDist < 0.12) {
    dx = bcx > 0.5 ? -0.25 : 0.25;
    dy = 0.25;
    normDist = Math.hypot(dx / rx, dy / ry);
  }

  const edgeX = bcx + dx / normDist;
  const edgeY = bcy + dy / normDist;
  const rawDist = Math.hypot(targetX - edgeX, targetY - edgeY);
  const rayLen = Math.max(1e-4, Math.hypot(dx, dy));
  const reach = normDist <= 1.05 ? 0.11 : clamp(rawDist * 0.65, 0.08, 0.24);

  const tx = clamp(Math.round((edgeX + (dx / rayLen) * reach) * 100) / 100, -2, 2);
  const ty = clamp(Math.round((edgeY + (dy / rayLen) * reach) * 100) / 100, -2, 2);
  const existing = resolveTailStyle(box);
  const style = existing !== 'none' ? existing : (normalizeBalloonShape(box.shape) === 'thought' ? 'dots' : 'triangle');
  return { x: tx, y: ty, style };
}
