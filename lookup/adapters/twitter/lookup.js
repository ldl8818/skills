// lookup additions to stock X commands: complete interaction counts, original-size images,
// and requests signed inside the page. Registered through cli() by extend().
import fs from 'node:fs';
import path from 'node:path';
import { extend, fail } from '../_lookup/layer.js';
import { X_METRICS, collectPosts, extractTwitterMetrics } from '../_lookup/x-metrics.js';

const session = 'twitter';
const RANK = 'top-by-engagement';

// Give one row its counts. Rows restored from a resume file already have them.
function fill(row, ctx, textViews) {
    if (!row || !('likes' in row)) return row; // People results are not posts.
    const found = ctx.posts.get(String(row.id));
    if (!found && 'quotes' in row) return row;
    if (!found && !ctx.kwargs['resume-file']) throw fail(ctx.key, `post ${row.id} has no source record`);
    const metrics = { ...(found ?? extractTwitterMetrics(null)) };
    if (textViews && metrics.views !== null) metrics.views = String(metrics.views);
    const result = { ...row, ...metrics };
    for (const name of ['quoted_tweet', 'retweeted_tweet']) {
        const inner = row[name] && ctx.posts.get(String(row[name].id));
        if (inner) result[name] = { ...row[name], ...inner };
    }
    return result;
}

function posts({ textViews = false, archive = false } = {}) {
    const enrich = (rows, ctx) => rows.map(row => fill(row, ctx, textViews));
    return {
        session,
        columns(stock) {
            const at = stock.indexOf('likes');
            if (at < 0) return stock; // `collection` returns {posts, receipt}.
            const rest = name => !X_METRICS.includes(name);
            return [...stock.slice(0, at).filter(rest), ...X_METRICS, ...stock.slice(at).filter(rest)];
        },
        // Stock would rank before the missing counts are known, so ranking happens in after().
        kwargs: kwargs => kwargs[RANK] && !kwargs['output-file'] ? { ...kwargs, [RANK]: 0 } : kwargs,
        run(next, ctx) {
            ctx.posts = new Map();
            return archive ? withArchive(next, ctx, rows => enrich(rows, ctx)) : next();
        },
        result: (value, ctx) => collectPosts(value, ctx.posts),
        async after(output, ctx) {
            const list = Array.isArray(output) ? output : output?.posts;
            if (!Array.isArray(list)) return output; // An archive receipt.
            let rows = enrich(list, ctx);
            if (Number(ctx.kwargs[RANK]) > 0 && ctx.kwargs.type !== 'people') {
                rows = (await ctx.stockModule('./utils.js')).applyTopByEngagement(rows, ctx.kwargs[RANK]);
            }
            if (Array.isArray(output)) return rows;
            const receipt = rows.length === list.length ? output.receipt
                : { ...output.receipt, rows_returned: rows.length, completed: false };
            return { ...output, posts: rows, receipt };
        },
    };
}

// Bookmarks and likes save each page as it arrives. Add the counts to those writes, so an
// interrupted archive is as complete as a finished one.
async function withArchive(next, ctx, enrich) {
    const file = name => ctx.kwargs[name] ? path.resolve(String(ctx.kwargs[name]).trim()) : null;
    const output = file('output-file'), resume = file('resume-file');
    if (!resume) return next();
    const { appendFileSync, writeFileSync } = fs;
    let archived = 0;
    fs.appendFileSync = (target, data, ...rest) => {
        if (output && target === output) {
            const rows = enrich(data.trimEnd().split('\n').map(line => JSON.parse(line)));
            archived += rows.length;
            data = rows.map(row => JSON.stringify(row).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029')).join('\n') + '\n';
        }
        return appendFileSync(target, data, ...rest);
    };
    fs.writeFileSync = (target, data, ...rest) => {
        if (String(target).startsWith(resume + '.tmp-')) {
            const state = JSON.parse(data);
            if (Array.isArray(state.tweets)) data = JSON.stringify({ ...state, tweets: enrich(state.tweets) }, null, 2) + '\n';
        }
        return writeFileSync(target, data, ...rest);
    };
    const before = output && fs.existsSync(output) ? fs.statSync(output).size : 0;
    try {
        const result = await next();
        if (output && fs.existsSync(output) && fs.statSync(output).size > before && !archived) {
            throw fail(ctx.key, `rows in ${output} were saved without complete counts`);
        }
        return result;
    } finally { Object.assign(fs, { appendFileSync, writeFileSync }); }
}

extend('twitter/search', posts({ textViews: true }));
extend('twitter/thread', posts({ textViews: true }));
extend('twitter/list-tweets', posts({ textViews: true }));
extend('twitter/tweets', posts());
extend('twitter/timeline', posts());
extend('twitter/device-follow', posts());
extend('twitter/collection', posts());
extend('twitter/bookmark-folder', posts());
extend('twitter/bookmarks', posts({ archive: true }));
extend('twitter/likes', posts({ archive: true }));

extend('twitter/article', { session });
extend('twitter/bookmark-folders', { session });
extend('twitter/followers', { session });
extend('twitter/following', { session });
extend('twitter/list-members', { session });
extend('twitter/lists', { session });
extend('twitter/profile', { session });
extend('twitter/trending', { session });
// Writes: only the token changes hands. What is written, and whether, stays with the stock command.
extend('twitter/follow-batch', { session });
extend('twitter/list-add', { session });
extend('twitter/list-add-batch', { session });
extend('twitter/list-create', { session });
extend('twitter/list-delete', { session });
extend('twitter/list-remove', { session });
extend('twitter/list-remove-batch', { session });

// A single post's images are listed at reduced size; ask for the original upload.
extend('twitter/download', {
    session,
    result(value, ctx) {
        if (!ctx.kwargs['tweet-url']) return;
        const stack = [value?.payload];
        while (stack.length) {
            const node = stack.pop();
            if (!node || typeof node !== 'object') continue;
            if (typeof node.media_url_https === 'string' && !['video', 'animated_gif'].includes(node.type)) {
                const url = new URL(node.media_url_https);
                if (url.hostname === 'pbs.twimg.com' && url.pathname.startsWith('/media/')) {
                    url.searchParams.set('name', 'orig');
                    node.media_url_https = url.href;
                }
            }
            stack.push(...Object.values(node));
        }
    },
});
