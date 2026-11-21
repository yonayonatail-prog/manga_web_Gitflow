/*
MIT License
Copyright (c) 2026 Stanislav Stankovic

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
// Portions of this module are derived from Gutterline's bboxOf, clipHalf,
// splitLine, and recursive computeLayout.
// Copyright 2026 Stanislav Stankovic. MIT License.

const EPS = 1e-9;

function isFiniteNonNegative(value) {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

function malformed(message) {
  return new Error(`computePanelGeometry: ${message}`);
}

function bboxOf(points) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const point of points) {
    const x = point[0];
    const y = point[1];
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
  }
  return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
}

function polygonArea(points) {
  let sum = 0;
  for (let i = 0; i < points.length; i += 1) {
    const current = points[i];
    const next = points[(i + 1) % points.length];
    sum += current[0] * next[1] - next[0] * current[1];
  }
  return sum / 2;
}

function clipHalf(points, inside, intersect) {
  const output = [];
  if (points.length === 0) return output;
  let previous = points[points.length - 1];
  let previousInside = inside(previous);
  for (const current of points) {
    const currentInside = inside(current);
    if (currentInside) {
      if (!previousInside) {
        output.push(intersect(previous, current));
      }
      output.push(current);
    } else if (previousInside) {
      output.push(intersect(previous, current));
    }
    previous = current;
    previousInside = currentInside;
  }
  return output;
}


function splitLine({dir,a,b},{x,y,w,h}) {
  return dir==='h' ? [[x,y+a*h],[x+w,y+b*h]] : [[x+a*w,y],[x+b*w,y+h]];
}

function sanitizePolygon(points) {
  const cleaned = [];
  for (const point of points) {
    if (!Array.isArray(point) || point.length !== 2) {
      throw malformed('polygon vertex must be a pair of numbers');
    }
    const x = point[0];
    const y = point[1];
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      throw malformed('polygon vertex must be finite');
    }
    const last = cleaned[cleaned.length - 1];
    if (last && Math.abs(last[0] - x) < EPS && Math.abs(last[1] - y) < EPS) {
      continue;
    }
    cleaned.push([x, y]);
  }
  if (cleaned.length > 1) {
    const first = cleaned[0];
    const last = cleaned[cleaned.length - 1];
    if (Math.abs(first[0] - last[0]) < EPS && Math.abs(first[1] - last[1]) < EPS) {
      cleaned.pop();
    }
  }
  return cleaned;
}

function validateCollectIds(node, seenIds, visiting) {
  if (!node || typeof node !== 'object') {
    throw malformed('node must be an object');
  }
  if (visiting.has(node)) {
    throw malformed('cycle detected in composition tree');
  }
  visiting.add(node);
  if (node.t === 'leaf') {
    const id = node.panel_id;
    if (typeof id !== 'string' || id.length === 0) {
      throw malformed('leaf panel_id must be a non-empty string');
    }
    if (seenIds.has(id)) {
      throw malformed(`duplicate panel_id "${id}"`);
    }
    seenIds.add(id);
  } else if (node.t === 'split') {
    if (node.dir !== 'h' && node.dir !== 'v') {
      throw malformed(`invalid split direction "${String(node.dir)}"`);
    }
    if (!Array.isArray(node.c) || node.c.length !== 2) {
      throw malformed('split node must have exactly two children in c');
    }

    if (![node.a,node.b].every(v=>Number.isFinite(v)&&v>=0&&v<=1)) {
      throw malformed('split endpoints must be between 0 and 1');
    }
    validateCollectIds(node.c[0], seenIds, visiting);
    validateCollectIds(node.c[1], seenIds, visiting);
  } else {
    throw malformed(`unknown node type "${String(node.t)}"`);
  }
  visiting.delete(node);
}

function validatePolygon(points, context) {
  if (!Array.isArray(points) || points.length < 3) {
    throw malformed(`${context}: fewer than 3 vertices`);
  }
  for (const point of points) {
    if (
      !Array.isArray(point) ||
      point.length !== 2 ||
      !Number.isFinite(point[0]) ||
      !Number.isFinite(point[1])
    ) {
      throw malformed(`${context}: invalid vertex`);
    }
  }
  const bounds = bboxOf(points);
  if (!(bounds.w > EPS) || !(bounds.h > EPS)) {
    throw malformed(`${context}: degenerate polygon bounds`);
  }
  const area = Math.abs(polygonArea(points));
  if (!(area > EPS)) {
    throw malformed(`${context}: degenerate polygon area`);
  }
}

export function computePanelGeometry(composition, pageSize, panelIds, onSplit, options = {}) {
  if (!composition || typeof composition !== 'object') {
    throw malformed('composition must be an object');
  }
  if (!pageSize || typeof pageSize !== 'object') {
    throw malformed('pageSize must be an object');
  }
  const pageWidth = pageSize.width;
  const pageHeight = pageSize.height;
  if (!Number.isFinite(pageWidth) || pageWidth <= 0) {
    throw malformed('pageSize.width must be a positive finite number');
  }
  if (!Number.isFinite(pageHeight) || pageHeight <= 0) {
    throw malformed('pageSize.height must be a positive finite number');
  }
  const gutter = composition.gutter_px;
  if (!isFiniteNonNegative(gutter)) {
    throw malformed('gutter_px must be a finite nonnegative number');
  }
  if (!composition.tree || typeof composition.tree !== 'object') {
    throw malformed('composition.tree is required');
  }

  const seenIds = new Set();
  validateCollectIds(composition.tree, seenIds, new Set());

  let requested = null;
  if (panelIds !== undefined) {
    if (!Array.isArray(panelIds)) {
      throw malformed('panelIds must be an array when provided');
    }
    requested = new Set();
    for (const id of panelIds) {
      if (typeof id !== 'string') {
        throw malformed('panelIds entries must be strings');
      }
      if (!seenIds.has(id)) {
        throw malformed(`unknown panel_id "${id}"`);
      }
      if (requested.has(id)) throw malformed('duplicate panel id');
      requested.add(id);
    }
  }

  if (requested && requested.size !== seenIds.size) throw malformed('unknown panel_id in tree');
  const result = new Map();
  const halfGutter = gutter / 2;

  const record = (id, points) => {
    const finalPoints = sanitizePolygon(points);
    validatePolygon(finalPoints, `panel "${id}"`);
    if (requested && !requested.has(id)) {
      return;
    }
    if (result.has(id)) {
      throw malformed(`panel "${id}" produced multiple times`);
    }
    if (options?.bleeds && options.bleeds[id]) {
      const bleedSides = options.bleeds[id];
      const trim = options.trim ?? { margin_top: 0, margin_bottom: 0, margin_inside: 0, margin_outside: 0 };
      const bleedPx = (options.bleed_mm ?? 3) * (pageSize.unit === 'mm' ? 1 : (pageWidth / 150));
      // Expand vertices that touch the trim margin outward to the page edge + bleedPx
      for (let i = 0; i < finalPoints.length; i++) {
        const pt = finalPoints[i];
        if (bleedSides.includes('left') && Math.abs(pt[0] - trim.margin_inside) < 1e-3) {
          pt[0] = -bleedPx;
        }
        if (bleedSides.includes('right') && Math.abs(pt[0] - (pageWidth - trim.margin_outside)) < 1e-3) {
          pt[0] = pageWidth + bleedPx;
        }
        if (bleedSides.includes('top') && Math.abs(pt[1] - trim.margin_top) < 1e-3) {
          pt[1] = -bleedPx;
        }
        if (bleedSides.includes('bottom') && Math.abs(pt[1] - (pageHeight - trim.margin_bottom)) < 1e-3) {
          pt[1] = pageHeight + bleedPx;
        }
      }
    }
    const bounds = bboxOf(finalPoints);
    const localPoints = finalPoints.map((point) => [
      bounds.w > 0 ? (point[0] - bounds.x) / bounds.w : 0,
      bounds.h > 0 ? (point[1] - bounds.y) / bounds.h : 0,
    ]);
    result.set(id, { points: finalPoints, bounds, localPoints });
  };

  const computeLayout = (node, polygon, path = []) => {
    if (node.t === 'leaf') {
      record(node.panel_id, polygon);
      return;
    }
    const bounds = bboxOf(polygon);
    if (!(bounds.w > EPS) || !(bounds.h > EPS)) {
      throw malformed('split parent polygon is degenerate');
    }

    const [[x,y],[endX,endY]]=splitLine(node,bounds);
    const dx=endX-x, dy=endY-y;
    const length=Math.hypot(dx,dy);
    const sign=node.dir==='h'?1:-1;
    const child=side=>{
      const offset=([px,py])=>side*sign*(dx*(py-y)-dy*(px-x))/length-halfGutter;
      return clipHalf(polygon,p=>offset(p)>=0,(a,b)=>{
        const t=offset(a)/(offset(a)-offset(b));
        return [a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])];
      });
    };
    const childA=child(-1), childB=child(1);
    if (childA.length < 3 || childB.length < 3) {
      throw malformed('split produced an empty child region');
    }
    if (onSplit) {
      // Intersect the centre line with the parent, including slanted parent edges.
      const distance = ([px, py]) => dx * (py - y) - dy * (px - x);
      const hits = [];
      polygon.forEach((point, index) => {
        const next = polygon[(index + 1) % polygon.length];
        const a = distance(point), b = distance(next);
        if (Math.abs(a) < EPS) hits.push(point);
        if (a * b < 0) hits.push(point.map((value, axis) => value + (next[axis] - value) * a / (a - b)));
      });
      const axis = node.dir === 'v' ? 1 : 0;
      hits.sort((a, b) => a[axis] - b[axis]);
      onSplit({ path, bounds, segment: [hits[0], hits.at(-1)] });
    }
    computeLayout(node.c[0], childA, [...path, 0]);
    computeLayout(node.c[1], childB, [...path, 1]);
  };

  const trim = options?.trim;
  const rootPolygon = trim
    ? [
        [trim.margin_inside ?? 0, trim.margin_top ?? 0],
        [pageWidth - (trim.margin_outside ?? 0), trim.margin_top ?? 0],
        [pageWidth - (trim.margin_outside ?? 0), pageHeight - (trim.margin_bottom ?? 0)],
        [trim.margin_inside ?? 0, pageHeight - (trim.margin_bottom ?? 0)],
      ]
    : [
        [0, 0],
        [pageWidth, 0],
        [pageWidth, pageHeight],
        [0, pageHeight],
      ];
  computeLayout(composition.tree, rootPolygon);

  if (requested) {
    for (const id of requested) {
      if (!result.has(id)) {
        throw malformed(`panel "${id}" was requested but not produced`);
      }
    }
  }

  return result;
}
