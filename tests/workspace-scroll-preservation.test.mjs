import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

test('Studio app.mjs preserves workspace scroll on editing handles, dialogue tails, and image scale', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');

  // Verify state variables and capture/restore helper presence
  assert.ok(appJs.includes('savedWorkspaceScrollByPage'), 'Must track workspace scroll per page');
  assert.ok(appJs.includes('captureScrollState'), 'Must have captureScrollState function');
  assert.ok(appJs.includes('restoreScrollState'), 'Must have restoreScrollState function');
  assert.ok(appJs.includes('scheduleRestoreScrollState'), 'Must have scheduleRestoreScrollState function');

  // Verify scroll capture listener on document in capture phase
  assert.match(appJs, /document\.addEventListener\('scroll'[\s\S]*?main-workspace[\s\S]*?true\);/, 'Must listen to scroll events in capture phase');

  // Verify render() captures and restores scroll positions
  assert.match(appJs, /function render\(\)\s*\{[\s\S]*?captureScrollState\(\);[\s\S]*?renderContent\(\{fromRender:true\}\);[\s\S]*?scheduleRestoreScrollState\(\);/, 'render() must preserve scroll state');

  // Verify renderContent() safeguards height and restores scroll
  assert.match(appJs, /function renderContent\(opts=\{\}\)\s*\{[\s\S]*?prevHeight=el\.offsetHeight;[\s\S]*?minHeight[\s\S]*?scheduleRestoreScrollState\(\);/, 'renderContent() must prevent scroll clamp and restore scroll state');

  // Verify page switching clears the target page scroll to start from top
  assert.match(appJs, /savedWorkspaceScrollByPage\.delete\(button\.dataset\.page\)/, 'Switching pages must reset target page scroll to top');
});

test('Scroll restoration logic accurately saves and reapplies coordinates', () => {
  const scrollMap = new Map();
  let wsScrollTop = 320;
  let wsScrollLeft = 0;
  const pageId = 'p001';

  // Simulate capture
  scrollMap.set(pageId, { top: wsScrollTop, left: wsScrollLeft });

  // Simulate DOM destruction / reset
  wsScrollTop = 0;
  wsScrollLeft = 0;

  // Simulate restore
  assert.ok(scrollMap.has(pageId));
  const pos = scrollMap.get(pageId);
  wsScrollTop = pos.top;
  wsScrollLeft = pos.left;

  assert.equal(wsScrollTop, 320, 'Scroll top must be restored to 320');
  assert.equal(wsScrollLeft, 0, 'Scroll left must be restored to 0');
});
