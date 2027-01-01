// lookup's OpenCLI adapters against a synthetic OpenCLI: real layer and site files, fake stock commands and pages.
import assert from 'node:assert/strict';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';
import vm from 'node:vm';

const root = path.resolve(import.meta.dirname, '..');
const directory = mkdtempSync(path.join(tmpdir(), 'lookup-adapters-test-'));
after(() => rmSync(directory, { recursive: true }));
const file = (name, content) => {
  mkdirSync(path.dirname(path.join(directory, name)), { recursive: true });
  writeFileSync(path.join(directory, name), content);
  return path.join(directory, name);
};
const plain = value => JSON.parse(JSON.stringify(value));

const PACKAGE = 'node_modules/@jackwener/opencli/';
file('package.json', '{"type":"module"}');
file(PACKAGE + 'package.json', '{"type":"module","exports":{"./registry":"./registry.js","./errors":"./errors.js"}}');
file(PACKAGE + 'registry.js', `const all = new Map();
export const getRegistry = () => all;
export const cli = command => { all.set(command.site + '/' + command.name, command); return command; };`);
file(PACKAGE + 'errors.js', 'export class CommandExecutionError extends Error { constructor(message, hint) { super(message); this.hint = hint; } }');
cpSync(path.join(root, 'adapters'), path.join(directory, 'clis'), { recursive: true });
cpSync(path.join(root, 'tests/fixtures/xiaohongshu-stock-scripts.js'), path.join(directory, PACKAGE, 'clis/xiaohongshu/scripts.js'));

const load = name => import(pathToFileURL(path.join(directory, name)));
const { getRegistry } = await load(PACKAGE + 'registry.js');

// Stock commands are registered from a manifest and loaded on first use, like OpenCLI does it.
const bodies = new Map();
globalThis.stockBodies = bodies;
function stock(key, columns, body) {
  const [site, name] = key.split('/');
  bodies.set(key, body);
  const _modulePath = file(`${PACKAGE}clis/${site}/${name}.js`, `import { cli } from '@jackwener/opencli/registry';
cli({ site: '${site}', name: '${name}', columns: ${JSON.stringify(columns)}, func: (...args) => globalThis.stockBodies.get('${key}')(...args) });`);
  getRegistry().set(key, { site, name, columns, _modulePath });
}
const run = (key, page, kwargs = {}) => getRegistry().get(key).func(page, kwargs);

const EXTENDS = /^extend\('([a-z0-9-]+\/[a-z0-9-]+)'/gm;
const siteFiles = readdirSync(path.join(root, 'adapters')).filter(site => site !== '_lookup');
const sources = Object.fromEntries(siteFiles.map(site => [site, readFileSync(path.join(root, 'adapters', site, 'lookup.js'), 'utf8')]));
for (const source of Object.values(sources)) {
  for (const [, key] of source.matchAll(EXTENDS)) stock(key, ['id', 'likes', 'title', 'url'], async page => page.evaluate('stock'));
}
for (const site of siteFiles) await load(`clis/${site}/lookup.js`);
const { edit, extend, extensions } = await load('clis/_lookup/layer.js');

test('every site file is one OpenCLI will load, and every extension is one lookup can count', () => {
  const found = [];
  for (const [site, source] of Object.entries(sources)) {
    assert.match(source, /\b(cli|registerSiteAuthCommands)\s*\(/, `${site}: OpenCLI skips files without cli(`);
    const declared = [...source.matchAll(EXTENDS)].map(match => match[1]);
    assert.equal(declared.length, source.match(/\bextend\(\s*['"`]/g).length, site);
    assert.ok(declared.every(key => key.startsWith(site + '/')), site);
    found.push(...declared);
  }
  assert.deepEqual(extensions.map(item => item.key).sort(), found.sort());
});

// ---- Layer ----
let sequence = 0;
function command(spec, body, columns = ['id']) {
  const key = `demo/case-${sequence += 1}`;
  stock(key, columns, body);
  extend(key, spec);
  return key;
}

test('layer: an unknown stock command and a changed stock script are errors', () => {
  assert.throws(() => extend('demo/removed', {}), /no longer has demo\/removed/);
  assert.equal(edit('a b c', [['b', '$& B']]), 'a $& B c');
  assert.throws(() => edit('a c', [['b', 'B']]), /stock script changed near "b"/);
  assert.throws(() => edit('b b', [['b', 'B']]), /stock script changed/);
});

test('layer: a script is adjusted, its result observed and the rows extended on every call', async () => {
  const key = command({
    columns: columns => [...columns, 'extra'],
    scripts: [{ when: code => code.includes('read'), edit: [['read()', 'read(2)']], result: value => value * 10 }],
    result: (value, ctx) => { ctx.seen = value; },
    after: (rows, ctx) => rows.map(row => ({ ...row, extra: ctx.seen })),
  }, async page => [{ id: await page.evaluate('read()') }]);
  assert.deepEqual(getRegistry().get(key).columns, ['id', 'extra']);
  assert.match(getRegistry().get(key).description, /\[lookup\]$/, 'how adapters.py sees that the extension is in use');
  const sent = [];
  const page = { evaluate: async code => { sent.push(code); return 7; } };
  // The second call matters: loading the stock file registers the stock command again.
  for (let call = 0; call < 2; call += 1) assert.deepEqual(await run(key, page), [{ id: 70, extra: 70 }]);
  assert.deepEqual(sent, ['read(2)', 'read(2)']);
});

test('layer: a problem in an adapter surfaces even when stock code catches it', async () => {
  const swallow = async page => { try { return await page.evaluate('read()'); } catch { return []; } };
  const page = { evaluate: async () => 1 };
  const changed = command({ scripts: [{ when: () => true, edit: [['gone', '']] }] }, swallow);
  await assert.rejects(run(changed, page), new RegExp(`lookup adapter ${changed}: stock script changed`));
  const broken = command({ result() { throw new TypeError('no field'); } }, swallow);
  await assert.rejects(run(broken, page), /lookup adapter .*: no field/);
});

test('layer: a script that never ran is an error unless it is optional', async () => {
  const body = async () => [];
  const never = { when: () => false, edit: [] };
  await assert.rejects(run(command({ scripts: [never] }, body), {}), /never ran/);
  assert.deepEqual(await run(command({ scripts: [{ ...never, needed: () => false }] }, body), {}), []);
});

test('layer: errors of the site itself keep their own type and message', async () => {
  class LoginNeeded extends Error {}
  const page = { evaluate: async () => { throw new LoginNeeded('sign in'); } };
  const key = command({ result() {} }, page => page.evaluate('read()'));
  await assert.rejects(run(key, page), LoginNeeded);
  const recovers = command({ result() {} }, async page => { try { await page.evaluate('read()'); } catch { return ['fallback']; } });
  assert.deepEqual(await run(recovers, page), ['fallback'], 'stock may handle its own errors');
});

test('layer: intercepted responses are observed and page methods keep their receiver', async () => {
  const seen = [];
  const key = command({ result: value => { seen.push(value); } }, async page => { await page.wait(1); return page.getInterceptedRequests(); });
  const page = { waited: 0, wait(seconds) { this.waited += seconds; }, getInterceptedRequests: async () => [{ session: 's', data: { a: 1 } }, { a: 2 }] };
  await run(key, page);
  assert.deepEqual(seen, [{ a: 1 }, { a: 2 }]);
  assert.equal(page.waited, 1);
});

// ---- Session tokens ----
const SECRET = 'synthetic-token-value';
function signedPage({ cookie = `ct0=${SECRET}; twid=u%3D42`, hostname = 'x.com' } = {}) {
  const sent = [];
  const context = vm.createContext({ document: { cookie }, location: { hostname }, String });
  return { sent, context,
    evaluate: async (code, ...args) => {
      sent.push(typeof code === 'function' ? [code.toString(), ...args] : code);
      const value = typeof code === 'function' ? code(...args) : vm.runInContext(code, context);
      return typeof value === 'function' ? value() : value; // OpenCLI calls a script that is a function.
    },
    getCookies: async () => { throw new Error('cookie store refused'); } };
}
const cookies = page => page.getCookies({ url: 'https://x.com' });

test('session: stock code gets a placeholder and the page signs the request itself', async () => {
  const page = signedPage();
  let held;
  const read = `(() => ({ 'X-Csrf-Token': TOKEN }))()`;
  const key = command({ session: 'twitter' }, async page => {
    const list = await cookies(page);
    held = list.find(item => item.name === 'ct0').value;
    assert.equal(list.find(item => item.name === 'twid').value, 'u%3D42');
    assert.equal(list.find(item => item.name === 'auth_token'), undefined);
    assert.equal([...list].length, 0, 'a downloader handed this list gets no cookies');
    return page.evaluate(read.replace('TOKEN', JSON.stringify(held)));
  });
  assert.deepEqual(plain(await run(key, page)), { 'X-Csrf-Token': SECRET });
  assert.ok(!held.includes(SECRET));
  assert.ok(!JSON.stringify(page.sent).includes(SECRET), 'the token never leaves the page');
});

test('session: every site signs with its own cookie, without the quotes LinkedIn puts around it', async () => {
  for (const [session, cookie, name] of [['youtube', `a=1; __Secure-3PAPISID=${SECRET}`, '__Secure-3PAPISID'],
    ['linkedin', `JSESSIONID="${SECRET}"; lang=en`, 'JSESSIONID'], ['maimai', `csrftoken=${SECRET}`, 'csrftoken']]) {
    const host = { youtube: 'www.youtube.com', linkedin: 'www.linkedin.com', maimai: 'maimai.cn' }[session];
    const page = signedPage({ cookie, hostname: host });
    const key = command({ session }, async page => page.evaluate(`(() => ({ token: ${JSON.stringify(
      (await page.getCookies({ url: 'https://' + host })).find(item => item.name === name).value)} }))()`));
    assert.deepEqual(plain(await run(key, page)), { token: SECRET }, session);
    assert.ok(!JSON.stringify(page.sent).includes(SECRET), session);
  }
});

test('session: every command that signs, writes included, is wired to its site', () => {
  const sessions = Object.fromEntries(extensions.filter(item => item.session).map(item => [item.key, item.session]));
  for (const [key, session] of Object.entries({ 'youtube/history': 'youtube', 'youtube/like': 'youtube', 'twitter/list-add': 'twitter',
    'linkedin/search': 'linkedin', 'linkedin-learning/search': 'linkedin', 'maimai/search-talents': 'maimai' })) assert.equal(sessions[key], session, key);
});

// The passages of the stock search script that lookup changes.
const DOUYIN_SEARCH = `(() => { const collectCards = () => {
      const cards = [];
      const lis = document.querySelectorAll('[data-e2e="scroll-list"] li');
      for (const li of lis) {
        const a = li.querySelector('a[href*="/video/"]');
        if (!a) continue;
        const leafTexts = [];
        for (const el of li.querySelectorAll('*')) {
          const t = (el.textContent || '').trim();
          if (t) leafTexts.push(t);
        }
        cards.push({ href: a.getAttribute('href') || '', leafTexts });
      }
      return cards;
    }; return collectCards(); })()`;

test('Douyin search: reads videos from the general results, not AI answers or related searches', async () => {
  const card = (id, ...texts) => ({ id: 'waterfall_item_' + id, querySelectorAll: () => texts.map(textContent => ({ textContent })) });
  const cards = [card('7000000000000000001', '生成回答', '合成回答'), card('123456', '01:00', '百科'),
    card('7000000000000000002', '01:34', '381', '合成视频', '@', '合成作者', '· 2026年5月2日'), card('7000000000000000003', '相关搜索', '合成词')];
  const opened = [];
  const page = { goto: async url => { opened.push(url); }, evaluate: async code => plain(vm.runInNewContext(code,
    { document: { querySelectorAll: selector => selector === '[id^="waterfall_item_"]' ? cards : [] } })) };
  let seen;
  bodies.set('douyin/search', async page => { await page.goto('https://www.douyin.com/search/a%3Ftype%3Dvideo?type=video'); seen = await page.evaluate(DOUYIN_SEARCH); return []; });
  await run('douyin/search', page);
  assert.deepEqual(opened, ['https://www.douyin.com/search/a%3Ftype%3Dvideo']);
  assert.deepEqual(seen, [{ href: '/video/7000000000000000002', leafTexts: ['01:34', '381', '合成视频', '@', '合成作者', '2026年5月2日'] }]);
});

test('Douyin: a missing count is unknown and a real zero stays zero', async () => {
  bodies.set('douyin/search', async page => { await page.evaluate(DOUYIN_SEARCH); return [{ url: 'u', plays: 0, likes: 0, comments: 0, shares: 0 }, { url: 'v', plays: 0, likes: 7, comments: 0, shares: 0 }]; });
  assert.deepEqual((await run('douyin/search', { evaluate: async () => null })).map(row => [row.plays, row.likes, row.comments, row.shares]), [[null, null, null, null], [null, 7, null, null]]);
  const answers = value => ({ evaluateOnce: async () => ({ httpStatus: 200, data: structuredClone(value) }) });
  bodies.set('douyin/detail', async page => { await page.evaluateOnce('fetch'); return [{ aweme_id: '7', digg: 0, comment: 0, collect: 0, share: 0 }]; });
  const [row] = await run('douyin/detail', answers({ aweme_detail: { aweme_id: '7', statistics: { digg_count: 0, comment_count: 3 } } }));
  assert.deepEqual([row.digg, row.comment, row.collect, row.share], [0, 3, null, null]);
  bodies.set('douyin/user-videos', async page => { await page.evaluateOnce('fetch'); return [{ aweme_id: '1', digg_count: 0 }, { aweme_id: '2', digg_count: 0 }]; });
  const rows = await run('douyin/user-videos', answers({ aweme_list: [{ aweme_id: '1', statistics: { digg_count: 0 } }, { aweme_id: '2' }] }));
  assert.deepEqual(rows.map(row => row.digg_count), [0, null]);
});

test('session: a token passed as a function argument is filled in inside the page too', async () => {
  const page = signedPage();
  const key = command({ session: 'twitter' }, async page => {
    const token = (await cookies(page)).find(item => item.name === 'ct0').value;
    return page.evaluate((headers, missing) => ({ headers, missing }), { csrf: token }, undefined);
  });
  assert.deepEqual(plain(await run(key, page)), { headers: { csrf: SECRET } });
  assert.ok(!JSON.stringify(page.sent).includes(SECRET));
});

test('session: a signed-out page has no token, and other pages or unknown uses are refused', async () => {
  const find = command({ session: 'twitter' }, async page => (await cookies(page)).find(item => item.name === 'ct0') ?? null);
  assert.equal(await run(find, signedPage({ cookie: '' })), null);
  await assert.rejects(run(find, signedPage({ hostname: 'x.com.example.test' })), /not on x\.com/);
  const concatenated = command({ session: 'twitter' }, async page => {
    const token = (await cookies(page)).find(item => item.name === 'ct0').value;
    return page.evaluate(`'Bearer ${token}'`);
  });
  await assert.rejects(run(concatenated, signedPage()), /used in a new way/);
  const elsewhere = command({ session: 'twitter' }, page => page.getCookies({ domain: 'example.test' }));
  await assert.rejects(run(elsewhere, signedPage()), /cookie store refused/);
});

// ---- X ----
const post = (id, extra = {}, views) => ({ __typename: 'Tweet', rest_id: id, views: { count: views },
  legacy: { full_text: 'Synthetic', favorite_count: 11, retweet_count: 22, reply_count: 33, quote_count: 44, bookmark_count: 55, ...extra } });
const COUNTS = { likes: 11, retweets: 22, replies: 33, quotes: 44, bookmarks: 55, views: 66, shares: null };
const xPage = payload => ({ evaluate: async () => structuredClone(payload) });

test('X: every count comes from the post itself; an absent or malformed one stays unknown', async () => {
  const { extractTwitterMetrics } = await load('clis/_lookup/x-metrics.js');
  assert.deepEqual(extractTwitterMetrics(post('1', {}, '66')), COUNTS);
  for (const value of [undefined, null, '', '1.2K', '12junk', -1, 1.5, NaN, Infinity, 2 ** 54, {}, true]) {
    const row = extractTwitterMetrics({ legacy: { favorite_count: value }, views: { count: value } });
    assert.equal(row.likes, null);
    assert.equal(row.views, null);
  }
});

test('X: rows and their quoted posts get their own counts, and the prompt card is dropped', async () => {
  const quoted = post('2', { favorite_count: 888 }, '1');
  const payload = { entries: [{ entryId: 'relevanceprompt-1' }, { entryId: 'tweet-1', result: { ...post('1', {}, '66'), quoted: { result: quoted } } }] };
  bodies.set('twitter/search', async page => {
    const { entries } = await page.evaluate('search');
    assert.deepEqual(entries.map(item => item.entryId), ['tweet-1']);
    return [{ id: '1', likes: 0, title: 't', quoted_tweet: { id: '2', text: 'q' } }];
  });
  const [row] = await run('twitter/search', xPage(payload));
  assert.deepEqual(row, { id: '1', title: 't', ...COUNTS, views: '66', quoted_tweet: { id: '2', text: 'q', ...COUNTS, likes: 888, views: 1 } });
  assert.deepEqual(getRegistry().get('twitter/search').columns,
    ['id', 'likes', 'retweets', 'replies', 'quotes', 'bookmarks', 'views', 'shares', 'title', 'url']);
});

test('X: notification-feed posts count too, and a row without a source is refused', async () => {
  bodies.set('twitter/device-follow', async page => { await page.evaluate('feed'); return [{ id: '3', likes: 0 }]; });
  const [row] = await run('twitter/device-follow', xPage({ globalObjects: { tweets: { 3: post('3').legacy } } }));
  assert.deepEqual(row, { id: '3', ...COUNTS, views: null });
  await assert.rejects(run('twitter/device-follow', xPage({})), /post 3 has no source record/);
});

test('X: ranking waits for complete counts', async () => {
  file(PACKAGE + 'clis/twitter/utils.js', 'export const applyTopByEngagement = (rows, top) => rows.toSorted((a, b) => b.quotes - a.quotes).slice(0, top);');
  let given;
  bodies.set('twitter/bookmarks', async (page, kwargs) => { given = kwargs; await page.evaluate('list'); return [{ id: '1', likes: 1 }, { id: '2', likes: 1 }]; });
  const rows = await run('twitter/bookmarks', xPage([post('1'), post('2', { quote_count: 99 })]), { 'top-by-engagement': 1 });
  assert.equal(given['top-by-engagement'], 0);
  assert.deepEqual(rows.map(row => row.id), ['2']);
});

test('X: an interrupted archive already holds complete counts, and file functions are restored', async () => {
  const { default: fs } = await import('node:fs');
  const original = [fs.appendFileSync, fs.writeFileSync];
  const output = path.join(directory, 'archive.jsonl'), resume = path.join(directory, 'archive.json');
  const kwargs = { 'output-file': output, 'resume-file': resume };
  bodies.set('twitter/bookmarks', async page => {
    await page.evaluate('list');
    fs.appendFileSync(output, JSON.stringify({ id: '1', likes: 1, text: 'a\u2028b' }) + '\n');
    fs.writeFileSync(resume + '.tmp-1', JSON.stringify({ cursor: 'c', tweets: [{ id: '1', likes: 1 }] }));
    throw new Error('connection lost');
  });
  await assert.rejects(run('twitter/bookmarks', xPage([post('1', {}, '66')]), kwargs), /connection lost/);
  const saved = readFileSync(output, 'utf8');
  assert.ok(saved.includes('\\u2028'), 'one row stays on one line');
  assert.deepEqual(JSON.parse(saved), { id: '1', text: 'a\u2028b', ...COUNTS });
  assert.deepEqual(JSON.parse(readFileSync(resume + '.tmp-1')), { cursor: 'c', tweets: [{ id: '1', ...COUNTS }] });
  assert.deepEqual([fs.appendFileSync, fs.writeFileSync], original);
  // Written some other way: counts would be missing without anyone noticing.
  bodies.set('twitter/bookmarks', async page => { await page.evaluate('list'); original[1](output, saved + '{}\n'); return { count: 1 }; });
  await assert.rejects(run('twitter/bookmarks', xPage([]), kwargs), /saved without complete counts/);
});

test('X: a post download asks for original images and leaves videos alone', async () => {
  const media = [{ type: 'photo', media_url_https: 'https://pbs.twimg.com/media/a.jpg?format=jpg&name=small' },
    { type: 'video', media_url_https: 'https://pbs.twimg.com/media/b.jpg' }];
  bodies.set('twitter/download', async page => (await page.evaluate('detail')).payload.media.map(item => item.media_url_https));
  assert.deepEqual(await run('twitter/download', xPage({ payload: { media } }), { 'tweet-url': 'https://x.com/a/status/1' }),
    ['https://pbs.twimg.com/media/a.jpg?format=jpg&name=orig', 'https://pbs.twimg.com/media/b.jpg']);
  assert.equal((await run('twitter/download', xPage({ payload: { media } })))[0], media[0].media_url_https);
});

// ---- Xiaohongshu ----
const ID = '000000000000000000000001';
const XHS_COUNTS = { likes: '11', collects: '22', comments: '33', shares: '44' };
const INFO = { likedCount: '11', collectedCount: '22', commentCount: '33', shareCount: '44' };
const UNKNOWN = { likes: null, collects: null, comments: null, shares: null };

test('XHS: lists carry all four counts under either field style, unknown stays unknown', async () => {
  bodies.set('xiaohongshu/user', async page => { await page.evaluate('notes'); return [{ id: ID, likes: '0' }]; });
  const read = async info => (await run('xiaohongshu/user', { evaluate: async () => ({ noteGroups: [[{ noteCard: { noteId: ID, interactInfo: info } }]] }) }))[0];
  assert.deepEqual(await read(INFO), { id: ID, ...XHS_COUNTS });
  assert.deepEqual(await read({ liked_count: '11', collected_count: '22', comment_count: '33', share_count: '44' }), { id: ID, ...XHS_COUNTS });
  assert.deepEqual(await read({}), { id: ID, ...UNKNOWN });
  await assert.rejects(run('xiaohongshu/user', { evaluate: async () => ({}) }), /has no source record/);
});

test('XHS: a note reads its own store entry and bar, never a recommendation', async () => {
  const bar = { querySelector: selector => ({ textContent: { '.like-wrapper .count': '1', '.collect-wrapper .count': '收藏' }[selector] }) };
  const scope = { querySelector: selector => selector === '.interact-container' ? bar : null };
  const context = vm.createContext({
    location: { pathname: '/explore/' + ID },
    document: { querySelector: selector => selector === '#noteContainer' ? scope : null },
    window: { __INITIAL_STATE__: { note: { noteDetailMap: {
      other: { note: { noteId: 'other', interactInfo: { shareCount: '999' } } },
      [ID]: { note: { noteId: ID, interactInfo: { likedCount: '11', shareCount: '44' } } },
    } } } },
  });
  const page = { evaluate: async code => code.startsWith('likesPresent') ? { likes: '1', collects: '', comments: '' } : vm.runInContext(code, context) };
  bodies.set('xiaohongshu/note', async page => Object.entries(await page.evaluate('likesPresent')).map(([field, value]) => ({ field, value })));
  assert.deepEqual(plain(await run('xiaohongshu/note', page)), [
    { field: 'likes', value: '11' }, { field: 'collects', value: '0' }, { field: 'comments', value: '' }, { field: 'shares', value: '44' },
    { field: 'metric_sources', value: { likes: 'note_state', collects: 'note_dom', shares: 'note_state' } }]);
  bodies.set('xiaohongshu/note', async page => { await page.evaluate('likesPresent'); return []; });
  await assert.rejects(run('xiaohongshu/note', page), /no interaction counts/);
});

const scripts = await load(PACKAGE + 'clis/xiaohongshu/scripts.js');
test('XHS: an unreadable comment like count is unknown, a label or 0 is zero', async () => {
  const picks = `parseLikes(item.querySelector('.count')); parseLikes(sub.querySelector('.count'))`;
  let sent;
  bodies.set('xiaohongshu/comments', async page => page.evaluate(`${scripts.parseXhsLikeCountText}\n// ${picks}`));
  await run('xiaohongshu/comments', { evaluate: async code => { sent = code; return []; } });
  const context = vm.createContext({});
  vm.runInContext(sent, context);
  for (const [input, expected] of [['', null], [undefined, null], ['unavailable', null], ['赞', 0], ['0', 0], ['12', 12], ['1.2万', 12000]]) {
    assert.equal(context.parseXhsLikeCountText(input), expected, String(input));
  }
  assert.equal(sent.split('.like .count').length, 3);
});

// A page whose control is replaced after each selection and whose icon is an SVG without click().
async function applyFilters(chosen, { prefetchMs = 300, adjust = code => code, direct = false } = {}) {
  let clock = 0, open = false, filtered = false, trigger, observe = () => {}, feed = ['old-1', 'old-2'];
  const timers = [], clicks = [];
  const at = (ms, act) => timers.push({ time: clock + ms, act });
  const selected = new Map([['排序依据', '综合'], ['发布时间', '不限']]);
  const options = { 排序依据: ['综合', '最新'], 发布时间: ['不限', '一周内'] };
  const element = (text, extra = {}) => ({ textContent: text, closest: () => null, style: {},
    getBoundingClientRect: () => ({ width: 10, height: 10 }), querySelectorAll: () => [], ...extra });
  const answer = (startTime, ids, replace) => {
    feed = replace ? ids : [...ids, ...feed.filter(id => !['old-1', 'old-2'].includes(id))];
    observe({ getEntries: () => [{ name: 'https://so.example.test/api/search/notes?x=1', startTime, responseEnd: clock }] });
  };
  const mount = () => {
    const owner = {};
    const toggle = () => { if (trigger === owner.control) open = !open; };
    owner.control = element('', { querySelectorAll: selector =>
      selector === ':scope > span' ? [element(filtered ? '已筛选' : '筛选', { dispatchEvent: toggle, click: toggle })]
        : selector === ':scope > .filter-icon' ? [element('', { dispatchEvent: toggle })] : [] });
    trigger = owner.control;
    open = false;
  };
  mount();
  const chip = (group, name) => element(name, { classList: { contains: () => selected.get(group) === name }, click() {
    clicks.push(name);
    selected.set(group, name);
    filtered = true;
    feed = [];
    const started = clock;
    at(100, () => answer(started, ['new-1', 'new-2'], true));
    at(150, mount); // The first replacement opens its panel and is then replaced once more.
    at(420, mount);
  } });
  const panel = element('', { querySelectorAll: () => Object.entries(options).map(([group, names]) => element('', {
    children: [{ tagName: 'SPAN', textContent: group }], querySelectorAll: () => names.map(name => chip(group, name)) })) });
  at(prefetchMs, () => answer(-50, ['old-3', 'old-4'], false)); // Page 2 of the unfiltered search, requested earlier.
  const document = {
    body: { innerText: '' }, documentElement: { get scrollHeight() { return feed.length * 100; } }, querySelector: () => null,
    querySelectorAll: selector => selector.includes('.filter-panel') ? (open ? [panel] : []) : selector.includes('.filter') ? [trigger]
      : selector.startsWith('section.note-item') ? feed.map(id => element(id, { querySelector: () => ({ getAttribute: () => '/explore/' + id }) })) : [],
  };
  const context = vm.createContext({
    document, URLSearchParams, Date: class extends Date { static now() { return clock; } }, performance: { now: () => clock },
    getComputedStyle: () => ({ opacity: '1' }), MouseEvent: class {},
    PerformanceObserver: class { constructor(act) { observe = act; } observe() {} },
    window: { location: { origin: 'https://www.xiaohongshu.com', pathname: '/search_result_ai', search: '?keyword=q' } },
    setTimeout: (act, ms) => {
      clock += ms;
      for (const due of timers.filter(timer => timer.time <= clock).sort((a, b) => a.time - b.time)) {
        timers.splice(timers.indexOf(due), 1);
        due.act();
      }
      setImmediate(act);
    },
  });
  const page = { evaluate: async code => plain(await vm.runInContext(adjust(code), context)) };
  const search = page => page.evaluate(scripts.buildApplySearchFiltersJs(chosen.map(([group, name]) => ({ group: [group], option: [name] })), 'www.xiaohongshu.com', 'q'));
  bodies.set('xiaohongshu/search', search);
  const result = await (direct ? search(page) : run('xiaohongshu/search', page));
  return { result, clicks, feed };
}

test('XHS: stock alone cannot reopen the filter panel through the SVG icon', async () => {
  await assert.rejects(applyFilters([['排序依据', '最新']], { direct: true }), /click is not a function/);
});

test('XHS: filters survive the remounted control, click each chip once and keep only filtered notes', async () => {
  assert.deepEqual(await applyFilters([['排序依据', '最新'], ['发布时间', '一周内']]),
    { result: { status: 'ok' }, clicks: ['最新', '一周内'], feed: ['new-1', 'new-2'] });
});

test('XHS: an older response that lands after the click is an error, never filtered results', async () => {
  // Shorten the quiet wait so that the prefetch answers between the click and the settled list.
  const adjust = code => code.replace('Date.now() - changedAt < 1000', 'Date.now() - changedAt < 100');
  await assert.rejects(applyFilters([['排序依据', '最新']], { prefetchMs: 700, adjust }), /mixed unfiltered notes/);
});

// ---- YouTube ----
const VIDEO = 'abcdefghijk';
const PLAYER = `const targetVideoId = ${JSON.stringify(VIDEO)};
          try { player.playVideo?.(); } catch {}
`;
async function transcript({ lang = '', codes = ['de', 'en'], status = 200, items = [[1.2, 'one'], [7.5, 'two']],
  paramsVideo = VIDEO, playing = VIDEO, captured = null } = {}) {
  const requests = [];
  const context = vm.createContext({
    atob, decodeURIComponent,
    document: { getElementById: () => ({ getPlayerResponse: () => ({ videoDetails: { videoId: playing, lengthSeconds: '19' },
      captions: { playerCaptionsTracklistRenderer: { captionTracks: codes.map(languageCode => ({ languageCode })) } } }) }) },
    window: {
      ytInitialData: { button: { contentSourcePanelIdentifier: { tag: 'PAmodern_transcript_view' },
        globalConfiguration: { params: Buffer.from('\n\x0b' + paramsVideo).toString('base64url') } } },
      ytcfg: { get: () => ({ client: { hl: 'zh-CN', clientName: 'WEB' } }) },
    },
    fetch: async (_url, init) => {
      requests.push(JSON.parse(init.body));
      return { ok: status === 200, status, json: async () => ({ contents: items.map(([startTimeSeconds, simpleText]) => ({
        macroMarkersPanelItemViewModel: { item: { timelineItemViewModel: { contentItems: [{ transcriptSegmentViewModel: { simpleText } }] } },
          onTap: { innertubeCommand: { watchEndpoint: { startTimeSeconds } } } } })) }) };
    },
  });
  bodies.set('youtube/transcript', async page => {
    const rows = await page.evaluate(PLAYER);
    return rows ?? page.evaluate(`'Caption URL returned empty response'`);
  });
  const page = { evaluate: async code => {
    if (code.includes('playVideo')) { assert.match(code, /autoplayBlocked/); return captured; }
    return code.includes('Caption URL') ? { error: 'Caption URL returned empty response' } : plain(await vm.runInContext(code, context) ?? null);
  } };
  return { result: await run('youtube/transcript', page, { lang }), requests };
}

test('YouTube: without playback the transcript panel answers in the caption language', async () => {
  const { result, requests } = await transcript();
  assert.deepEqual(result, [{ start: 1.2, end: 7.5, text: 'one' }, { start: 7.5, end: 19, text: 'two' }]);
  assert.equal(requests[0].context.client.hl, 'en');
  assert.equal((await transcript({ lang: 'de' })).requests[0].context.client.hl, 'de');
  const played = await transcript({ captured: [{ text: 'player' }] });
  assert.deepEqual([played.result, played.requests], [[{ text: 'player' }], []], 'the player stays the first source');
});

test('YouTube: a missing language or a rejected request says why, and another video is never used', async () => {
  const missing = await transcript({ lang: 'fr' });
  assert.match(missing.result.error, /No "fr" captions.*de, en/);
  assert.equal(missing.requests.length, 0);
  assert.match((await transcript({ status: 400 })).result.error, /HTTP 400/);
  for (const options of [{ paramsVideo: 'zzzzzzzzzzz' }, { playing: 'zzzzzzzzzzz' }, { codes: [] }]) {
    const { result, requests } = await transcript(options);
    assert.equal(result.error, 'Caption URL returned empty response');
    assert.equal(requests.length, 0);
  }
});

// ---- Bilibili and WeChat ----
test('Bilibili: paid courses are skipped, videos are untouched', async () => {
  bodies.set('bilibili/search', async page => (await page.evaluate('search')).data.result.map(item => item.bvid));
  const page = { evaluate: async () => ({ data: { result: [{ type: 'ketang', bvid: '' }, { type: 'video', bvid: 'BV1' }, { type: 'video', bvid: '' }] } }) };
  assert.deepEqual(await run('bilibili/search', page), ['BV1', ''], 'a broken video row still reaches the stock check');
});

test('WeChat: late results are awaited, authors added and links upgraded', async () => {
  const code = `/* result-card-wrap */            rows.push({\n                title: link.title,\n                url: link.url });`;
  bodies.set('weixin/search', async page => (await page.evaluate(code)).rows.map((row, index) => ({ rank: index + 1, page: 1, title: row.title, url: row.url, summary: 's' })));
  const url = 'http://mp.weixin.qq.com/s?a=1';
  const answers = [{ rows: [] }, { rows: [{ title: 't', url, author: 'Example' }] }];
  let waits = 0;
  const page = { wait: async () => { waits += 1; }, evaluate: async sent => { assert.match(sent, /author,/); return answers.shift(); } };
  assert.deepEqual(await run('weixin/search', page), [{ rank: 1, page: 1, title: 't', author: 'Example', url: url.replace('http:', 'https:'), summary: 's' }]);
  assert.equal(waits, 1);
  waits = 0;
  answers.push({ rows: [], empty: true });
  assert.deepEqual(await run('weixin/search', page), []);
  assert.equal(waits, 0, 'a stated empty result is final');
});
