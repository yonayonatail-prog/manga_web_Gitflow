import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm, mkdir, writeFile, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function computeBundleSha256(filesDict) {
  const hasher = createHash('sha256');
  for (const filename of Object.keys(filesDict).sort()) {
    const fileSha = createHash('sha256').update(filesDict[filename]).digest('hex');
    hasher.update(`${filename}:${fileSha}\n`);
  }
  return hasher.digest('hex');
}

test('Blender ⇄ Builder API: 3D Pose Pipeline Phase 1 Acceptance Tests', { timeout: 45000 }, async () => {
  const project = await mkdtemp(join(tmpdir(), 'manga-pose-test-'));
  const port = 19000 + Math.floor(Math.random() * 5000);
  const base = `http://127.0.0.1:${port}`;

  const child = spawn(process.execPath, ['server/index.mjs'], {
    env: { ...process.env, PORT: String(port), MANGA_PROJECT_DIR: project },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe']
  });

  let output = '', error = '';
  child.stdout.on('data', b => output += b);
  child.stderr.on('data', b => error += b);

  async function postJson(path, data) {
    const res = await fetch(base + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    const json = await res.json().catch(() => null);
    return { status: res.status, ok: res.ok, body: json };
  }

  async function getJson(path) {
    const res = await fetch(base + path);
    const json = await res.json().catch(() => null);
    return { status: res.status, ok: res.ok, body: json };
  }

  async function waitForIdle(maxMs = 12000) {
    const start = Date.now();
    while (Date.now() - start < maxMs) {
      const stateRes = await getJson('/api/state');
      if (stateRes.ok && !stateRes.body.job?.running) return stateRes.body;
      await pause(100);
    }
    throw new Error('Server did not become idle in time');
  }

  try {
    for (let i = 0; i < 150 && !output.includes('Studio:'); i++) {
      if (child.exitCode !== null) throw new Error(error || output);
      await pause(100);
    }
    assert.ok(output.includes('Studio:'), 'Server failed to start');

    // 初期状態の取得
    const stateRes = await getJson('/api/state');
    assert.equal(stateRes.ok, true);
    const currentRev = stateRes.body.head.number;
    const initialRevHash = stateRes.body.head.id;

    // 対象コマ: 最初のページの最初のコマ
    const targetPanelId = stateRes.body.master.pages[0].panels[0].id;

    const stagingDir = join(project, 'master/poses/staging');
    await mkdir(stagingDir, { recursive: true });

    // キャラIDを正本から取得 (例: yui, ren または mio, emi)
    const masterCharIds = stateRes.body.master.characters.map(c => c.id);
    const char1 = masterCharIds[0] || 'mio';
    const char2 = masterCharIds[1] || 'emi';

    // 素材モックの作成 (2キャラ分)
    const mockFiles = {
      [`p_${char1}_pose.png`]: Buffer.from(`FAKE_PNG_${char1}_POSE`),
      [`p_${char1}_keypoints.json`]: Buffer.from(JSON.stringify({ keypoints: [1, 2, 3] })),
      [`p_${char1}_mask.png`]: Buffer.from(`FAKE_PNG_${char1}_MASK`),
      [`p_${char2}_pose.png`]: Buffer.from(`FAKE_PNG_${char2}_POSE`),
      [`p_${char2}_keypoints.json`]: Buffer.from(JSON.stringify({ keypoints: [4, 5, 6] })),
      [`p_${char2}_mask.png`]: Buffer.from(`FAKE_PNG_${char2}_MASK`)
    };

    for (const [fname, buf] of Object.entries(mockFiles)) {
      await writeFile(join(stagingDir, fname), buf);
    }

    const bundleSha256 = computeBundleSha256(mockFiles);

    const commitId1 = 'cmt_test_001';
    const validPayload = {
      commit_id: commitId1,
      panel_id: targetPanelId,
      source_revision: currentRev,
      shot_id: 'shot_test_01',
      characters: [
        {
          character_id: char1,
          assets: {
            pose: `p_${char1}_pose.png`,
            keypoints: `p_${char1}_keypoints.json`,
            mask: `p_${char1}_mask.png`
          }
        },
        {
          character_id: char2,
          assets: {
            pose: `p_${char2}_pose.png`,
            keypoints: `p_${char2}_keypoints.json`,
            mask: `p_${char2}_mask.png`
          }
        }
      ],
      bundle_sha256: bundleSha256
    };

    // --- 検収項目 1: 2キャラ同時登録 (201 Created) ---
    const commitRes = await postJson('/api/poses/commit', validPayload);
    assert.equal(commitRes.status, 201, `Expected 201, got ${commitRes.status}: ${JSON.stringify(commitRes.body)}`);
    assert.equal(commitRes.body.status, 'created');
    assert.equal(commitRes.body.commit_id, commitId1);
    assert.equal(commitRes.body.panel_id, targetPanelId);
    assert.equal(commitRes.body.bundle_sha256, bundleSha256);

    // バックグラウンドのMockジョブ完了を待機
    await waitForIdle();

    // 正本と永続素材の確認
    const afterCommitState = await getJson('/api/state');
    assert.equal(afterCommitState.body.head.number, currentRev + 1);

    const updatedPanel = afterCommitState.body.master.pages[0].panels[0];
    assert.equal(updatedPanel.pose_control?.mode, 'blender');
    assert.equal(updatedPanel.pose_control?.commit_id, commitId1);
    assert.equal(updatedPanel.pose_control?.bundle_sha256, bundleSha256);

    // 2キャラともレイヤーに登録されていること
    const char1Layer = updatedPanel.layers.find(l => l.character_id === char1);
    const char2Layer = updatedPanel.layers.find(l => l.character_id === char2);
    assert.ok(char1Layer, `${char1} layer should exist`);
    assert.ok(char2Layer, `${char2} layer should exist`);
    assert.ok(char1Layer.pose_assets.pose.includes(`p_${char1}_pose.png`));
    assert.ok(char2Layer.pose_assets.pose.includes(`p_${char2}_pose.png`));

    // 永続領域に移動したことの確認
    const permDir = join(project, 'master/poses', targetPanelId);
    const char1PoseContent = await readFile(join(permDir, `p_${char1}_pose.png`), 'utf8');
    assert.equal(char1PoseContent, `FAKE_PNG_${char1}_POSE`);

    // --- 検収項目 2: 冪等性・再送の安全な受理 (200 OK) ---
    // 正本リビジョンが進んだ後でも、同一commit_id・同一素材の再送は 200 OK で重複コミットされない
    const replayRes = await postJson('/api/poses/commit', validPayload);
    assert.equal(replayRes.status, 200, `Expected 200 on replay, got ${replayRes.status}`);
    assert.equal(replayRes.body.status, 'ok');

    const afterReplayState = await getJson('/api/state');
    assert.equal(afterReplayState.body.head.number, currentRev + 1);

    // --- 検収項目 3: 同一commit_idで内容変更の不正 (409 Conflict) ---
    const alteredPayload = {
      ...validPayload,
      bundle_sha256: 'a'.repeat(64)
    };
    const alteredRes = await postJson('/api/poses/commit', alteredPayload);
    assert.equal(alteredRes.status, 409, `Expected 409 Conflict on altered commit_id, got ${alteredRes.status}`);

    // --- 検収項目 4: リビジョン不一致での新規登録 (409 Conflict) ---
    const invalidRevPayload = {
      ...validPayload,
      commit_id: 'cmt_test_stale',
      source_revision: 9999
    };
    const staleRes = await postJson('/api/poses/commit', invalidRevPayload);
    assert.equal(staleRes.status, 409, `Expected 409 Conflict on revision mismatch, got ${staleRes.status}`);

    // --- 検収項目 5: 競合する再編集 (expected_pose_commit_id 不一致で 409 Conflict) ---
    const conflictMockFiles = {
      'p_diff_pose.png': Buffer.from('DIFFERENT_POSE'),
      'p_diff_kp.json': Buffer.from('{}'),
      'p_diff_mask.png': Buffer.from('MASK')
    };
    for (const [fname, buf] of Object.entries(conflictMockFiles)) {
      await writeFile(join(stagingDir, fname), buf);
    }
    const conflictHash = computeBundleSha256(conflictMockFiles);
    const conflictPayload = {
      commit_id: 'cmt_test_conflict',
      expected_pose_commit_id: 'wrong_previous_commit_id',
      panel_id: targetPanelId,
      source_revision: afterCommitState.body.head.number,
      characters: [
        {
          character_id: char1,
          assets: { pose: 'p_diff_pose.png', keypoints: 'p_diff_kp.json', mask: 'p_diff_mask.png' }
        }
      ],
      bundle_sha256: conflictHash
    };
    const conflictRes = await postJson('/api/poses/commit', conflictPayload);
    assert.equal(conflictRes.status, 409, `Expected 409 Conflict on expected_pose_commit_id mismatch, got ${conflictRes.status}`);

    // --- 検収項目 6: 正当な再編集 (expected_pose_commit_id 一致で 201 Created) ---
    const validEditPayload = {
      commit_id: 'cmt_test_002',
      expected_pose_commit_id: commitId1,
      panel_id: targetPanelId,
      source_revision: afterCommitState.body.head.number,
      characters: [
        {
          character_id: char1,
          assets: { pose: 'p_diff_pose.png', keypoints: 'p_diff_kp.json', mask: 'p_diff_mask.png' }
        }
      ],
      bundle_sha256: conflictHash
    };
    const validEditRes = await postJson('/api/poses/commit', validEditPayload);
    assert.equal(validEditRes.status, 201, `Expected 201 on valid edit, got ${validEditRes.status}: ${JSON.stringify(validEditRes.body)}`);
    await waitForIdle();
    const stateAfterEdit = await getJson('/api/state');
    assert.equal(stateAfterEdit.body.head.number, currentRev + 2);
    const reUpdatedPanel = stateAfterEdit.body.master.pages[0].panels[0];
    assert.equal(reUpdatedPanel.pose_control?.commit_id, 'cmt_test_002');

    // --- 検収項目 7: 途中失敗耐性 (400 Bad Request, 正本不変) ---
    const incompletePayload = {
      commit_id: 'cmt_test_003',
      expected_pose_commit_id: 'cmt_test_002',
      panel_id: targetPanelId,
      source_revision: stateAfterEdit.body.head.number,
      characters: [
        {
          character_id: char1,
          assets: {
            pose: 'non_existent_file.png',
            keypoints: 'p_diff_kp.json',
            mask: 'p_diff_mask.png'
          }
        }
      ],
      bundle_sha256: conflictHash
    };
    const incompleteRes = await postJson('/api/poses/commit', incompletePayload);
    assert.equal(incompleteRes.status, 400, 'Missing staging file should result in 400');

    // 正本が一切変化していないこと
    const stateAfterFail = await getJson('/api/state');
    assert.equal(stateAfterFail.body.head.number, stateAfterEdit.body.head.number);

    // --- 検収項目 8: 後方互換性 ---
    // ポーズなしの通常コマの挙動が影響を受けていないこと
    const normalPanel = stateAfterFail.body.master.pages[0].panels[1];
    assert.equal(normalPanel.pose_control, undefined);
  } finally {
    child.kill();
    await new Promise(resolve => {
      if (child.exitCode !== null) resolve();
      else child.once('exit', resolve);
    });
    await rm(project, { recursive: true, force: true });
  }
});
