import { existsSync } from 'node:fs';
import { mkdir, readdir, rename, rm, unlink } from 'node:fs/promises';
import { join } from 'node:path';

export const APPROVAL_SYNC_SCHEMA = 1;
const APPROVAL_ID_RE = /^[a-zA-Z0-9_-]{1,120}$/;

export function approvalPaths(dataDir) {
  return {
    pending: join(dataDir, 'pending_approval.json'),
    legacyPending: join(dataDir, 'pending_gemma4_approval.json'),
    syncDir: join(dataDir, 'approval-sync'),
  };
}

export function sanitizeApprovalId(raw) {
  const id = String(raw ?? '').trim();
  if (!APPROVAL_ID_RE.test(id)) {
    throw Object.assign(new Error(`approval_id が不正です: ${id}`), { statusCode: 400 });
  }
  return id;
}

export async function readPendingApproval(dataDir, readJSON) {
  const { pending, legacyPending } = approvalPaths(dataDir);
  for (const file of [pending, legacyPending]) {
    const data = await readJSON(file, null);
    if (data && typeof data === 'object' && !Array.isArray(data)) {
      const stagedVersion = String(data.staged_draft_version || data.draft_version || '').trim() || null;
      const approvalId = String(data.approval_id || data.request_id || stagedVersion || '').trim() || null;
      return {
        ...data,
        approval_id: approvalId,
        staged_draft_version: stagedVersion,
      };
    }
  }
  return null;
}

export async function clearPendingApprovalFiles(dataDir) {
  const { pending, legacyPending } = approvalPaths(dataDir);
  await unlink(pending).catch(() => {});
  await unlink(legacyPending).catch(() => {});
}

export function buildPendingApprovalView(pending, workingDraft) {
  if (!pending || !workingDraft) return null;
  const stagedVersion = pending.staged_draft_version || pending.draft_version || null;
  const currentVersion = workingDraft.version || null;
  const editedAfterStage = Boolean(stagedVersion && currentVersion && stagedVersion !== currentVersion);
  return {
    approval_id: pending.approval_id || null,
    request_id: pending.request_id || null,
    trigger: pending.trigger || 'RUN_GEMMA4',
    staged_draft_version: stagedVersion,
    current_draft_version: currentVersion,
    edited_after_stage: editedAfterStage,
    panel_ids: Array.isArray(pending.panel_ids) ? pending.panel_ids : [],
    created_at: pending.created_at || null,
  };
}

export async function listApprovalSyncRecords(dataDir, readJSON) {
  const { syncDir } = approvalPaths(dataDir);
  let names = [];
  try {
    names = await readdir(syncDir);
  } catch (e) {
    if (e.code === 'ENOENT') return [];
    throw e;
  }
  const records = [];
  for (const name of names) {
    if (!name.endsWith('.json')) continue;
    const rec = await readJSON(join(syncDir, name), null);
    if (rec && typeof rec === 'object' && !Array.isArray(rec)) {
      records.push(rec);
    }
  }
  records.sort((a, b) => String(b.updated_at || b.created_at || '').localeCompare(String(a.updated_at || a.created_at || '')));
  return records;
}

export async function readApprovalSyncRecord(dataDir, approvalId, readJSON) {
  const id = sanitizeApprovalId(approvalId);
  const { syncDir } = approvalPaths(dataDir);
  return readJSON(join(syncDir, `${id}.json`), null);
}

export async function writeApprovalSyncRecord(dataDir, record, atomicJSON) {
  const id = sanitizeApprovalId(record.approval_id);
  const { syncDir } = approvalPaths(dataDir);
  await mkdir(syncDir, { recursive: true });
  const file = join(syncDir, `${id}.json`);
  await atomicJSON(file, record);
  return record;
}

export async function deleteApprovalSyncRecord(dataDir, approvalId) {
  const id = sanitizeApprovalId(approvalId);
  const { syncDir } = approvalPaths(dataDir);
  await unlink(join(syncDir, `${id}.json`)).catch(() => {});
}

export function summarizeApprovalSync(records) {
  const committed = records.filter(r => r.phase === 'COMMITTED');
  const pendingItems = committed.filter(r => r.sync_status === 'PENDING');
  const failedItems = committed.filter(r => r.sync_status === 'FAILED');
  return {
    pending_count: pendingItems.length,
    failed_count: failedItems.length,
    items: [...failedItems, ...pendingItems].slice(0, 10).map(r => ({
      approval_id: r.approval_id,
      decision: r.decision,
      sync_status: r.sync_status,
      trigger: r.trigger || null,
      revision_id: r.revision_id || null,
      actor: r.actor || null,
      edited_after_stage: Boolean(r.edited_after_stage),
      sync_attempts: Number(r.sync_attempts || 0),
      last_error: r.last_error || null,
      committed_at: r.committed_at || null,
      updated_at: r.updated_at || null,
    })),
  };
}

export function findMatchingCommittedSync(records, { approvalId = null, expectedVersion = null, headId = null } = {}) {
  const committed = records.filter(r => r.phase === 'COMMITTED');
  if (approvalId) {
    const byId = committed.find(r => r.approval_id === approvalId);
    if (byId) return byId;
  }
  if (expectedVersion) {
    const byVer = committed.find(
      r => r.approved_draft_version === expectedVersion || r.staged_draft_version === expectedVersion
    );
    if (byVer) return byVer;
  }
  if (!approvalId && !expectedVersion && headId) {
    const latest = committed[0];
    if (latest && latest.decision === 'APPROVED' && latest.revision_id === headId) {
      return latest;
    }
  }
  return null;
}

/**
 * Deterministic startup crash recovery for WAL / approval-sync records.
 *
 * Guarantees consistency across EVERY crash boundary:
 * - APPROVED + COMMITTING + head.json != expected_revision_id -> ROLLBACK
 *   (restores master/script.json from oldHead snapshot, strips partial history entry, removes orphan revision dir & WAL)
 * - APPROVED + COMMITTING + head.json == expected_revision_id -> ROLL-FORWARD
 *   (ensures master/history/edits consistency, promotes WAL to COMMITTED/PENDING, removes matched draft & pending_approval)
 * - REJECTED + COMMITTING + archive file missing -> ROLLBACK (removes WAL; draft & pending_approval remain intact)
 * - REJECTED + COMMITTING + archive file exists  -> ROLL-FORWARD (promotes WAL to COMMITTED/PENDING; cleans pending_approval)
 * - COMMITTED + stale working-draft / pending_approval for same approval -> cleans leftover files
 */
export async function recoverApprovalJournal({
  projectDir,
  dataDir,
  masterPath,
  workingDraftPath,
  readJSON,
  atomicJSON,
  hash,
  recordEdits,
}) {
  const records = await listApprovalSyncRecords(dataDir, readJSON);
  const actions = [];

  for (const rec of records) {
    if (rec.phase === 'COMMITTING') {
      if (rec.decision === 'APPROVED') {
        const head = await readJSON(join(dataDir, 'head.json'), null);
        const revId = rec.expected_revision_id;
        if (head && revId && head.id === revId) {
          // Commit point reached -> ROLL-FORWARD
          const revDir = join(dataDir, 'revisions', revId);
          const revMaster = await readJSON(join(revDir, 'master.json'), null);
          if (revMaster) {
            const currentMaster = await readJSON(masterPath, null);
            if (!currentMaster || hash(currentMaster) !== hash(revMaster)) {
              await atomicJSON(masterPath, revMaster);
            }
          }
          const history = await readJSON(join(dataDir, 'history.json'), []);
          if (!history.some(h => h?.id === revId)) {
            await atomicJSON(join(dataDir, 'history.json'), [head, ...history]);
          }
          const editsMarker = join(revDir, 'edits_recorded.json');
          if (recordEdits && revMaster && Array.isArray(rec.edits) && rec.edits.length > 0 && !existsSync(editsMarker)) {
            const oldHead = history.find(h => h?.id === rec.old_head_id) ?? null;
            await recordEdits(head, rec.edits, revMaster, oldHead);
            await atomicJSON(editsMarker, { recorded_at: new Date().toISOString(), revision_id: revId });
          }
          const promoted = {
            ...rec,
            phase: 'COMMITTED',
            sync_status: 'PENDING',
            revision_id: revId,
            committed_at: rec.committed_at || head.created_at || new Date().toISOString(),
            updated_at: new Date().toISOString(),
          };
          await writeApprovalSyncRecord(dataDir, promoted, atomicJSON);

          const draft = await readJSON(workingDraftPath, null);
          if (draft && draft.version === rec.approved_draft_version) {
            await unlink(workingDraftPath).catch(() => {});
          }
          const pending = await readPendingApproval(dataDir, readJSON);
          if (pending && (pending.approval_id === rec.approval_id || pending.staged_draft_version === rec.staged_draft_version)) {
            await clearPendingApprovalFiles(dataDir);
          }
          actions.push({ approval_id: rec.approval_id, action: 'roll_forward_approved', revision_id: revId });
        } else {
          // Commit point NOT reached -> FULL ROLLBACK of any partial pre-HEAD writes
          if (rec.old_head_id) {
            const oldMaster = await readJSON(join(dataDir, 'revisions', rec.old_head_id, 'master.json'), null);
            const currentMaster = await readJSON(masterPath, null);
            if (oldMaster && (!currentMaster || hash(currentMaster) !== rec.old_source_hash)) {
              await atomicJSON(masterPath, oldMaster);
            }
          }
          if (revId) {
            const history = await readJSON(join(dataDir, 'history.json'), []);
            const cleaned = history.filter(h => h?.id !== revId);
            if (cleaned.length !== history.length) {
              await atomicJSON(join(dataDir, 'history.json'), cleaned);
            }
            await rm(join(dataDir, 'revisions', revId), { recursive: true, force: true }).catch(() => {});
          }
          await deleteApprovalSyncRecord(dataDir, rec.approval_id);
          actions.push({ approval_id: rec.approval_id, action: 'rollback_uncommitted_approve', expected_revision_id: revId });
        }
      } else if (rec.decision === 'REJECTED') {
        const archiveAbs = rec.expected_archive_path ? join(projectDir, rec.expected_archive_path) : null;
        if (archiveAbs && existsSync(archiveAbs)) {
          // Archive rename succeeded -> ROLL-FORWARD
          const promoted = {
            ...rec,
            phase: 'COMMITTED',
            sync_status: 'PENDING',
            archive: rec.expected_archive_path,
            committed_at: rec.committed_at || new Date().toISOString(),
            updated_at: new Date().toISOString(),
          };
          await writeApprovalSyncRecord(dataDir, promoted, atomicJSON);
          const draft = await readJSON(workingDraftPath, null);
          if (draft && draft.version === rec.approved_draft_version) {
            await unlink(workingDraftPath).catch(() => {});
          }
          const pending = await readPendingApproval(dataDir, readJSON);
          if (pending && (pending.approval_id === rec.approval_id || pending.staged_draft_version === rec.staged_draft_version)) {
            await clearPendingApprovalFiles(dataDir);
          }
          actions.push({ approval_id: rec.approval_id, action: 'roll_forward_rejected', archive: rec.expected_archive_path });
        } else {
          // Archive rename did NOT occur -> ROLLBACK WAL only
          await deleteApprovalSyncRecord(dataDir, rec.approval_id);
          actions.push({ approval_id: rec.approval_id, action: 'rollback_uncommitted_reject' });
        }
      }
    } else if (rec.phase === 'COMMITTED') {
      // Cleanup recovery if crash happened after WAL promotion and before deleting draft / pending_approval
      let cleaned = false;
      const draft = await readJSON(workingDraftPath, null);
      if (draft && draft.version === rec.approved_draft_version) {
        if (rec.decision === 'REJECTED' && rec.expected_archive_path) {
          const archiveAbs = join(projectDir, rec.expected_archive_path);
          if (!existsSync(archiveAbs)) {
            await mkdir(join(dataDir, 'working-drafts'), { recursive: true });
            await rename(workingDraftPath, archiveAbs).catch(() => {});
          } else {
            await unlink(workingDraftPath).catch(() => {});
          }
        } else {
          await unlink(workingDraftPath).catch(() => {});
        }
        cleaned = true;
      }
      const pending = await readPendingApproval(dataDir, readJSON);
      if (pending && (pending.approval_id === rec.approval_id || pending.staged_draft_version === rec.staged_draft_version)) {
        await clearPendingApprovalFiles(dataDir);
        cleaned = true;
      }
      if (cleaned) {
        actions.push({ approval_id: rec.approval_id, action: 'cleanup_post_commit_files' });
      }
    }
  }

  return actions;
}
