// Stock Douyin commands print 0 for a count they do not have. Registered through cli() by extend().
import { extend } from '../_lookup/layer.js';

// A result card shows likes only, and not on every card.
extend('douyin/search', {
    after: rows => rows.map(row => ({ ...row, plays: row.plays || null, likes: row.likes || null,
        comments: row.comments || null, shares: row.shares || null })),
});

// These two answer from Douyin's own record, so a real 0 is told apart from a missing count.
const count = value => Number.isFinite(value) ? value : null;
const remember = (value, ctx) => {
    ctx.counts ??= new Map();
    for (const item of [value?.data?.aweme_detail, ...(Array.isArray(value?.data?.aweme_list) ? value.data.aweme_list : [])]) {
        if (item?.aweme_id) ctx.counts.set(String(item.aweme_id), item.statistics ?? {});
    }
};
const known = (row, ctx) => ctx.counts?.get(String(row.aweme_id)) ?? {};
extend('douyin/detail', {
    result: remember,
    after: (rows, ctx) => rows.map(row => {
        const found = known(row, ctx);
        return { ...row, digg: count(found.digg_count), comment: count(found.comment_count),
            collect: count(found.collect_count), share: count(found.share_count) };
    }),
});
extend('douyin/user-videos', {
    result: remember,
    after: (rows, ctx) => rows.map(row => ({ ...row, digg_count: count(known(row, ctx).digg_count) })),
});
