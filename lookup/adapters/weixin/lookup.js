// lookup additions to the stock WeChat article search: author, https links, late results.
// Registered through cli() by extend().
import { extend, unwrap } from '../_lookup/layer.js';

const settled = value => value?.changed || value?.blocked || value?.empty || value?.rows?.length;

extend('weixin/search', {
    columns: stock => stock.includes('author') ? stock : stock.flatMap(name => name === 'title' ? ['title', 'author'] : [name]),
    scripts: [{
        when: code => code.includes('result-card-wrap'),
        edit: [['            rows.push({\n                title: link.title,\n', String.raw`            const labels = Array.from(card.querySelectorAll('a[data-log*="metainfo"] span, .s-p a.account, .s-p .all-time-y2'), (el) => clean(el.textContent)).filter(Boolean);
            const author = labels.find((text) => !/^(?:\d{4}[-/.年]|\d+\s*(?:分钟|小时|天)前|昨天|前天|今天|刚刚)/.test(text)) || '';
            rows.push({
                title: link.title,
                author,
`]],
        async result(value, ctx, code) {
            // Result cards stream in after load; stop as soon as the page states an outcome.
            for (let attempt = 0; attempt < 3 && !settled(unwrap(value)); attempt += 1) {
                await ctx.page.wait(1.5);
                value = await ctx.page.evaluate(code);
            }
            ctx.authors = new Map((unwrap(value)?.rows ?? []).map(row => [row.url, row.author || '']));
            return value;
        },
    }],
    after: (rows, ctx) => rows.map(({ rank, page, title, url, ...rest }) => ({
        rank, page, title, author: ctx.authors.get(url) ?? '',
        url: url.replace(/^http:\/\/mp\.weixin\.qq\.com\//, 'https://mp.weixin.qq.com/'), ...rest,
    })),
});
