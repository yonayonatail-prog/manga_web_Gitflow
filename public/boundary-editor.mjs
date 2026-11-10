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
import { computePanelGeometry } from '/shared/panel-geometry.mjs';
import { renderPage } from '/shared/renderer.mjs';

// Drag modes and endpoint clamping adapted from Gutterline.
export function mountBoundaryEditor(canvas, master, page, manifest, commit, options={}) {
  const size = master.page_size;
  const panelIds = page.panels.map(panel => panel.id);
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.classList.add('boundary-editor');
  svg.setAttribute('viewBox', `0 0 ${size.width} ${size.height}`);
  svg.setAttribute('aria-label', 'コマ境界。線をドラッグして移動、端をドラッグして傾斜');
  const preview = document.createElement('div');
  preview.className = 'boundary-preview';
  canvas.append(preview, svg);
  const original = canvas.firstElementChild;
  let drag, rendered;

  function handle(tag, attributes, split, endpoint) {
    const element = document.createElementNS(svg.namespaceURI, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    element.addEventListener('pointerdown', event => {
      if (drag || event.button !== 0) return;
      event.preventDefault();
      const node = split.path.reduce((current, index) => current.c[index], page.composition.tree);
      const vertical = node.dir === 'v';
      const rect = svg.getBoundingClientRect();
      drag = {
        id: event.pointerId, split, endpoint, node, start: vertical ? event.clientX : event.clientY,
        scale: vertical ? size.width / rect.width / split.bounds.w : size.height / rect.height / split.bounds.h
      };
      svg.setPointerCapture(event.pointerId);
    });
    svg.append(element);
  }

  function geometry(composition) {
    const splits = [];
    computePanelGeometry(composition, size, panelIds, split => splits.push(split));
    return splits;
  }

  function draw(splits) {
    svg.replaceChildren();
    for (const split of splits) {
      const [[x1, y1], [x2, y2]] = split.segment;
      handle('line', { x1, y1, x2, y2, class: 'boundary-line' }, split);
    }
    for (const split of splits) {
      split.segment.forEach(([cx, cy], i) => handle('circle',
        { cx, cy, r: Math.min(size.width, size.height) * .008, class: 'boundary-end' }, split, i));
    }
  }

  svg.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    const { node, start, scale, split, endpoint } = drag;
    const delta = ((node.dir === 'v' ? event.clientX : event.clientY) - start) * scale;
    if (delta === 0 && !drag.candidate) return;
    const candidate = structuredClone(page.composition);
    const target = split.path.reduce((current, index) => current.c[index], candidate.tree);
    // Translate both ends by the same amount to preserve the angle.
    const keys = endpoint === undefined ? ['a', 'b'] : [endpoint === 0 ? 'a' : 'b'];
    const min = Math.min(...keys.map(key => node[key]));
    const max = Math.max(...keys.map(key => node[key]));
    const movement = Math.max(Math.min(0, .02 - min), Math.min(Math.max(0, .98 - max), delta));
    for (const key of keys) target[key] = node[key] + movement;
    drag.candidate = candidate;
    let splits;
    try {
      splits = geometry(candidate);
    } catch {
      svg.classList.add('invalid');
      return;
    }
    svg.classList.remove('invalid');
    rendered?.destroy();
    preview.replaceChildren();
    const previewPage = { ...page, composition: candidate };
    const previewMaster = { ...master, pages: master.pages.map(item => item === page ? previewPage : item) };
    rendered = renderPage(preview, previewMaster, previewPage, manifest, options);
    original.style.visibility = 'hidden';
    draw(splits);
  });

  function reset() {
    drag = undefined;
    rendered?.destroy();
    rendered = undefined;
    preview.replaceChildren();
    original.style.visibility = '';
    svg.classList.remove('invalid');
  }

  svg.addEventListener('pointerup', event => {
    if (drag?.id !== event.pointerId) return;
    const candidate = drag.candidate;
    reset();
    if (candidate) commit(candidate);
  });
  svg.addEventListener('lostpointercapture', () => {
    if (!drag) return;
    reset();
    draw(geometry(page.composition));
  });
  draw(geometry(page.composition));
  return () => {
    reset();
    svg.remove();
    preview.remove();
  };
}
