// lookup additions to stock Xiaohongshu commands: complete interaction counts and working
// search filters. Registered through cli() by extend().
import { extend, fail, unwrap } from '../_lookup/layer.js';
import { XHS_ENGAGEMENT_SOURCE, XHS_METRICS, collectNotes, normalizeXhsCount } from '../_lookup/xhs-metrics.js';

const columns = stock => stock.flatMap(name => name === 'likes' ? XHS_METRICS : XHS_METRICS.includes(name) ? [] : [name]);

// A list of note cards. `scripts` covers pages whose stock script drops the counts.
const list = (scripts = []) => ({
    columns,
    scripts,
    run(next, ctx) { ctx.notes = new Map(); return next(); },
    result(value, ctx) {
        for (const entries of [value?.noteGroups, value?.notes, value?.data?.notes, value?.data?.note_list]) {
            if (Array.isArray(entries)) collectNotes(entries, ctx.notes);
        }
    },
    after: (rows, ctx) => rows.map(row => {
        const metrics = ctx.notes.get(String(row.id));
        if (!metrics) throw fail(ctx.key, `note ${row.id} has no source record`);
        return { ...row, ...metrics };
    }),
});

extend('xiaohongshu/user', list());

// Liked and saved notes fall back to rendered cards when the page store is unavailable.
const cards = {
    when: code => code.includes("document.querySelectorAll('section.note-item')") && code.includes('likesEl'),
    needed: () => false,
    edit: [
        ['  (() => {\n    const normalizeUrl', `  (() => {\n    ${XHS_ENGAGEMENT_SOURCE}\n    const normalizeUrl`],
        ["likes: cleanText(likesEl?.textContent || '0'),", 'likes: readXhsCardCount(el),'],
    ],
    result(value, ctx) {
        for (const row of unwrap(value) ?? []) {
            if (row?.id && !ctx.notes.has(row.id)) ctx.notes.set(row.id, { likes: row.likes, collects: null, comments: null, shares: null });
        }
    },
};
extend('xiaohongshu/liked', list([cards]));
extend('xiaohongshu/saved', list([cards]));

extend('xiaohongshu/feed', list([{
    when: code => code.includes("pinia._s.get('feed')"),
    edit: [
        ['  (() => {\n    let pinia = null;', `  (() => {\n    ${XHS_ENGAGEMENT_SOURCE}\n    let pinia = null;`],
        ["likes: card.interactInfo?.likedCount ?? '',", "likes: card.interactInfo?.likedCount ?? '',\n          lookupMetrics: extractXhsMetrics(card.interactInfo ?? card.interact_info ?? {}),"],
    ],
    result(value, ctx) {
        for (const item of unwrap(value)?.items ?? []) if (item?.id) ctx.notes.set(String(item.id), item.lookupMetrics);
    },
}]));

// The note's own store entry carries shares and exact counts the bar may shorten.
const NOTE_METRICS = `(() => {
    ${XHS_ENGAGEMENT_SOURCE}
    const id = location.pathname.match(/\\/(?:explore|search_result|note|discovery\\/item)\\/([0-9a-f]{24})(?:\\/|$)/i)?.[1] || '';
    const store = document.querySelector('#app')?.__vue_app__?.config?.globalProperties?.$pinia?.state?.value?.note;
    return readXhsNoteMetrics(id, document.querySelector('#noteContainer'), [store, window.__INITIAL_STATE__?.note]);
})()`;
extend('xiaohongshu/note', {
    scripts: [{
        when: code => code.includes('likesPresent'),
        async result(value, ctx) {
            const note = unwrap(value);
            if (!note || typeof note !== 'object' || note.loginWall || note.notFound || note.securityBlock) return;
            ctx.metrics = unwrap(await ctx.page.evaluate(NOTE_METRICS));
            for (const name of ['likes', 'collects', 'comments']) note[name] = ctx.metrics[name] ?? note[name];
        },
    }],
    after(rows, ctx) {
        const at = rows.findIndex(row => row.field === 'comments') + 1;
        if (!at || !ctx.metrics) throw fail(ctx.key, 'the note has no interaction counts to extend');
        return rows.toSpliced(at, 0, { field: 'shares', value: normalizeXhsCount(ctx.metrics.shares) },
            { field: 'metric_sources', value: ctx.metrics.metric_sources ?? {} });
    },
});

// An unreadable like count is unknown, not 0, and only the like control may supply it.
extend('xiaohongshu/comments', {
    scripts: [{
        when: code => code.includes('function parseXhsLikeCountText'),
        edit: [
            ['    if (!raw)\n        return 0;\n    if (integerRe', '    if (!raw)\n        return null;\n    if (/^(?:赞|点赞)$/.test(raw))\n        return 0;\n    if (integerRe'],
            ['    if (!short)\n        return 0;', '    if (!short)\n        return null;'],
            ['    if (!Number.isFinite(numeric))\n        return 0;', '    if (!Number.isFinite(numeric))\n        return null;'],
            ["parseLikes(item.querySelector('.count'))", "parseLikes(item.querySelector('.like .count, .like-wrapper .count'))"],
            ["parseLikes(sub.querySelector('.count'))", "parseLikes(sub.querySelector('.like .count, .like-wrapper .count'))"],
        ],
    }],
});

const FILTER_FIXES = [
    // Applying a filter swaps the page layout and remounts this control, so the clicked one can
    // vanish with its panel, and both layouts are briefly mounted. Opening is safe to repeat; a chip is not.
    ['          let clicked = false;\n          for (let attempt = 0; attempt < 16; attempt++) {',
        '          let clicked = null;\n          let clickedAt = 0;\n          let ambiguous = false;\n          for (let attempt = 0; attempt < 24; attempt++) {'],
    ["            if (currentTriggers.length > 1) return { status: 'layout', detail: 'ambiguous_filter_trigger' };\n            if (!clicked && currentTriggers.length === 1) {",
        '            ambiguous = currentTriggers.length > 1;\n            if (currentTriggers.length === 1 && (currentTriggers[0] !== clicked || Date.now() - clickedAt >= 800)) {'],
    // Once a filter is set the label reads 已筛选, leaving only the icon: an SVG has no click().
    ['              targets[0].click();\n              clicked = true;',
        '              targets[0].dispatchEvent(new MouseEvent(\'click\', { bubbles: true, cancelable: true, view: window }));\n              clicked = trigger;\n              clickedAt = Date.now();'],
    ["          return { status: 'layout', detail: 'filter_panel_not_found' };",
        "          return { status: 'layout', detail: ambiguous ? 'ambiguous_filter_trigger' : 'filter_panel_not_found' };"],
    // The page prefetches page 2. If that older request answers after a chip is clicked, the
    // site puts its unfiltered notes ahead of the filtered ones.
    ['        for (const request of requestedFilters) {\n          const opened = await openPanel();', `        const searches = [];
        new PerformanceObserver((list) => {
          searches.push(...list.getEntries().filter(entry => /\\/search\\/notes(?:\\?|$)/.test(entry.name)));
        }).observe({ type: 'resource', buffered: true });
        const quiet = async () => {
          const startedAt = Date.now();
          let previous = snapshot();
          let changedAt = startedAt;
          while (Date.now() - changedAt < 1000 && Date.now() - startedAt < 6000) {
            await sleep(100);
            const next = snapshot();
            if (next !== previous) changedAt = Date.now();
            previous = next;
          }
        };
        for (const request of requestedFilters) {
          await quiet();
          const opened = await openPanel();`],
    ['          const clickedAt = Date.now();\n          if (!current())', '          const clickedAt = Date.now();\n          const clickTime = performance.now();\n          if (!current())'],
    ["          if (stableSamples < 3) {\n            return { status: 'timeout', detail: request.group[0] + '/' + request.option[0] };\n          }", `          if (stableSamples < 3) {
            return { status: 'timeout', detail: request.group[0] + '/' + request.option[0] };
          }
          if (searches.some(entry => entry.startTime < clickTime && entry.responseEnd > clickTime)) {
            return { status: 'stale', detail: request.group[0] + '/' + request.option[0] };
          }`],
];
extend('xiaohongshu/search', {
    scripts: [{
        when: code => code.includes('const requestedFilters = '),
        needed: () => false,
        edit: FILTER_FIXES,
        result(value, ctx) {
            const { status, detail } = unwrap(value) ?? {};
            if (status === 'stale') throw fail(ctx.key, `the site mixed unfiltered notes into the filtered results (${detail})`, 'Run the search again.');
        },
    }],
});
