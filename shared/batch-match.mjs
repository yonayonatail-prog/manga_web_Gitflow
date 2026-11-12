const SUPPORTED_EXTS = new Set(['.jpg', '.jpeg', '.png', '.webp', '.gif']);

export function extractEpisodeNumber(text) {
  if (typeof text !== 'string') return null;
  const match = text.match(/第\s*0*(\d+)\s*話|(?:^|[^a-z0-9])ep(?:isode)?[\s_-]*0*(\d+)(?=[^a-z0-9]|$)/i);
  return match ? Number(match[1] ?? match[2]) : null;
}

function isDerivativeBase(lowerBase) {
  return (
    lowerBase.includes('_clean_bg') ||
    lowerBase.includes('_manual_mask') ||
    lowerBase.includes('_sam_') ||
    lowerBase.includes('_mask') ||
    lowerBase.startsWith('debug_')
  );
}

function stripDuplicateSuffix(stem) {
  return stem.replace(/(?:\s*\(\d+\)|-\d*|_copy\d*)+$/i, '');
}

function resolveCandidate(lowerBase, panelMap, draftEpisode) {
  // Priority: 0 = exact panel ID (or canonical matching episode prefix),
  //           1 = unprefixed panel ID, 2 = canonical epNN_ when draft episode is unknown, 3 = duplicate-suffix fallback
  if (panelMap.has(lowerBase)) {
    const priority = draftEpisode !== null ? 1 : 0;
    return { panel: panelMap.get(lowerBase), episodeNumber: null, priority, canonicalBase: lowerBase };
  }
  const epMatch = lowerBase.match(/^ep(?:isode)?[\s_-]*0*(\d+)[\s_-]+(.+)$/i);
  if (epMatch) {
    const epNum = Number(epMatch[1]);
    const rest = epMatch[2];
    const prefix = lowerBase.slice(0, lowerBase.length - rest.length);
    if (panelMap.has(rest)) {
      const priority = draftEpisode !== null && epNum === draftEpisode ? 0 : 2;
      return { panel: panelMap.get(rest), episodeNumber: epNum, priority, canonicalBase: lowerBase };
    }
    const strippedRest = stripDuplicateSuffix(rest);
    if (strippedRest !== rest && panelMap.has(strippedRest)) {
      return {
        panel: panelMap.get(strippedRest),
        episodeNumber: epNum,
        priority: 3,
        canonicalBase: `${prefix}${strippedRest}`
      };
    }
    return { panel: null, episodeNumber: epNum, priority: null, canonicalBase: lowerBase };
  }

  const stripped = stripDuplicateSuffix(lowerBase);
  if (stripped !== lowerBase && panelMap.has(stripped)) {
    return { panel: panelMap.get(stripped), episodeNumber: null, priority: 3, canonicalBase: stripped };
  }
  return { panel: null, episodeNumber: null, priority: null, canonicalBase: lowerBase };
}

function safePngAssetName(stem) {
  const cleaned = stem.replace(/[^a-z0-9_.-]/gi, '_').replace(/\.{2,}/g, '_').replace(/^[.-]+/, '');
  return `${cleaned || 'panel'}.png`;
}

function pickCandidate(selectedByPanel, item) {
  const current = selectedByPanel.get(item.panel.id);
  if (!current || item.priority < current.priority) {
    selectedByPanel.set(item.panel.id, {
      file: item.file,
      base: item.base,
      ext: item.ext,
      panel: item.panel,
      priority: item.priority,
      targetName: safePngAssetName(item.canonicalBase)
    });
  }
}

export function planBatchAssetMatches(fileList, master) {
  const files = Array.from(fileList ?? []);
  const panelMap = new Map();
  for (const page of master?.pages ?? []) {
    for (const panel of page.panels ?? []) {
      panelMap.set(panel.id.toLowerCase(), panel);
    }
  }
  const draftEpisode = extractEpisodeNumber(master?.subtitle);
  const selectedByPanel = new Map();
  const skippedDerivatives = [];
  const wrongEpisode = [];
  const unmatched = [];
  const unknownDraftEpCandidates = [];

  for (const file of files) {
    const name = file?.name ?? '';
    const dot = name.lastIndexOf('.');
    if (dot === -1) continue;
    const ext = name.slice(dot).toLowerCase();
    if (!SUPPORTED_EXTS.has(ext)) continue;
    const base = name.slice(0, dot);
    const lowerBase = base.toLowerCase();
    if (isDerivativeBase(lowerBase)) {
      skippedDerivatives.push(name);
      continue;
    }
    const resolved = resolveCandidate(lowerBase, panelMap, draftEpisode);
    if (!resolved.panel) {
      unmatched.push(name);
      continue;
    }
    if (resolved.episodeNumber !== null && draftEpisode !== null && resolved.episodeNumber !== draftEpisode) {
      wrongEpisode.push({ file, name, episodeNumber: resolved.episodeNumber });
      continue;
    }
    const item = { file, base, ext, ...resolved };
    if (resolved.episodeNumber !== null && draftEpisode === null) {
      unknownDraftEpCandidates.push(item);
      continue;
    }
    pickCandidate(selectedByPanel, item);
  }

  if (unknownDraftEpCandidates.length) {
    const episodes = new Set(unknownDraftEpCandidates.map(item => item.episodeNumber));
    if (episodes.size === 1) {
      for (const item of unknownDraftEpCandidates) pickCandidate(selectedByPanel, item);
    } else {
      for (const item of unknownDraftEpCandidates) {
        wrongEpisode.push({ file: item.file, name: item.file?.name ?? '', episodeNumber: item.episodeNumber });
      }
    }
  }

  const matches = Array.from(selectedByPanel.values());
  let errorMessage = null;
  if (!matches.length) {
    if (wrongEpisode.length) {
      const eps = [...new Set(wrongEpisode.map(item => item.episodeNumber))].sort((a, b) => a - b);
      if (draftEpisode !== null) {
        errorMessage = `選択された画像は第${eps.join('・')}話（ep${String(eps[0]).padStart(2, '0')}_）用ですが、現在開いている台本は「${master.subtitle}」です。第${draftEpisode}話用の画像または対応する台本パックを選んでください。`;
      } else {
        errorMessage = `複数の話数（第${eps.join('・')}話）の画像が混在しているため自動判定できませんでした。取り込みたい話数の画像だけを選択してください。`;
      }
    } else {
      errorMessage = 'マッチするコマIDの画像が見つかりませんでした（例: p001_01.jpg / ep01_p001_01.jpg）';
    }
  }

  return { matches, skippedDerivatives, wrongEpisode, unmatched, errorMessage };
}
