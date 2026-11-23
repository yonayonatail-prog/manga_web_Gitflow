#!/usr/bin/env node
/**
 * Headless MangaGitFlow page PNG renderer using existing shared/renderer.mjs
 * (`renderPageToCanvas`) via local Chrome/Edge CDP over Node's built-in WebSocket.
 *
 * Zero external npm dependencies. Never touches the user's normal browser profile.
 *
 * Usage:
 *   node scripts/render_pages_headless.mjs \
 *     --viewer-dir <path/to/build/viewer> \
 *     --pages page_001,page_002 \
 *     --out-dir <output_dir> \
 *     [--scale 2] [--locale ja] [--chrome <path>]
 *
 *   Or with a running MangaGitFlow Studio server:
 *   node scripts/render_pages_headless.mjs \
 *     --mgf-url http://127.0.0.1:4173 \
 *     --pages page_001 \
 *     --out-dir <output_dir>
 */
import http from 'node:http';
import { spawn, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml'
};

function parseArgs(argv) {
  const args = {
    viewerDir: null,
    mgfUrl: null,
    masterFile: null,
    assetsDir: null,
    pages: [],
    outDir: null,
    scale: 2,
    locale: 'ja',
    chrome: process.env.MGF_CHROME_PATH || null,
    timeoutMs: 60000
  };
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i];
    const next = argv[i + 1];
    if (key === '--viewer-dir' && next) { args.viewerDir = resolve(next); i++; }
    else if (key === '--mgf-url' && next) { args.mgfUrl = next.replace(/\/+$/, ''); i++; }
    else if (key === '--master-file' && next) { args.masterFile = resolve(next); i++; }
    else if (key === '--assets-dir' && next) { args.assetsDir = resolve(next); i++; }
    else if (key === '--pages' && next) {
      args.pages = next.split(',').map(s => s.trim()).filter(Boolean);
      i++;
    }
    else if (key === '--out-dir' && next) { args.outDir = resolve(next); i++; }
    else if (key === '--scale' && next) { args.scale = Number(next) || 2; i++; }
    else if (key === '--locale' && next) { args.locale = next; i++; }
    else if (key === '--chrome' && next) { args.chrome = next; i++; }
    else if (key === '--timeout-ms' && next) { args.timeoutMs = Math.max(5000, Number(next) || 60000); i++; }
  }
  return args;
}

export function findBrowserExecutable(explicitPath = null) {
  const candidates = [
    explicitPath,
    process.env.MGF_CHROME_PATH,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  ].filter(Boolean);

  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

function buildRenderHostHtml() {
  return `<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <title>MangaGitFlow Headless Page Renderer</title>
  <link rel="stylesheet" href="./manga.css">
</head>
<body>
<script type="module">
  import { renderPageToCanvas } from './renderer.mjs';

  window.__renderMangaPages = async function(pageIds, options) {
    const resp = await fetch('./__headless_data.json');
    if (!resp.ok) throw new Error('Failed to load __headless_data.json: HTTP ' + resp.status);
    const { master, manifest } = await resp.json();
    const targetIds = Array.isArray(pageIds) && pageIds.length > 0
      ? pageIds
      : (master.pages || []).map(p => p.id);

    const results = [];
    for (const pid of targetIds) {
      const page = (master.pages || []).find(p => p.id === pid);
      if (!page) {
        throw new Error('Requested page_id not found in master: ' + pid);
      }
      const canvas = await renderPageToCanvas(master, page, manifest, {
        locale: options?.locale || 'ja',
        scale: Number(options?.scale) || 2
      });
      const dataUrl = canvas.toDataURL('image/png');
      results.push({
        page_id: pid,
        width: canvas.width,
        height: canvas.height,
        data_url: dataUrl
      });
    }
    return results;
  };
  window.__rendererReady = true;
</script>
</body>
</html>`;
}

async function startLocalRenderServer({ viewerDir, mgfUrl, masterFile = null, assetsDir = null }) {
  const SHARED_DIR = resolve(fileURLToPath(import.meta.url), '..', '..', 'shared');
  const normalizeAssetPaths = (obj) => {
    if (!obj || typeof obj !== 'object') return;
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v === 'string' && /^\/assets\/[\w.-]+\.(png|json)$/.test(v)) {
        obj[k] = './assets/' + v.slice(8);
      } else if (v && typeof v === 'object') {
        normalizeAssetPaths(v);
      }
    }
  };

  let masterObj = null;
  let manifestObj = null;

  if (masterFile) {
    masterObj = JSON.parse(await readFile(masterFile, 'utf8'));
  }

  if (viewerDir) {
    const masterPath = join(viewerDir, 'master.json');
    const manifestPath = join(viewerDir, 'build_manifest.json');
    if (!masterObj) {
      if (!existsSync(masterPath) || !existsSync(manifestPath)) {
        throw new Error(`viewer ディレクトリに必要なファイルがありません (master.json / build_manifest.json): ${viewerDir}`);
      }
      masterObj = JSON.parse(await readFile(masterPath, 'utf8'));
    }
    if (existsSync(manifestPath)) {
      manifestObj = JSON.parse(await readFile(manifestPath, 'utf8'));
    }
  } else if (mgfUrl) {
    if (!masterObj) {
      const masterResp = await fetch(`${mgfUrl}/viewer/master.json`);
      if (!masterResp.ok) {
        throw new Error(`Studio /viewer/master.json データ取得失敗 (${mgfUrl}): HTTP ${masterResp.status}`);
      }
      masterObj = await masterResp.json();
    }
    try {
      const manifestResp = await fetch(`${mgfUrl}/viewer/build_manifest.json`);
      if (manifestResp.ok) {
        manifestObj = await manifestResp.json();
      }
    } catch {}
  } else if (!masterObj) {
    throw new Error('--viewer-dir または --mgf-url のいずれかを指定してください');
  }

  const data = { master: masterObj, manifest: manifestObj || { panels: {} } };
  normalizeAssetPaths(data);
  const dataJsonText = JSON.stringify(data);

  const hostHtml = buildRenderHostHtml();
  const server = http.createServer(async (req, res) => {
    try {
      const urlPath = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
      if (urlPath === '/__headless_render.html' || urlPath === '/') {
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
        return res.end(hostHtml);
      }
      if (urlPath === '/__headless_data.json') {
        res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        return res.end(dataJsonText);
      }

      const rel = urlPath.replace(/^\/+/, '');
      if (!rel || rel.includes('..')) {
        res.writeHead(400);
        return res.end('Bad path');
      }

      // Check build/assets first when --assets-dir is provided (critical for staged Draft previews before /viewer export)
      if (assetsDir && rel.startsWith('assets/')) {
        const assetName = rel.slice(7);
        const target = resolve(assetsDir, assetName);
        if (target.startsWith(resolve(assetsDir)) && existsSync(target)) {
          const bytes = await readFile(target);
          res.writeHead(200, { 'Content-Type': MIME_TYPES[extname(target).toLowerCase()] || 'application/octet-stream' });
          return res.end(bytes);
        }
      }

      // Also resolve latest /assets/<file> from Studio when --mgf-url is provided
      if (mgfUrl && rel.startsWith('assets/')) {
        const upstreamAsset = await fetch(`${mgfUrl}/${rel}`);
        if (upstreamAsset.ok) {
          const buf = Buffer.from(await upstreamAsset.arrayBuffer());
          res.writeHead(200, {
            'Content-Type': upstreamAsset.headers.get('content-type') || MIME_TYPES[extname(rel).toLowerCase()] || 'application/octet-stream'
          });
          return res.end(buf);
        }
      }

      if (viewerDir) {
        const target = resolve(viewerDir, rel);
        if (!target.startsWith(resolve(viewerDir))) {
          res.writeHead(403);
          return res.end('Forbidden');
        }
        if (existsSync(target)) {
          const bytes = await readFile(target);
          res.writeHead(200, { 'Content-Type': MIME_TYPES[extname(target).toLowerCase()] || 'application/octet-stream' });
          return res.end(bytes);
        }
      }

      if (mgfUrl) {
        const upstream = await fetch(`${mgfUrl}/viewer/${rel}`);
        if (upstream.ok) {
          const buf = Buffer.from(await upstream.arrayBuffer());
          res.writeHead(200, {
            'Content-Type': upstream.headers.get('content-type') || MIME_TYPES[extname(rel).toLowerCase()] || 'application/octet-stream'
          });
          return res.end(buf);
        }
      }

      // Fallback to repo shared/ (e.g. renderer.mjs / manga.css when viewerDir has not been exported yet)
      const sharedTarget = resolve(SHARED_DIR, rel);
      if (sharedTarget.startsWith(SHARED_DIR) && existsSync(sharedTarget)) {
        const bytes = await readFile(sharedTarget);
        res.writeHead(200, { 'Content-Type': MIME_TYPES[extname(sharedTarget).toLowerCase()] || 'application/octet-stream' });
        return res.end(bytes);
      }

      res.writeHead(404);
      return res.end('Not found');
    } catch (err) {
      res.writeHead(err?.code === 'ENOENT' ? 404 : 500);
      res.end(String(err?.message || err));
    }
  });

  await new Promise((resolveListen, rejectListen) => {
    server.once('error', rejectListen);
    server.listen(0, '127.0.0.1', resolveListen);
  });
  const addr = server.address();
  return {
    server,
    baseUrl: `http://127.0.0.1:${addr.port}`,
    close: () => new Promise(res => {
      server.closeAllConnections?.();
      server.close(() => res());
    })
  };
}

class SimpleCdpClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
  }

  async connect(timeoutMs = 15000) {
    if (typeof globalThis.WebSocket !== 'function') {
      throw new Error('Node.js 標準 WebSocket が利用できません (Node >= 22 が必要です)');
    }
    await new Promise((resolveConn, rejectConn) => {
      const timer = setTimeout(() => rejectConn(new Error('CDP WebSocket 接続がタイムアウトしました')), timeoutMs);
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      ws.addEventListener('open', () => {
        clearTimeout(timer);
        resolveConn();
      });
      ws.addEventListener('error', evt => {
        clearTimeout(timer);
        rejectConn(new Error(`CDP WebSocket エラー: ${evt?.message || 'connection failed'}`));
      });
      ws.addEventListener('message', evt => {
        const msg = JSON.parse(String(evt.data));
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve: res, reject: rej, timer: t } = this.pending.get(msg.id);
          clearTimeout(t);
          this.pending.delete(msg.id);
          if (msg.error) rej(new Error(`CDP ${msg.error.code}: ${msg.error.message}`));
          else res(msg.result);
        } else if (msg.method && this.listeners.has(msg.method)) {
          for (const fn of this.listeners.get(msg.method)) fn(msg.params);
        }
      });
      ws.addEventListener('close', () => {
        for (const [, { reject: rej, timer: t }] of this.pending.entries()) {
          clearTimeout(t);
          rej(new Error('CDP WebSocket が切断されました'));
        }
        this.pending.clear();
      });
    });
  }

  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, []);
    this.listeners.get(method).push(fn);
  }

  send(method, params = {}, timeoutMs = 30000) {
    return new Promise((resolveSend, rejectSend) => {
      const id = this.nextId++;
      const timer = setTimeout(() => {
        this.pending.delete(id);
        rejectSend(new Error(`CDP メソッドタイムアウト: ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve: resolveSend, reject: rejectSend, timer });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  close() {
    try { this.ws?.close(); } catch {}
  }
}

async function launchHeadlessChrome(browserPath, userDataDir, timeoutMs) {
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--disable-crash-reporter',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--mute-audio',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    'about:blank'
  ];
  const proc = spawn(browserPath, args, {
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true
  });

  let stderrBuf = '';
  const debugPort = await new Promise((resolvePort, rejectPort) => {
    const timer = setTimeout(() => {
      rejectPort(new Error(`Headless ブラウザ起動がタイムアウトしました: ${stderrBuf.slice(-400)}`));
    }, Math.min(timeoutMs, 20000));

    const checkLine = chunk => {
      const text = chunk.toString('utf8');
      stderrBuf += text;
      const match = stderrBuf.match(/DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)\/devtools\/browser\/[^\s]+/);
      if (match) {
        clearTimeout(timer);
        resolvePort(Number(match[1]));
      }
    };
    proc.stderr.on('data', checkLine);
    proc.stdout.on('data', checkLine);
    proc.once('exit', code => {
      clearTimeout(timer);
      rejectPort(new Error(`Headless ブラウザが予期せず終了しました (code=${code}): ${stderrBuf.slice(-400)}`));
    });
  });

  // Fetch page target WebSocket URL
  const deadline = Date.now() + 10000;
  let pageWsUrl = null;
  while (Date.now() < deadline) {
    try {
      const resp = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
      if (resp.ok) {
        const targets = await resp.json();
        const pageTarget = targets.find(t => t.type === 'page' && t.webSocketDebuggerUrl);
        if (pageTarget) {
          pageWsUrl = pageTarget.webSocketDebuggerUrl;
          break;
        }
      }
    } catch {}
    await new Promise(r => setTimeout(r, 100));
  }
  if (!pageWsUrl) {
    proc.kill();
    throw new Error('Headless ブラウザのページターゲットを取得できませんでした');
  }

  return { proc, pageWsUrl };
}

export async function renderPagesHeadless({
  viewerDir = null,
  mgfUrl = null,
  masterFile = null,
  assetsDir = null,
  pages = [],
  outDir,
  scale = 2,
  locale = 'ja',
  chrome = null,
  timeoutMs = 60000
}) {
  if (!outDir) throw new Error('--out-dir が必要です');
  const browserPath = findBrowserExecutable(chrome);
  if (!browserPath) {
    throw new Error(
      'Headless レンダリング用の Chrome / Edge が見つかりません。--chrome または MGF_CHROME_PATH を指定してください。'
    );
  }

  const startedAt = Date.now();
  await mkdir(outDir, { recursive: true });
  const userDataDir = await mkdtemp(join(tmpdir(), 'mgf-headless-chrome-'));
  const localServer = await startLocalRenderServer({ viewerDir, mgfUrl, masterFile, assetsDir });
  let chromeProc = null;
  let cdp = null;

  try {
    const launched = await launchHeadlessChrome(browserPath, userDataDir, timeoutMs);
    chromeProc = launched.proc;
    cdp = new SimpleCdpClient(launched.pageWsUrl);
    await cdp.connect(timeoutMs);

    await cdp.send('Page.enable', {}, timeoutMs);
    await cdp.send('Runtime.enable', {}, timeoutMs);

    const loadDone = new Promise(resolveLoad => {
      cdp.on('Page.loadEventFired', () => resolveLoad());
    });
    await cdp.send('Page.navigate', { url: `${localServer.baseUrl}/__headless_render.html` }, timeoutMs);
    await Promise.race([
      loadDone,
      new Promise((_, rej) => setTimeout(() => rej(new Error('ページ読み込みタイムアウト')), timeoutMs))
    ]);

    // Wait for module script readiness
    const readyDeadline = Date.now() + Math.min(timeoutMs, 15000);
    while (Date.now() < readyDeadline) {
      const check = await cdp.send('Runtime.evaluate', {
        expression: 'Boolean(window.__rendererReady)',
        returnByValue: true
      }, timeoutMs);
      if (check?.result?.value === true) break;
      await new Promise(r => setTimeout(r, 50));
    }

    const expr = `window.__renderMangaPages(${JSON.stringify(pages)}, ${JSON.stringify({ locale, scale })})`;
    const evalRes = await cdp.send('Runtime.evaluate', {
      expression: expr,
      awaitPromise: true,
      returnByValue: true
    }, timeoutMs);

    if (evalRes?.exceptionDetails) {
      const desc = evalRes.exceptionDetails.exception?.description || evalRes.exceptionDetails.text || 'unknown JS error';
      throw new Error(`renderPageToCanvas 実行エラー: ${desc}`);
    }

    const renderedItems = evalRes?.result?.value;
    if (!Array.isArray(renderedItems) || renderedItems.length === 0) {
      throw new Error('renderPageToCanvas がページ画像を返しませんでした');
    }

    const outputs = [];
    for (const item of renderedItems) {
      const dataUrl = String(item.data_url || '');
      if (!dataUrl.startsWith('data:image/png;base64,')) {
        throw new Error(`PNG データURL が不正です (${item.page_id})`);
      }
      const pngBuf = Buffer.from(dataUrl.slice('data:image/png;base64,'.length), 'base64');
      const filePath = join(outDir, `${item.page_id}.png`);
      await writeFile(filePath, pngBuf);
      outputs.push({
        page_id: item.page_id,
        file: filePath,
        width: item.width,
        height: item.height,
        bytes: pngBuf.length
      });
    }

    return {
      status: 'ok',
      browser: browserPath,
      scale,
      locale,
      elapsed_ms: Date.now() - startedAt,
      pages: outputs
    };
  } finally {
    try { await cdp?.send('Browser.close', {}, 2000); } catch {}
    cdp?.close();
    if (chromeProc) {
      if (chromeProc.exitCode === null) {
        await new Promise(resolveExit => {
          const t = setTimeout(resolveExit, 800);
          chromeProc.once('exit', () => { clearTimeout(t); resolveExit(); });
        });
      }
      if (chromeProc.exitCode === null && chromeProc.pid) {
        if (process.platform === 'win32') {
          try {
            spawnSync('taskkill', ['/PID', String(chromeProc.pid), '/T', '/F'], {
              stdio: 'ignore',
              windowsHide: true
            });
          } catch {}
        } else {
          try { chromeProc.kill('SIGKILL'); } catch {}
        }
      }
      try { chromeProc.stdout?.destroy(); } catch {}
      try { chromeProc.stderr?.destroy(); } catch {}
    }
    await localServer.close();
    await rm(userDataDir, { recursive: true, force: true }).catch(() => {});
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = parseArgs(process.argv.slice(2));
  renderPagesHeadless(args)
    .then(summary => {
      console.log(JSON.stringify(summary, null, 2));
      process.exit(0);
    })
    .catch(err => {
      console.error(err?.message || String(err));
      process.exit(1);
    });
}
