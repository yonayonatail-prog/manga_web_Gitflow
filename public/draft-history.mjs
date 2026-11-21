import { stableJSON } from '../shared/model.mjs';

function cloneEntry({ draft, panelReasons = {}, overallReason = '', pageId = null, selected = null }, coalesceKey = null, now = Date.now()) {
  const clonedDraft = structuredClone(draft);
  const clonedReasons = structuredClone(panelReasons);
  return {
    signature: stableJSON({ draft: clonedDraft, panelReasons: clonedReasons, overallReason }),
    draft: clonedDraft,
    panelReasons: clonedReasons,
    overallReason,
    pageId,
    selected,
    coalesceKey,
    timestamp: now
  };
}

export function createDraftHistory({ maxEntries = 80 } = {}) {
  const limit = Math.max(5, Number(maxEntries) || 80);
  let entries = [];
  let cursor = -1;

  function reset(state) {
    entries = [cloneEntry(state)];
    cursor = 0;
  }

  function push(state, { coalesceKey = null, now = Date.now(), coalesceWindowMs = 700 } = {}) {
    if (cursor < 0 || entries.length === 0) {
      reset(state);
      return false;
    }
    const next = cloneEntry(state, coalesceKey, now);
    const current = entries[cursor];
    if (current && next.signature === current.signature) {
      return false;
    }
    if (cursor < entries.length - 1) {
      entries.splice(cursor + 1);
    }
    if (
      coalesceKey &&
      current &&
      current.coalesceKey === coalesceKey &&
      now - current.timestamp <= coalesceWindowMs &&
      cursor > 0
    ) {
      entries[cursor] = next;
      return true;
    }
    entries.push(next);
    if (entries.length > limit) {
      entries.shift();
    }
    cursor = entries.length - 1;
    return true;
  }

  function canUndo() {
    return cursor > 0;
  }

  function canRedo() {
    return cursor >= 0 && cursor < entries.length - 1;
  }

  function undo() {
    if (!canUndo()) return null;
    cursor -= 1;
    const target = entries[cursor];
    return {
      draft: structuredClone(target.draft),
      panelReasons: structuredClone(target.panelReasons),
      overallReason: target.overallReason,
      pageId: target.pageId,
      selected: target.selected
    };
  }

  function redo() {
    if (!canRedo()) return null;
    cursor += 1;
    const target = entries[cursor];
    return {
      draft: structuredClone(target.draft),
      panelReasons: structuredClone(target.panelReasons),
      overallReason: target.overallReason,
      pageId: target.pageId,
      selected: target.selected
    };
  }

  function status() {
    return {
      canUndo: canUndo(),
      canRedo: canRedo(),
      index: cursor,
      total: entries.length
    };
  }

  return {
    reset,
    push,
    canUndo,
    canRedo,
    undo,
    redo,
    status
  };
}
