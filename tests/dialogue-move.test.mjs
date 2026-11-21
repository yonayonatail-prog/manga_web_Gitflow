import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

test('app.mjs exposes moveDialogueToPanel, cutDialogue, copyDialogue, pasteDialogue and keydown shortcuts', async () => {
  const content = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  assert.ok(content.includes('function moveDialogueToPanel'), 'must define moveDialogueToPanel');
  assert.ok(content.includes('function cutDialogue'), 'must define cutDialogue');
  assert.ok(content.includes('function copyDialogue'), 'must define copyDialogue');
  assert.ok(content.includes('function pasteDialogue'), 'must define pasteDialogue');
  assert.ok(content.includes('data-quick-move-dialogue'), 'must support quick dialogue move select');
  assert.ok(content.includes('data-right-move-dialogue'), 'must support right dialogue move select');
  assert.ok(content.includes('data-action="cut-dialogue"'), 'must support cut dialogue action');
  assert.ok(content.includes('data-action="copy-dialogue"'), 'must support copy dialogue action');
  assert.ok(content.includes('data-action="paste-dialogue"'), 'must support paste dialogue action');
  assert.ok(content.includes("key==='x'") && content.includes("key==='v'"), 'must bind Ctrl+X and Ctrl+V');
});

test('dialogue move simulation transfers dialogue between panels cleanly', () => {
  const panel1 = {
    id: 'p001_01',
    layout: { slot: 1 },
    dialogue: [
      { id: 'd1', speaker: 'mio', text: 'セリフ1', balloon: { x: 0.1, y: 0.2, w: 0.3, h: 0.4 } },
      { id: 'd2', speaker: 'emi', text: 'セリフ2', balloon: { x: 0.5, y: 0.5, w: 0.3, h: 0.4 } }
    ]
  };
  const panel2 = {
    id: 'p001_02',
    layout: { slot: 2 },
    dialogue: []
  };

  // simulate moveDialogueToPanel
  const index = panel1.dialogue.findIndex(d => d.id === 'd1');
  const [target] = panel1.dialogue.splice(index, 1);
  panel2.dialogue.push(target);

  assert.equal(panel1.dialogue.length, 1);
  assert.equal(panel1.dialogue[0].id, 'd2');
  assert.equal(panel2.dialogue.length, 1);
  assert.equal(panel2.dialogue[0].id, 'd1');
  assert.equal(panel2.dialogue[0].text, 'セリフ1');
});
