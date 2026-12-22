import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

// Run the actual adapter and its page expression in separate contexts. Neither
// context has network access or depends on a locally installed OpenCLI package.
const source = readFileSync(new URL('../adapters/douyin/lookup-read.js', import.meta.url), 'utf8');
let adapter;
class AuthRequiredError extends Error {
  constructor(site, code) { super(code); this.site = site; }
}
vm.runInNewContext(source.replace(/^import .* from '@jackwener\/opencli\/(?:registry|errors)';$/gm, ''), {
  cli: command => { adapter = command; },
  Strategy: { COOKIE: 'cookie' }, AuthRequiredError,
  ArgumentError: TypeError, CommandExecutionError: Error,
});

const id = '9123456789012345678';
const origin = 'https://www.douyin.com';
const article = body => ({
  aweme_id: id, aweme_type: 163, author: { nickname: '示例作者', uid: 'private' },
  desc: '作品摘要', article_info: { article_title: '合成测试', article_id: '1', article_content: body },
});

// Keep visible article paragraphs separate from hidden copies and neighbours
// such as the comments list, even when those sections also contain p tags.
function articleRoot(parts, {hasMedia = false, expandButton = false} = {}) {
  const title = {innerText: '示例长文'};
  const heading = {children: [title], innerText: title.innerText + '\n2026-01-01 阅读需要 3 分钟'};
  const section = (lines, bodyOpts = {}) => ({
    innerText: lines.join('\n'),
    querySelector: selector => bodyOpts.hasMedia && selector.includes('img') ? {} : null,
    querySelectorAll: selector => {
      if (selector.includes('button')) {
        return bodyOpts.expandButton ? [{innerText: '展开全文', getClientRects: () => [{}]}] : [];
      }
      if (selector.includes('p')) {
        return [
          ...lines.map(innerText => ({innerText, getClientRects: () => [{}], querySelector: () => null})),
          {innerText: '隐藏副本', getClientRects: () => [], querySelector: () => null},
        ];
      }
      return [];
    },
  });
  return {
    children: [section(['页面导航']), heading, section(parts, {hasMedia, expandButton}), section(['页脚', '评论内容'])],
    querySelectorAll: selector => selector.includes('/user/') ? [{innerText: '  示例作者  '}] : [],
  };
}

function sandbox(options = {}) {
  const visits = [], requests = [];
  const page = {
    async goto(url) { visits.push(url); },
    async wait() {},
    async evaluate(expression) {
      const result = await vm.runInNewContext(expression, {
        URL, AbortController,
        setTimeout: (callback, ms = 0) => (ms >= 5000 ? 1 : callback()),
        clearTimeout: () => {},
        location: new URL(options.redirect || visits.at(-1)),
        document: {
          body: { innerText: options.text || '' },
          querySelector: selector => selector.includes('.leftContainer') ? options.root : null,
          querySelectorAll: selector => {
            if (selector.includes('waterfall_item_')) return options.cards || [];
            if (selector === 'a[href]') return (options.links || []).map(item => (
              typeof item === 'string'
                ? {href: item, innerText: '示例候选', closest: () => null, querySelector: () => null}
                : {href: item.href, innerText: item.text, closest: () => null, querySelector: () => null}
            ));
            const gate = selector.includes('captcha') ? options.captcha : options.login;
            return (gate ? [gate].flat() : []).map(value => ({
              getBoundingClientRect: () => ({width: value === 'empty' ? 0 : 300, height: 200}),
              checkVisibility: () => value !== 'hidden',
            }));
          },
        },
        fetch: async (url, init) => {
          requests.push({url: new URL(url, origin), init});
          if (options.fetchError) throw options.fetchError;
          const status = options.status ?? 200;
          return { status, ok: status === 200, redirected: Boolean(options.fetchRedirected),
            url: options.fetchUrl || url, json: async () => options.payload ??
            {status_code: 0, aweme_detail: options.detail} };
        },
      });
      return options.serialized ? JSON.stringify(result) : result;
    },
  };
  return {visits, requests, run: async (target = id) =>
    JSON.parse(JSON.stringify(await adapter.func(page, {target})))};
}

test('article preserves Markdown, line breaks and 64-bit identity for both payload shapes', async () => {
  assert.equal(adapter.access, 'read');
  const markdown = '# 第一段\n\n' + '长文样本。'.repeat(7000) + '\n\n尾段 \n';
  for (const serialized of [false, true]) {
    const body = {markdown};
    const detail = article(serialized ? JSON.stringify(body) : body);
    const s = sandbox({detail, serialized});
    const [row] = await s.run();
    assert.equal(row.aweme_id, id);
    assert.equal(row.title, '合成测试');
    assert.equal(row.author, '示例作者');
    assert.equal(row.status, 'article');
    assert.equal(row.text, markdown);
    assert.doesNotMatch(JSON.stringify(row), /private/);
    assert.equal(s.requests.length, 1);
    const [{url, init}] = s.requests;
    assert.equal(url.origin, origin);
    assert.equal(url.searchParams.get('aweme_id'), id);
    assert.equal(init.credentials, 'include');
    assert.equal(init.signal.aborted, false);
  }
});

test('reject mismatched works, malformed article content and oversized payloads', async () => {
  const detail = article({markdown: 'wrong'});
  await assert.rejects(sandbox({detail: {...detail, aweme_id: '9123456789012345679'}}).run(), /ARTICLE_ID_MISMATCH/);
  for (const body of ['{', null, {markdown: ' '}, {text: '摘要'}]) {
    await assert.rejects(sandbox({detail: article(body)}).run(), /ARTICLE_BODY_UNAVAILABLE/);
  }
  await assert.rejects(sandbox({detail: article({markdown: 'a'.repeat(200001)})}).run(), /OUTPUT_TOO_LARGE/);
});

test('preview signals and 499-character fragments never become a complete article', async () => {
  for (const detail of [
    article({markdown: '字'.repeat(499)}),
    article({markdown: '字'.repeat(498) + '🌿'}),
    article({markdown: '片段', is_truncated: true}),
    {...article({markdown: '片段'}), has_more: true},
  ]) {
    const [row] = await sandbox({detail}).run();
    assert.equal(row.status, 'preview');
  }
});

test('video description is metadata, not article text', async () => {
  const detail = {aweme_id: id, aweme_type: 0, desc: '视频说明', video: {duration: 3000, play_addr: 'private'}};
  const [row] = await sandbox({detail}).run();
  assert.equal(row.desc, '视频说明');
  assert.equal(row.duration_s, 3);
  assert.equal(row.text, undefined);
  assert.doesNotMatch(JSON.stringify(row), /private/);
});

test('login, verification, redirect and rate-limit boundaries stop the action', async () => {
  for (const [options, error] of [
    [{text: '登录后即可搜索更多精彩视频'}, /AUTH_REQUIRED/],
    [{captcha: true}, /SECURITY_BLOCK/],
    [{redirect: 'https://other.example/'}, /UNEXPECTED_ORIGIN/],
  ]) {
    for (const target of [id, 'article:' + id, 'title:示例']) {
      const s = sandbox(options);
      await assert.rejects(s.run(target), error);
      assert.equal(s.requests.length, 0);
    }
  }
  for (const [status, error] of [[401, /AUTH_REQUIRED/], [403, /SECURITY_BLOCK/], [429, /RATE_LIMITED/]]) {
    const s = sandbox({status});
    await assert.rejects(s.run(), error);
    assert.equal(s.requests.length, 1);
  }
  const s = sandbox({payload: {status_code: 1, status_msg: '请登录'}});
  await assert.rejects(s.run(), e => e instanceof AuthRequiredError && e.site === 'www.douyin.com');
  await assert.rejects(sandbox({fetchError: new TypeError('Failed to fetch')}).run(), /DETAIL_UNAVAILABLE/);
  await assert.rejects(sandbox({fetchError: new TypeError('Failed to fetch'), captcha: true}).run(), /SECURITY_BLOCK/);
  await assert.rejects(sandbox({fetchRedirected: true, fetchUrl: 'https://other.example/aweme/v1/'}).run(), /UNEXPECTED_ORIGIN/);
  await assert.rejects(sandbox({fetchRedirected: true, fetchUrl: 'https://www.douyin.com/login'}).run(), /UNEXPECTED_ORIGIN/);
  const [gatewayRow] = await sandbox({detail: article({markdown: '双活网关正文'}), fetchUrl: 'https://www-hj.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=' + id}).run();
  assert.equal(gatewayRow.text, '双活网关正文');
});

test('title search only returns distinct same-origin candidate cards and never requests detail', async () => {
  const title = '示例 &x=1#片段';
  const s = sandbox({links: ['https://[malformed', '/article/' + id, '/?modal_id=' + id, '/video/12',
    'https://other.example/note/9123456789012345679']});
  const rows = await s.run('title:' + title);
  assert.deepEqual(s.visits, [origin + '/search/' + encodeURIComponent(title)]);
  assert.equal(s.requests.length, 0);
  assert.deepEqual(rows, [{aweme_id: id, desc: '示例候选'}]);
  assert.deepEqual(await sandbox({text: '暂无相关搜索结果'}).run('title:示例'), []);
  await assert.rejects(sandbox().run('title:示例'), /SEARCH_INCOMPLETE/);
});

test('hidden site widgets do not suppress real search results; visible gates still win', async () => {
  const links = ['/article/' + id];
  const ok = sandbox({links, captcha: ['empty', 'hidden'], login: 'hidden'});
  assert.equal((await ok.run('title:示例'))[0].aweme_id, id);
  await assert.rejects(sandbox({links, captcha: ['empty', true]}).run('title:示例'), /SECURITY_BLOCK/);
  await assert.rejects(sandbox({links, captcha: 'empty', text: '请完成安全验证'}).run('title:示例'), /SECURITY_BLOCK/);
  await assert.rejects(sandbox({links, login: true}).run('title:示例'), /AUTH_REQUIRED/);
});

test('article DOM reads only visible body paragraphs from the requested page', async () => {
  const parts = ['第一段正文提到“展开全文”按钮的设计。', '第二段正文。'.repeat(200), '最后一段。'];
  const s = sandbox({root: articleRoot(parts), text: '页面导航\n示例长文\n评论内容'});
  const [row] = await s.run('article:' + id);
  assert.deepEqual(s.visits, [origin + '/article/' + id]);
  assert.equal(s.requests.length, 0);
  assert.equal(row.aweme_id, id);
  assert.equal(row.status, 'article_dom');
  assert.equal(row.has_media, undefined);
  assert.equal(row.title, '示例长文');
  assert.equal(row.created, '2026-01-01');
  assert.equal(row.author, '示例作者');
  assert.equal(row.text, parts.join('\n\n'));
  assert.doesNotMatch(row.text, /隐藏副本|页面导航|页脚|评论内容/);
});

test('article DOM keeps text for articles with inline media and still rejects truncated prompts', async () => {
  const mediaArticle = sandbox({root: articleRoot(['小标题', '配图正文段。'], {hasMedia: true})});
  const [row] = await mediaArticle.run('article:' + id);
  assert.equal(row.status, 'article_dom');
  assert.equal(row.has_media, true);
  assert.equal(row.text, '小标题\n\n配图正文段。');
  await assert.rejects(sandbox({root: articleRoot(['片段正文', '展开全文'])}).run('article:' + id), /ARTICLE_BODY_UNAVAILABLE/);
  await assert.rejects(sandbox({root: articleRoot(['片段正文'], {expandButton: true})}).run('article:' + id), /ARTICLE_BODY_UNAVAILABLE/);
});

test('search links preserve the longest candidate label per aweme_id and format Beijing time', async () => {
  const s = sandbox({links: [
    {href: '/article/' + id, text: '这是一篇较长的候选文章标题'},
    {href: '/article/' + id, text: '123'},
  ]});
  const rows = await s.run('title:候选');
  assert.equal(rows.length, 1);
  assert.equal(rows[0].desc, '这是一篇较长的候选文章标题');
  const detail = {...article({markdown: '全文内容'}), create_time: 1704067200};
  const [art] = await sandbox({detail}).run();
  assert.equal(art.created, '2024-01-01 08:00:00');
});

test('article DOM refuses a same-site redirect to another work or an absent article', async () => {
  const target = 'article:' + id;
  const shuffled = sandbox({root: articleRoot(['其他文章']), redirect: origin + '/article/9123456789012345679'});
  await assert.rejects(shuffled.run(target), /ARTICLE_ID_MISMATCH/);
  assert.equal(shuffled.requests.length, 0);
  const missing = sandbox({text: '无法加载\n推荐内容'});
  await assert.rejects(missing.run(target), /ARTICLE_BODY_UNAVAILABLE/);
  assert.equal(missing.requests.length, 0);
});

test('waterfall search keeps valid candidates without links and never promotes a card to text', async () => {
  const s = sandbox({cards: [
    {id: 'waterfall_item_' + id, innerText: '示例长文\n示例作者'},
    {id: 'waterfall_item_123', innerText: '无效卡片'},
  ]});
  const rows = await s.run('title:示例长文');
  assert.equal(s.requests.length, 0);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].aweme_id, id);
  assert.match(rows[0].desc, /示例长文/);
  assert.equal(rows[0].text, undefined);
});

test('invalid input cannot cause navigation', async () => {
  const s = sandbox();
  for (const value of ['', '123', id + '&x=1', 'title: ', 'title:a\nb', 'title:' + 'a'.repeat(241),
    'article:123', 'article:' + id + '?extra', 'https://other.example/' + id, '--help']) {
    await assert.rejects(s.run(value), TypeError);
  }
  assert.deepEqual(s.visits, []);
});
