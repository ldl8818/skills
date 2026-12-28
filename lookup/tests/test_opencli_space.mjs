import {test, after} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {join} from 'node:path';
import {EventEmitter} from 'node:events';
import {commandOf} from '../scripts/opencli-options.mjs';
import {usesSpace, relay, openSpaceEndpoint, sweep} from '../scripts/opencli-space.mjs';

// Synthetic ego and OpenCLI: no browser, network, account or installed package.
const area = fs.realpathSync(fs.mkdtempSync('/tmp/lookup-space-test-'));
after(() => fs.rmSync(area, {recursive: true, force: true}));
const write = (path, body, mode) => { fs.mkdirSync(join(path, '..'), {recursive: true}); fs.writeFileSync(path, body, {mode}); };
const rootOf = space => space.endpoint.replace(/^ws\+unix:\/\//, '').replace(/\/cli:\/page$/, '');

// Line-delimited JSON over the socket stands in for WebSocket framing.
write(join(area, 'pkg/node_modules/ws/package.json'), '{"name":"ws","main":"index.js"}');
write(join(area, 'pkg/node_modules/ws/index.js'), `
const {EventEmitter} = require('node:events');
exports.WebSocketServer = class extends EventEmitter {
  constructor({server}) { super(); server.on('upgrade', (_, raw, head) => {
    const socket = new EventEmitter(); let text = '';
    const take = d => { text += d; for (let i; (i = text.indexOf('\\n')) >= 0; text = text.slice(i + 1)) socket.emit('message', text.slice(0, i)); };
    raw.on('data', take); setImmediate(() => take(head));
    raw.on('end', () => raw.end()); raw.on('close', () => socket.emit('close')); raw.on('error', () => {});
    socket.send = m => raw.write(m + '\\n'); this.emit('connection', socket); }); }
};`);
const binary = join(area, 'pkg/main.js');
write(binary, '');
const spaceLog = join(area, 'spaces.log');
const ego = join(area, 'ego');
write(ego, `#!${process.execPath}
import fs from 'node:fs';
const log = x => fs.appendFileSync(${JSON.stringify(spaceLog)}, x + '\\n');
if (process.env.FAKE_EGO === 'slow') await new Promise(resolve => setTimeout(resolve, 15000));
if (process.env.FAKE_EGO === 'down') { console.error('ego lite is not running'); process.exit(1); }
const spaces = [{id: 1, name: 'mine', createdBy: 'user', ownership: 'user'}];
globalThis.listTaskSpaces = async () => spaces.map(x => ({...x}));
globalThis.taskSpace = async target => {
  if (typeof target === 'string') { spaces.push({id: 2, name: target, createdBy: 'agent', ownership: 'agent'}); log('create'); }
  const s = spaces.find(x => x.id === target || x.name === target);
  return {name: s.name, spaceId: s.id, ownership: s.ownership,
    newPage: async () => ({events: async () => [], cdp: async (m) => { log(m); if (/Cookies/.test(m)) throw new Error('Reading cookies is not allowed.'); return {ran: m}; }}),
    finish: async () => { log('finish'); spaces.splice(spaces.indexOf(s), 1); return {spaceId: s.id, closedSpace: true}; }};
};
let script = ''; for await (const d of process.stdin) script += d;
await (Object.getPrototypeOf(async () => {}).constructor)('taskSpace', 'listTaskSpaces', script.replaceAll('await import(', 'await globalThis.load('))(taskSpace, listTaskSpaces);
`.replace("let script", "globalThis.load = u => import(u);\nlet script"), 0o755);
write(join(area, 'package.json'), '{"type":"module"}');
write(join(area, 'pkg/package.json'), '{"type":"commonjs"}');
process.env.EGO_BROWSER_BIN = ego;

async function call(endpoint, ...methods) {
  const {createConnection} = await import('node:net');
  const socket = createConnection(endpoint.replace(/^ws\+unix:\/\//, '').replace(/:\/page$/, ''));
  const replies = []; let text = '', wake = () => {};
  socket.on('data', d => { text += d; for (let i; (i = text.indexOf('\n')) >= 0; text = text.slice(i + 1)) { replies.push(JSON.parse(text.slice(0, i))); wake(); } });
  const closed = new Promise(resolve => socket.on('close', () => { wake(); resolve(true); })); socket.on('error', () => {});
  let gone = false; closed.then(() => { gone = true; });
  socket.write('GET /page HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n');
  methods.forEach((method, id) => socket.write(JSON.stringify({id: id + 1, method}) + '\n'));
  while (replies.length < methods.length && !gone) await new Promise(resolve => { wake = resolve; setTimeout(resolve, 200); });
  socket.end(); await closed;
  return replies;
}

test('site actions use a Space; extension management does not', () => {
  for (const args of [['twitter', 'search'], ['youtube', 'search'], ['newsite', 'read']]) assert.equal(usesSpace(args), true);
  for (const args of [['doctor'], ['browser', 'tab', 'new'], ['auth', 'status'], ['--version'], []]) assert.equal(usesSpace(args), false);
});
test('the command is found behind the global options OpenCLI accepts', () => {
  for (const before of [[], ['--profile', 'x'], ['--profile=x'], ['--'], ['--profile', 'x', '--']])
    assert.deepEqual(commandOf([...before, 'twitter', 'search', 'q']), ['twitter', 'search', 'q']);
});
test('an action that never opens a page creates no Space', async () => {
  const space = await openSpaceEndpoint(binary, 'api only');
  assert.deepEqual(await space.close(), {status: 'not_used'});
  assert.equal(fs.existsSync(spaceLog), false); assert.equal(fs.existsSync(rootOf(space)), false);
});
test('one page connection gets one Space, closed before the receipt returns', async () => {
  const space = await openSpaceEndpoint(binary, 'read');
  const replies = await call(space.endpoint, 'Page.navigate');
  assert.deepEqual(replies, [{id: 1, result: {ran: 'Page.navigate'}}]);
  const receipt = await space.close();
  assert.equal(receipt.status, 'closed'); assert.equal(receipt.cookieReadBlocked, false);
  assert.deepEqual(fs.readFileSync(spaceLog, 'utf8').trim().split('\n'), ['create', 'Page.navigate', 'finish']);
  assert.equal(fs.existsSync(rootOf(space)), false); fs.rmSync(spaceLog);
});
test('a refused cookie read is reported as such and the Space still closes', async () => {
  const space = await openSpaceEndpoint(binary, 'cookie');
  const [reply] = await call(space.endpoint, 'Network.getCookies');
  assert.match(reply.error.message, /not allowed/);
  const receipt = await space.close();
  assert.equal(receipt.cookieReadBlocked, true); assert.equal(receipt.status, 'closed'); fs.rmSync(spaceLog);
});
test('ego being unavailable fails fast with its own message and no other browser', async () => {
  process.env.FAKE_EGO = 'down';
  try {
    const space = await openSpaceEndpoint(binary, 'down'), started = Date.now();
    assert.deepEqual(await call(space.endpoint, 'Page.enable'), []);
    const receipt = await space.close();
    assert.equal(receipt.status, 'unavailable'); assert.match(receipt.message, /not running/);
    assert.ok(Date.now() - started < 5000); assert.equal(fs.existsSync(rootOf(space)), false);
  } finally { delete process.env.FAKE_EGO; }
});
test('a slow ego is reported before OpenCLI gives up waiting by itself', async () => {
  Object.assign(process.env, {FAKE_EGO: 'slow', OPENCLI_BROWSER_CONNECT_TIMEOUT: '4'});
  try {
    const space = await openSpaceEndpoint(binary, 'slow'), started = Date.now();
    assert.deepEqual(await call(space.endpoint, 'Page.enable'), []);
    assert.ok(Date.now() - started < 4000);
    process.kill(-space.pid(), 'SIGKILL'); // The synthetic ego would only sleep on.
    const receipt = await space.close();
    assert.equal(receipt.status, 'unavailable'); assert.match(receipt.message, /did not open/);
  } finally { delete process.env.FAKE_EGO; delete process.env.OPENCLI_BROWSER_CONNECT_TIMEOUT; }
});
test('events reach the client before the result of the command that caused them', async () => {
  const socket = new EventEmitter(), sent = [], queue = [];
  socket.send = m => sent.push(JSON.parse(m));
  const page = {events: async () => queue.splice(0), cdp: async method => { queue.push({method: 'Page.loadEventFired', params: {}}); return {frameId: method}; }};
  const running = relay(socket, page, {});
  socket.emit('message', JSON.stringify({id: 7, method: 'Page.navigate'}));
  while (!sent.some(m => m.id)) await new Promise(resolve => setTimeout(resolve, 5));
  socket.emit('close'); await running;
  assert.deepEqual(sent.map(m => m.method ?? m.id), ['Page.loadEventFired', 7]);
});

test('results waiting together share one event read, still after their events', async () => {
  const socket = new EventEmitter(), sent = [], queue = [];
  let reads = 0;
  socket.send = m => sent.push(JSON.parse(m));
  const page = {events: async () => { reads++; await new Promise(resolve => setTimeout(resolve, 2)); return queue.splice(0); },
    cdp: async method => { queue.push({method, params: {}}); return {}; }};
  const running = relay(socket, page, {});
  for (let id = 1; id <= 50; id++) socket.emit('message', JSON.stringify({id, method: `Event.${id}`}));
  while (sent.filter(m => m.id).length < 50) await new Promise(resolve => setTimeout(resolve, 1));
  socket.emit('close'); await running;
  for (let id = 1; id <= 50; id++) assert.ok(sent.findIndex(m => m.method === `Event.${id}`) < sent.findIndex(m => m.id === id));
  assert.ok(reads < 10, `${reads} event reads`);
});

test('stale directories are cleared unless a lease may still own an open Space', () => {
  const make = (name, files) => { for (const [file, body] of Object.entries(files)) write(join(area, 'sweep', name, file), body); };
  make('lookup-space-aaaaaa', {cli: ''});
  make('lookup-space-bbbbbb', {'lease.json': '{}'});
  make('lookup-space-cccccc', {'lease.json': '{}', 'receipt.json': '{"status":"closed"}'});
  make('lookup-space-dddddd', {'receipt.json': 'broken'});
  make('unrelated-aaaaaa', {cli: ''});
  sweep(join(area, 'sweep'));
  assert.equal(fs.readdirSync(join(area, 'sweep')).length, 5, 'recent directories stay');
  sweep(join(area, 'sweep'), Date.now() + 1000);
  assert.deepEqual(fs.readdirSync(join(area, 'sweep')).sort(), ['lookup-space-bbbbbb', 'lookup-space-dddddd', 'unrelated-aaaaaa']);
});

test('no code path can open a page outside a Space', () => {
  const scripts = new URL('../scripts/', import.meta.url);
  for (const name of fs.readdirSync(scripts).filter(name => /\.(?:mjs|py|sh)$/.test(name))) {
    const text = fs.readFileSync(new URL(name, scripts), 'utf8');
    assert.doesNotMatch(text, /["']browser["'],\s*["'](?:tab|open|chrome|bind|click)["']/, name);
    if (name !== 'opencli-dispatch.mjs') assert.doesNotMatch(text, /env\.OPENCLI_CDP_ENDPOINT\s*=[^=]/, name);
  }
  const dispatch = fs.readFileSync(new URL('opencli-dispatch.mjs', scripts), 'utf8');
  assert.match(dispatch, /if \(usesSpace\(command\)\) \{\s*space = await openSpaceEndpoint/);
});
