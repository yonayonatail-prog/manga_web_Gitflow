#!/usr/bin/env node
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  extractKnowledgeCandidates,
  formatKnowledgeDraftYAML,
  loadExistingKnowledge
} from '../shared/knowledge-extractor.mjs';

function parseArgs(argv) {
  const opts = { before: null, after: null, skillsDir: 'manga-skills', output: null, json: false, verifyLog: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--before') opts.before = argv[++i];
    else if (a === '--after') opts.after = argv[++i];
    else if (a === '--skills-dir') opts.skillsDir = argv[++i];
    else if (a === '--output') opts.output = argv[++i];
    else if (a === '--json') opts.json = true;
    else if (a === '--verify-log') opts.verifyLog = true;
    else if (a === '--help' || a === '-h') opts.help = true;
    else throw new Error(`Unknown argument: ${a}`);
  }
  return opts;
}

export function formatVerificationLog(result) {
  const s = result.summary;
  const lines = [
    `[知見抽出検証ログ]`,
    `抽出件数: ${s.extracted_count} (emotion=${s.by_category.emotion}, exposition=${s.by_category.exposition}, composition=${s.by_category.composition}, backend=${s.by_category.backend})`,
    `意図の出典: human_explicit=${s.intent_sources.human_explicit_count}件, inferred_only=${s.intent_sources.inferred_only_count}件`,
    `重複候補: ${s.duplicate_candidate_count}件 (高リスク=${s.high_duplicate_risk_count}件)`,
    `未分類件数: ${s.unclassified_count}件`,
    `px実測可能件数: ${s.px_measurable_count}件 / ${s.extracted_count}件`
  ];
  for (const c of result.candidates) {
    const ev = c.evidence?.[0];
    const humanPresent = c.intent_sources.human_explicit.present;
    let diffText = '';
    if (ev?.dialogue_id) {
      const bText = ev?.before?.text ?? null;
      const aText = ev?.after?.text ?? null;
      const bRatio = ev?.before?.balloon_ratio;
      const aRatio = ev?.after?.balloon_ratio;
      const bPx = ev?.before?.balloon_px;
      const aPx = ev?.after?.balloon_px;
      diffText = `text:${JSON.stringify(bText)}->${JSON.stringify(aText)}` +
        (bRatio && aRatio ? ` ratio:(${bRatio.x},${bRatio.y},${bRatio.w}x${bRatio.h})->(${aRatio.x},${aRatio.y},${aRatio.w}x${aRatio.h})` : '') +
        (bPx && aPx ? ` px:(${bPx.w}x${bPx.h})->(${aPx.w}x${aPx.h})` : '');
    } else {
      const fields = c.intent_sources.inferred_from_diff.diff_fields ?? [];
      const bVals = Array.isArray(ev?.before) ? ev.before.map(x => `${x.field}:${JSON.stringify(x.value)}`).join(',') : '';
      const aVals = Array.isArray(ev?.after) ? ev.after.map(x => `${x.field}:${JSON.stringify(x.value)}`).join(',') : '';
      diffText = `fields:[${fields.join(',')}] (${bVals})->(${aVals})`;
    }
    lines.push(
      `- [${c.provisional_category ?? 'unclassified'}] ${c.id} | 出典=${humanPresent ? 'human_explicit' : 'inferred_only'} | 差分=${diffText} | 重複判定=${c.dedup_recommendation.status}(${c.similar_candidates.length}件)`
    );
  }
  return lines.join('\n');
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help || !opts.before || !opts.after) {
    console.log('Usage: node scripts/extract_knowledge.mjs --before <initial.json> --after <completed.json> [--skills-dir manga-skills] [--output draft.yaml] [--json] [--verify-log]');
    process.exit(opts.help ? 0 : 1);
  }
  const beforeMaster = JSON.parse(await readFile(resolve(opts.before), 'utf8'));
  const afterMaster = JSON.parse(await readFile(resolve(opts.after), 'utf8'));
  const existingKnowledge = await loadExistingKnowledge(opts.skillsDir ? resolve(opts.skillsDir) : null);
  const result = extractKnowledgeCandidates(beforeMaster, afterMaster, { existingKnowledge });
  const body = opts.json ? JSON.stringify(result, null, 2) + '\n' : formatKnowledgeDraftYAML(result);

  if (opts.output) {
    const outPath = resolve(opts.output);
    await mkdir(dirname(outPath), { recursive: true });
    await writeFile(outPath, body, 'utf8');
  } else {
    process.stdout.write(body);
  }
  if (opts.verifyLog) {
    console.error(formatVerificationLog(result));
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(err => {
    console.error(err.message);
    process.exitCode = 1;
  });
}
