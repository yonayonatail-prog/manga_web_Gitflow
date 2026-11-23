import { spawn, spawnSync } from 'node:child_process';
import { createServer } from 'node:net';
import { setTimeout as delay } from 'node:timers/promises';

const url = 'http://127.0.0.1:4173';
const shell = process.env.ComSpec || 'cmd.exe';
const pipe = String.raw`\\.\pipe\manga-gitflow-studio-4173`;
const deadline = Date.now() + 120_000;

async function studioReady() {
  let response;
  try {
    response = await fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(1500) });
    if (!response.ok || !(await response.text()).includes('<title>Manga Gitflow')) {
      throw new Error('Unexpected Studio page.');
    }
  } catch {
    if (!response) return false;
    throw new Error('Port 4173 is responding, but it is not serving Manga Gitflow Studio.');
  }
  const draft = await fetch(url + '/api/draft', { redirect: 'manual', signal: AbortSignal.timeout(5000) });
  if (draft.status === 404) {
    throw new Error('An older Manga Gitflow Studio is still running on port 4173. Stop it with Ctrl+C in its server window, then run this batch file again.');
  }
  const data = await draft.json();
  if (!draft.ok || !data || !Object.hasOwn(data, 'working_draft')) {
    throw new Error('Manga Gitflow Studio could not load the working draft: ' + (data?.error ?? `HTTP ${draft.status}`));
  }
  return true;
}

function openStudio() {
  const result = spawnSync(shell, ['/d', '/c', 'start', '""', url], {
    stdio: 'inherit',
    windowsVerbatimArguments: true,
  });
  if (result.error || result.status !== 0) {
    console.error(`Could not open the browser automatically. Open ${url} in your browser.`);
  }
}

// Serialize launchers while npm is still initializing and the HTTP port is not yet open.
function claimStartup(lock) {
  return new Promise((resolve, reject) => {
    lock.once('error', error => error.code === 'EADDRINUSE' ? resolve(false) : reject(error));
    lock.listen(pipe, () => resolve(true));
  });
}

async function main() {
  while (Date.now() < deadline) {
    if (await studioReady()) return openStudio();
    const lock = createServer(socket => socket.destroy());
    if (!(await claimStartup(lock))) {
      await delay(500);
      continue;
    }
    try {
      if (await studioReady()) return openStudio();
      console.log('Starting Manga Gitflow Studio. Keep this window open for server logs.');
      const child = spawn(shell, ['/d', '/c', 'npm start'], {
        stdio: 'inherit',
        env: { ...process.env, HOST: '127.0.0.1', PORT: '4173' },
      });
      const stopped = new Promise(resolve => {
        child.once('error', error => resolve(error.message));
        child.once('exit', (code, signal) => resolve(`npm start exited (${signal ?? code}).`));
      });
      try {
        while (Date.now() < deadline) {
          const error = await Promise.race([stopped, delay(500)]);
          if (error) throw new Error(error);
          if (await studioReady()) {
            openStudio();
            throw new Error(await stopped);
          }
        }
        throw new Error('Studio did not respond within 120 seconds. Check the server output above.');
      } finally {
        if (child.pid && child.exitCode === null && child.signalCode === null) {
          spawnSync('taskkill.exe', ['/pid', String(child.pid), '/t', '/f'], { stdio: 'inherit' });
        }
      }
    } finally {
      lock.close();
    }
  }
  throw new Error('Timed out waiting for the other Studio launcher. Check its server window.');
}

try {
  await main();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
