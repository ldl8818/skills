// Runs unmodified OpenCLI site actions in one owned ego TaskSpace per invocation.
// OpenCLI's public CDP endpoint meets ego's public page.cdp(); neither side is patched
// and no version is checked. The Space is created only when OpenCLI asks for a page.
import {spawn} from 'node:child_process';
import {createServer, createConnection} from 'node:net';
import {createServer as createHttpServer} from 'node:http';
import {chmodSync, existsSync, lstatSync, mkdtempSync, readdirSync, readFileSync, realpathSync, renameSync, rmSync, writeFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {homedir} from 'node:os';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {runOwnedTask} from './ego-task.mjs';
import {egoCommand} from './upstream-client.mjs';

const START_MS = 30000;
const FINISH_MS = 15000;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const cookieRead = method => /^(?:Network|Storage)\.get(?:All)?Cookies$/.test(method);

// Management commands inspect or repair the extension itself, so they keep using it.
const bridgeOnly = new Set(['auth', 'browser', 'daemon', 'doctor', 'profile']);
// `opencli browser` drives extension-owned windows; interactive work belongs in an ego Space.
export const opensWindow = args => args[0] === 'browser';
export const usesSpace = args => !!args[0] && !args[0].startsWith('-') && !bridgeOnly.has(args[0]);

export function egoBinary() {
  const local = join(homedir(), '.local/bin/ego-browser');
  return process.env.EGO_BROWSER_BIN || (existsSync(local) ? local : 'ego-browser');
}

// A force-killed CLI cannot remove its directory. Clear old ones, but never one whose
// lease may still be the only proof of an open Space.
export function sweep(parent = '/tmp', olderThan = Date.now() - 2 * 3600 * 1000) {
  for (const name of readdirSync(parent)) {
    if (!/^lookup-space-[A-Za-z0-9]{6}$/.test(name)) continue;
    const root = join(parent, name);
    try {
      const info = lstatSync(root);
      if (!info.isDirectory() || info.uid !== process.getuid?.() || info.mtimeMs > olderThan) continue;
      const closed = existsSync(join(root, 'receipt.json')) && JSON.parse(readFileSync(join(root, 'receipt.json'), 'utf8')).status === 'closed';
      if (closed || !existsSync(join(root, 'lease.json'))) rmSync(root, {recursive: true, force: true});
    } catch {}
  }
}

// Private 0700 directory and Unix sockets: no debugging port is ever opened.
export function openSpaceEndpoint(binary, label) {
  // OpenCLI stops waiting at its own limit; ego's reason must be known before that.
  const startMs = Math.max(1000, Math.min(START_MS, (Number(process.env.OPENCLI_BROWSER_CONNECT_TIMEOUT) || 45) * 1000 - 3000));
  sweep();
  const root = mkdtempSync('/tmp/lookup-space-');
  const publicSocket = join(root, 'cli'), innerSocket = join(root, 'ego'), receiptPath = join(root, 'receipt.json');
  let ego, egoClosed, output = '', failure;
  const start = async () => {
    const request = {root, innerSocket, receiptPath, label, leasePath: join(root, 'lease.json'),
      ws: createRequire(realpathSync(binary)).resolve('ws')};
    const script = `const m = await import(${JSON.stringify(import.meta.url)});
await m.serveInEgo(${JSON.stringify(request)}, {taskSpace, listTaskSpaces});`;
    // Detached: a cancelled CLI drops the socket, and ego still closes its own Space.
    ego = spawn(...egoCommand(egoBinary()), {stdio: ['pipe', 'pipe', 'pipe'], detached: true});
    egoClosed = new Promise(resolve => { ego.on('close', resolve); ego.on('error', error => { output += error.message; resolve(); }); });
    for (const stream of [ego.stdout, ego.stderr]) stream.on('data', chunk => { output = (output + chunk).slice(-4000); });
    ego.stdin.on('error', () => {});
    ego.stdin.end(script);
    let ended = false; egoClosed.then(() => { ended = true; });
    for (const deadline = Date.now() + startMs; !existsSync(innerSocket); await sleep(20)) {
      if (ended || Date.now() > deadline) throw new Error(output.trim().split('\n')[0] || 'ego did not open a TaskSpace');
    }
  };
  const server = createServer({pauseOnConnect: true}, client => {
    client.on('error', () => {});
    if (ego) { client.destroy(); return; } // One action, one page connection.
    start().then(() => {
      const inner = createConnection(innerSocket);
      inner.on('error', () => client.destroy());
      inner.on('close', () => client.destroy());
      client.on('close', () => inner.destroy());
      client.pipe(inner).pipe(client);
    }).catch(error => { failure = error.message; client.destroy(); });
  });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(publicSocket, () => {
      chmodSync(publicSocket, 0o600);
      resolve({
        endpoint: `ws+unix://${publicSocket}:/page`,
        pid: () => ego?.pid,
        async close() {
          server.close();
          if (!ego) { rmSync(root, {recursive: true, force: true}); return {status: 'not_used'}; }
          // The receipt is written after the Space is closed; ego's process may linger.
          let ended = false; egoClosed.then(() => { ended = true; });
          for (const deadline = Date.now() + FINISH_MS; !ended && !existsSync(receiptPath) && Date.now() < deadline;) await sleep(20);
          for (const stream of [ego.stdout, ego.stderr]) stream.destroy();
          ego.unref();
          let receipt;
          try { receipt = JSON.parse(readFileSync(receiptPath, 'utf8')); } catch {}
          if (receipt?.status === 'closed') { rmSync(root, {recursive: true, force: true}); return receipt; }
          if (failure && !existsSync(join(root, 'lease.json'))) {
            rmSync(root, {recursive: true, force: true});
            return {status: 'unavailable', message: failure};
          }
          // Keep the exact lease: it is the only proof of which Space is ours.
          return {...receipt, status: receipt?.status ?? 'uncertain', message: failure ?? receipt?.error, recovery: root};
        },
      });
    });
  });
}

// Forward one CDP client to one Page. Events are drained before each result so the
// client observes them in the order the browser produced them.
export async function relay(socket, page, state) {
  let open = true, draining = Promise.resolve(), queued;
  const send = message => { if (open) socket.send(JSON.stringify(message)); };
  // Results waiting at the same time share the next drain, which starts after all of them arrived.
  const drain = () => (queued ??= draining = draining.then(async () => {
    queued = undefined;
    for (const event of await page.events()) if (event.method) send({method: event.method, params: event.params ?? {}});
  }).catch(error => { state.error ??= error.message; }));
  socket.on('message', async raw => {
    let id;
    try {
      const message = JSON.parse(raw.toString()); id = message.id;
      let result;
      try { result = await page.cdp(message.method, message.params ?? {}, {timeout: 120000}); }
      catch (error) { if (cookieRead(message.method)) state.cookieReadBlocked = true; throw error; }
      await drain();
      send({id, result: result ?? {}});
    } catch (error) { if (id !== undefined) send({id, error: {code: -32000, message: error.message}}); }
  });
  const closed = new Promise(resolve => { socket.on('close', resolve); socket.on('error', resolve); }).then(() => { open = false; });
  while (open) { await drain(); await Promise.race([closed, sleep(40)]); }
}

// Runs inside `ego-browser nodejs`.
export async function serveInEgo(request, api) {
  const wsModule = await import(pathToFileURL(request.ws).href);
  const WebSocketServer = wsModule.WebSocketServer ?? wsModule.default.WebSocketServer ?? wsModule.default.Server;
  const state = {cookieReadBlocked: false};
  const outcome = await runOwnedTask(api, {leasePath: request.leasePath, label: request.label}, async task => {
    let http;
    try {
      // p1 may be an extension-owned new-tab page that ego refuses to control.
      const page = await task.newPage();
      http = createHttpServer((_, response) => { response.statusCode = 404; response.end(); });
      const sockets = new WebSocketServer({server: http, path: '/page', maxPayload: 256 * 1024 * 1024});
      const connected = new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('OpenCLI did not connect')), START_MS);
        sockets.once('connection', socket => { clearTimeout(timer); resolve(relay(socket, page, state)); });
      });
      const pending = request.innerSocket + '.pending';
      await new Promise((resolve, reject) => { http.on('error', reject); http.listen(pending, resolve); });
      chmodSync(pending, 0o600);
      renameSync(pending, request.innerSocket); // Visible only once it accepts connections.
      await connected;
    } catch (error) { state.error = error.message; throw error; }
    finally { http?.close(); http?.closeAllConnections?.(); }
  });
  const pending = request.receiptPath + '.pending';
  writeFileSync(pending, JSON.stringify({...state, ...outcome.cleanup}), {mode: 0o600});
  renameSync(pending, request.receiptPath);
}
