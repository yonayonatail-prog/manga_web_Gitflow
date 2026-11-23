import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';

test('Mobile previs v0.2: offline inspection, persistence, CLI, adapter and regressions', () => {
  const bundled = process.env.USERPROFILE && join(process.env.USERPROFILE, '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe');
  const python = process.env.PYTHON ?? (bundled && existsSync(bundled) ? bundled : process.platform === 'win32' ? 'python' : 'python3');
  const result = spawnSync(python, ['tests/prbz_manager_test.py'], {
    encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' }, timeout: 120000
  });
  assert.equal(result.status, 0, result.stderr + '\n' + result.stdout);
  console.log(result.stderr.trim());
});

test('Previs integration: Projects, isolated git publishing and restartable Comfy jobs', () => {
  const bundled = process.env.USERPROFILE && join(process.env.USERPROFILE, '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe');
  const python = process.env.PYTHON ?? (bundled && existsSync(bundled) ? bundled : process.platform === 'win32' ? 'python' : 'python3');
  const result = spawnSync(python, ['tests/prbz_integration_test.py'], {
    encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' }, timeout: 120000
  });
  assert.equal(result.status, 0, result.stderr + '\n' + result.stdout);
  console.log(result.stderr.trim());
});

test('Mobile reference normalization: geometry, source preservation, cache and generation gates', () => {
  const bundled = process.env.USERPROFILE && join(process.env.USERPROFILE, '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe');
  const python = process.env.PYTHON ?? (bundled && existsSync(bundled) ? bundled : process.platform === 'win32' ? 'python' : 'python3');
  const result = spawnSync(python, ['tests/prbz_normalize_test.py'], {
    encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' }, timeout: 120000
  });
  assert.equal(result.status, 0, result.stderr + '\n' + result.stdout);
  console.log(result.stderr.trim());
});
