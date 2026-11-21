import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { BALLOON_SHAPE_META, balloonIconHTML } from '../shared/balloon-svg.mjs';

test('A: build-strip is relocated into app-header right after header-project and bottom grid row is removed', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');

  const renderMatch = appJs.match(/function render\(\)\{[\s\S]*?\n\}/);
  assert.ok(renderMatch, 'render() function must exist');
  const renderSrc = renderMatch[0];

  const projectPos = renderSrc.indexOf('<div class="header-project">');
  const buildStripPos = renderSrc.indexOf('${buildStrip()}');
  const headerClosePos = renderSrc.indexOf('</header>');
  const inspectorPos = renderSrc.indexOf('${inspector()}');

  assert.ok(projectPos > 0, 'header-project must exist');
  assert.ok(buildStripPos > projectPos && buildStripPos < headerClosePos, 'buildStrip() must be rendered inside app-header right after header-project');
  assert.ok(renderSrc.indexOf('${buildStrip()}', headerClosePos) === -1, 'buildStrip() must not be rendered below main-workspace/inspector');
  assert.ok(inspectorPos > headerClosePos);

  assert.match(stylesCss, /\.app-shell\{[^}]*grid-template-rows:72px 1fr;/, 'app-shell must drop the 135px bottom row');
  assert.doesNotMatch(stylesCss, /\.build-strip\{[^}]*grid-row:3/, 'build-strip must no longer occupy grid-row 3');
});

test('B: sidebar removes panel-list under page-item and editor renders page carousel controls', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');

  const sidebarMatch = appJs.match(/function sidebar\(\)\{[\s\S]*?\n\}/);
  assert.ok(sidebarMatch, 'sidebar() function must exist');
  assert.ok(!sidebarMatch[0].includes('panel-list'), 'sidebar must not render per-panel title list under page-item');
  assert.ok(!sidebarMatch[0].includes('panel-nav'), 'sidebar must not render panel-nav items');
  assert.ok(!sidebarMatch[0].includes('mini-slots'), 'sidebar must not render mini-slots bar chart under page-item');

  assert.ok(appJs.includes('class="page-carousel-stage"'), 'editor must render carousel stage container');
  assert.ok(appJs.includes('class="carousel-arrow prev"'), 'editor must render left carousel arrow button');
  assert.ok(appJs.includes('class="carousel-arrow next"'), 'editor must render right carousel arrow button');
  assert.ok(appJs.includes('class="page-carousel-nav"'), 'editor must render carousel page navigation dots');
  assert.ok(appJs.includes('class="carousel-dot'), 'editor must render page dot buttons with data-page');

  assert.match(stylesCss, /\.page-carousel-stage\s*\{/);
  assert.match(stylesCss, /\.carousel-arrow\s*\{/);
  assert.match(stylesCss, /\.page-carousel-nav\s*\{/);
});

test('C: balloon shape picker uses 4 columns and ~60% scaled icons', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');

  for (const meta of BALLOON_SHAPE_META) {
    const svg = balloonIconHTML(meta.id);
    assert.ok(svg.includes('width="20"'), `Default icon width for ${meta.id} should be 20px (~60% of 34px)`);
    assert.ok(svg.includes('height="13"'), `Default icon height for ${meta.id} should be 13px (~60% of 22px)`);
  }

  assert.match(appJs, /function balloonShapePickerHTML[\s\S]*?balloonIconHTML\(meta\.id,\{width:20,height:13/);
  assert.match(stylesCss, /\.balloon-shape-grid\s*\{[^}]*grid-template-columns:\s*repeat\(4,\s*minmax\(0,\s*1fr\)\)/);
});
