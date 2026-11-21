import { stableJSON, validateMaster } from './model.mjs';

export const WORKING_DRAFT_SCHEMA = 1;
export const sameDraftBase = (a, b) => Boolean(a && b
  && a.base_revision === b.base_revision && a.base_source_hash === b.base_source_hash);

export function draftSignature({ master, panel_reasons, overall_reason }) {
  return stableJSON({ master, panel_reasons, overall_reason });
}

export function validateWorkingDraft(input) {
  if (!input || typeof input !== 'object'
    || !/^[a-f0-9]{12}$/.test(input.base_revision ?? '')
    || !/^[a-f0-9]{64}$/.test(input.base_source_hash ?? '')
    || typeof input.overall_reason !== 'string'
    || !input.panel_reasons || typeof input.panel_reasons !== 'object' || Array.isArray(input.panel_reasons)) {
    throw new Error('作業保存の形式が不正です');
  }
  validateMaster(input.master);
  for (const reason of Object.values(input.panel_reasons)) {
    if (!reason || typeof reason.text !== 'string' || !['manual', 'voice_transcription', 'mixed', 'none'].includes(reason.source)) {
      throw new Error('理由メモの形式が不正です');
    }
  }
}
