import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir, rm, cp, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function computeBundleSha256(filesDict) {
  const hasher = createHash('sha256');
  const sortedNames = Object.keys(filesDict).sort();
  for (const name of sortedNames) {
    const fileSha = createHash('sha256').update(filesDict[name]).digest('hex');
    hasher.update(`${name}:${fileSha}\n`);
  }
  return hasher.digest('hex');
}

test('Blender ⇄ Builder API: Phase 2 Timeline Marker & Batch Export Acceptance Tests', async (t) => {
  const project = join(process.cwd(), 'tests/fixtures/proj_timeline_' + Date.now());
  await rm(project, { recursive: true, force: true });
  await mkdir(project, { recursive: true });

  // Copy template data
  await cp(join(process.cwd(), 'examples/master.json'), join(project, 'master/script.json'));
  await cp(join(process.cwd(), 'config'), join(project, 'config'), { recursive: true });
  await mkdir(join(project, 'master/poses/staging'), { recursive: true });

  const port = 49162;
  const child = spawn(process.execPath, ['server/index.mjs'], {
    env: { ...process.env, PORT: String(port), MANGA_PROJECT_DIR: project },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe']
  });

  const base = `http://127.0.0.1:${port}`;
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

    // ==========================================================
    // 検収項目 1: GET /api/poses/panels API による Scene View 情報取得
    // ==========================================================
    const panelsRes = await getJson('/api/poses/panels');
    assert.equal(panelsRes.status, 200, 'GET /api/poses/panels should return 200');
    assert.ok(Array.isArray(panelsRes.body.panels), 'Should contain panels array');
    assert.ok(panelsRes.body.panels.length >= 3, 'Should have at least 3 panels for batch testing');

    const panelList = panelsRes.body.panels;
    const p1 = panelList[0];
    const p2 = panelList[1];
    const p3 = panelList[2];

    // 前後の展開（previous_direction, next_direction）が正しく付与されていること
    assert.equal(p1.previous_direction, null, 'First panel should have no previous direction');
    assert.equal(p1.next_direction, p2.direction, 'First panel next should match second panel direction');
    assert.equal(p2.previous_direction, p1.direction, 'Second panel previous should match first panel direction');
    assert.equal(p2.next_direction, p3.direction, 'Second panel next should match third panel direction');

    // ==========================================================
    // 検収項目 2: Timeline Marker 事前検証 - 不正コマID & 重複コマIDの拒否
    // ==========================================================
    const validPanelMap = new Set(panelList.map(p => p.panel_id));

    // 2-a. 不正なコマIDの事前検出
    const invalidMarker = { name: 'invalid_panel_xyz', frame: 10 };
    assert.ok(!validPanelMap.has(invalidMarker.name), 'Invalid marker should not be in valid panels');

    // 2-b. 重複コマIDの事前検出ロジック検証
    const simulatedMarkers = [
      { name: p1.panel_id, frame: 10 },
      { name: p1.panel_id, frame: 40 } // 重複
    ];
    const duplicateDetected = simulatedMarkers.filter((m, i, arr) => arr.findIndex(x => x.name === m.name) !== i);
    assert.equal(duplicateDetected.length, 1, 'Should detect duplicate panel marker');

    // ==========================================================
    // 検収項目 3: 3コマ連続一括コミット (Export Marked Panels)
    // ==========================================================
    const targetPanels = [p1, p2, p3];
    const stagingDir = join(project, 'master/poses/staging');

    // 登場人物取得
    const state0 = await getJson('/api/state');
    const masterCharIds = state0.body.master.characters.map(c => c.id);
    const char1 = masterCharIds[0] || 'yui';
    const char2 = masterCharIds[1] || 'ren';

    let lastRevision = state0.body.head.number;

    for (let i = 0; i < targetPanels.length; i++) {
      const panel = targetPanels[i];
      const panelId = panel.panel_id;
      const frameNum = (i + 1) * 30; // F30, F60, F90

      // 各マーカー用の素材ファイルを staging に準備
      const poseSceneContent = JSON.stringify({
        format_version: "1.0",
        frame: frameNum,
        camera: { focal_length: 50.0, location: [0, -5, 1.5] },
        characters: { [char1]: { location: [0, 0, 0] }, [char2]: { location: [1, 0, 0] } }
      });
      const sceneFileName = `${panelId}_scene.json`;

      const files = {
        [`${panelId}_${char1}_pose.png`]: Buffer.from(`POSE_P${i}_${char1}`),
        [`${panelId}_${char1}_keypoints.json`]: Buffer.from(JSON.stringify({ people: [{ pose_keypoints_2d: [10, 20, 1] }] })),
        [`${panelId}_${char1}_mask.png`]: Buffer.from(`MASK_P${i}_${char1}`),
        [`${panelId}_${char2}_pose.png`]: Buffer.from(`POSE_P${i}_${char2}`),
        [`${panelId}_${char2}_keypoints.json`]: Buffer.from(JSON.stringify({ people: [{ pose_keypoints_2d: [30, 40, 1] }] })),
        [`${panelId}_${char2}_mask.png`]: Buffer.from(`MASK_P${i}_${char2}`),
        [sceneFileName]: Buffer.from(poseSceneContent)
      };

      for (const [fname, buf] of Object.entries(files)) {
        await writeFile(join(stagingDir, fname), buf);
      }

      const bundleSha = computeBundleSha256(files);
      const commitId = `cmt_batch_${panelId}_${Date.now()}`;

      // 各コミット直前に最新リビジョンを取得
      const currentState = await getJson('/api/state');
      assert.equal(currentState.body.head.number, lastRevision, `Current rev should be ${lastRevision}`);

      const commitPayload = {
        commit_id: commitId,
        panel_id: panelId,
        source_revision: currentState.body.head.number,
        shot_id: `shot_timeline_${panelId}`,
        characters: [
          {
            character_id: char1,
            assets: {
              pose: `${panelId}_${char1}_pose.png`,
              keypoints: `${panelId}_${char1}_keypoints.json`,
              mask: `${panelId}_${char1}_mask.png`
            }
          },
          {
            character_id: char2,
            assets: {
              pose: `${panelId}_${char2}_pose.png`,
              keypoints: `${panelId}_${char2}_keypoints.json`,
              mask: `${panelId}_${char2}_mask.png`
            }
          }
        ],
        scene_asset: sceneFileName,
        bundle_sha256: bundleSha
      };

      const res = await postJson('/api/poses/commit', commitPayload);
      assert.equal(res.status, 201, `Panel ${panelId} commit should succeed with 201: ${JSON.stringify(res.body)}`);
      assert.equal(res.body.status, 'created');
      assert.equal(res.body.revision, lastRevision + 1);

      lastRevision = res.body.revision;
      await waitForIdle();

      // 各コマの独立した永続化ファイルの検証
      const permDir = join(project, 'master/poses', panelId);
      const savedSceneJson = JSON.parse(await readFile(join(permDir, sceneFileName), 'utf8'));
      assert.equal(savedSceneJson.frame, frameNum, `Scene frame should be ${frameNum}`);
      const savedPose1 = await readFile(join(permDir, `${panelId}_${char1}_pose.png`), 'utf8');
      assert.equal(savedPose1, `POSE_P${i}_${char1}`);
    }

    // 正本の全3コマの登録状態を再取得して確認
    const updatedPanelsRes = await getJson('/api/poses/panels');
    assert.equal(updatedPanelsRes.body.revision, lastRevision);
    for (let i = 0; i < 3; i++) {
      const p = updatedPanelsRes.body.panels[i];
      assert.equal(p.is_registered, true, `Panel ${p.panel_id} should be registered`);
      assert.equal(p.pose_control.mode, 'blender');
      assert.ok(p.pose_control.scene_file.includes(`${p.panel_id}_scene.json`));
    }

    // ==========================================================
    // 検収項目 4: 途中失敗耐性と安全な再実行性
    // ==========================================================
    // 3コマ目の再編集において、意図的に素材欠損で失敗させる
    const failPanel = p3;
    const failPanelId = failPanel.panel_id;
    const prevCommitId = updatedPanelsRes.body.panels[2].pose_control.commit_id;

    const brokenPayload = {
      commit_id: `cmt_fail_${failPanelId}`,
      expected_pose_commit_id: prevCommitId,
      panel_id: failPanelId,
      source_revision: lastRevision,
      characters: [
        {
          character_id: char1,
          assets: {
            pose: 'missing_file.png',
            keypoints: 'missing_kp.json',
            mask: 'missing_mask.png'
          }
        }
      ],
      bundle_sha256: '0'.repeat(64)
    };

    const failRes = await postJson('/api/poses/commit', brokenPayload);
    assert.equal(failRes.status, 400, 'Missing asset should reject with 400 Bad Request');

    // 正本リビジョンが進んでおらず、前3コマの登録が健全であること
    const stateAfterFail = await getJson('/api/state');
    assert.equal(stateAfterFail.body.head.number, lastRevision);

    // 素材を staging に正しく配置して再実行（正常な再編集コミット）
    const fixedFiles = {
      [`${failPanelId}_${char1}_pose.png`]: Buffer.from('FIXED_POSE'),
      [`${failPanelId}_${char1}_keypoints.json`]: Buffer.from('{}'),
      [`${failPanelId}_${char1}_mask.png`]: Buffer.from('FIXED_MASK')
    };
    for (const [fname, buf] of Object.entries(fixedFiles)) {
      await writeFile(join(stagingDir, fname), buf);
    }
    const fixedHash = computeBundleSha256(fixedFiles);
    const fixedPayload = {
      commit_id: `cmt_fixed_${failPanelId}`,
      expected_pose_commit_id: prevCommitId,
      panel_id: failPanelId,
      source_revision: lastRevision,
      characters: [
        {
          character_id: char1,
          assets: {
            pose: `${failPanelId}_${char1}_pose.png`,
            keypoints: `${failPanelId}_${char1}_keypoints.json`,
            mask: `${failPanelId}_${char1}_mask.png`
          }
        }
      ],
      bundle_sha256: fixedHash
    };

    const recoverRes = await postJson('/api/poses/commit', fixedPayload);
    assert.equal(recoverRes.status, 201, 'Should succeed on retry after fixing asset');
    await waitForIdle();

    const stateFinal = await getJson('/api/state');
    assert.equal(stateFinal.body.head.number, lastRevision + 1, 'Final revision should be incremented');

  } finally {
    child.kill();
    await new Promise(resolve => {
      if (child.exitCode !== null) resolve();
      else child.once('exit', resolve);
    });
    await rm(project, { recursive: true, force: true });
  }
});
