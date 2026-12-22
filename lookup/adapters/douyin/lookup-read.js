// Additive OpenCLI adapter. Install this file in ~/.opencli/clis/douyin/.
// Only the current site's signed-in browser handles requests. No exported session state.
import { cli, Strategy } from '@jackwener/opencli/registry';
import { ArgumentError, AuthRequiredError, CommandExecutionError } from '@jackwener/opencli/errors';

const ORIGIN = 'https://www.douyin.com';
const ID = /^[0-9]{16,20}$/;

// Executed in an owned tab. This function must not close over Node variables.
async function readPage(id, article) {
    if (location.origin !== 'https://www.douyin.com') return {error: 'UNEXPECTED_ORIGIN'};
    function gate() {
        const text = (document.body?.innerText || '').slice(0, 3500);
        // The main site also mounts a hidden, zero-size verification iframe
        // during ordinary searches. A visible prompt or challenge still stops us.
        const visible = selector => Array.from(document.querySelectorAll(selector)).some(node => {
            const box = node.getBoundingClientRect();
            return box.width > 0 && box.height > 0 &&
                (typeof node.checkVisibility !== 'function' ||
                 node.checkVisibility({opacityProperty: true, visibilityProperty: true}));
        });
        if (visible('iframe[src*="captcha"],#captcha_container') ||
            /请完成安全验证|完成下列验证|请拖动滑块|访问过于频繁/.test(text)) return 'SECURITY_BLOCK';
        if (/登录后即可搜索|登录后查看更多|请先登录后|登录后才能/.test(text) ||
            visible('[class*="login-mask"],[class*="login-modal"]'))
            return 'AUTH_REQUIRED';
        return '';
    }
    function formatBeijing(sec) {
        const n = Number(sec);
        if (!Number.isFinite(n) || n <= 0) return '';
        const d = new Date((n + 8 * 3600) * 1000);
        return Number.isFinite(d.getTime()) ? d.toISOString().slice(0, 19).replace('T', ' ') : '';
    }
    if (article) {
        // The article URL is a distinct surface. Only read the block immediately
        // following its dated heading. Captions, playback notices and comments
        // live elsewhere in the same left column.
        const BLOCKS = 'p,h1,h2,h3,h4,h5,h6,li,blockquote,pre,tr';
        let previous = null;
        for (let attempt = 0; attempt < 20; attempt++) {
            const blocked = gate();
            if (blocked) return {error: blocked};
            if (location.pathname.replace(/\/$/, '') !== '/article/' + id)
                return {error: 'ARTICLE_ID_MISMATCH'};
            const root = document.querySelector('[data-e2e="video-detail"] .leftContainer');
            if (root) {
                const index = [...root.children].findIndex(el =>
                    /阅读需要\s*\d+\s*分钟|\d{4}-\d{2}-\d{2}/.test(el.innerText));
                const heading = root.children[index];
                const container = index >= 0 && root.children[index + 1];
                const title = heading?.children[0]?.innerText?.trim();
                const created = heading?.innerText?.match(/\d{4}-\d{2}-\d{2}/)?.[0];
                if (container && title) {
                    const nodes = [...container.querySelectorAll(BLOCKS)].filter(el =>
                        el.getClientRects().length &&
                        (typeof el.querySelector !== 'function' || !el.querySelector(BLOCKS)));
                    const text = nodes.map(el => el.innerText.trim()).filter(Boolean).join('\n\n');
                    if (text.length > 200000) return {error: 'OUTPUT_TOO_LARGE'};
                    const rendered = container.innerText.trim();
                    const expandButtons = typeof container.querySelectorAll === 'function'
                        ? [...container.querySelectorAll('button,a,[role="button"]')] : [];
                    const hasExpandControl = expandButtons.some(el =>
                        el.getClientRects().length &&
                        /^(?:展开全文|点击展开|登录后阅读|展开剩余内容|阅读全文)$/.test((el.innerText || '').trim()));
                    if (hasExpandControl || /(?:展开全文|点击展开|登录后阅读|展开剩余内容|阅读全文)$/.test(rendered))
                        return {error: 'ARTICLE_BODY_UNAVAILABLE'};
                    const hasMedia = typeof container.querySelector === 'function' &&
                        Boolean(container.querySelector('img,video,canvas,table,iframe'));
                    const author = [...root.querySelectorAll('a[href*="/user/"]')]
                        .map(a => a.innerText.trim()).find(Boolean);
                    if (text.trim() && rendered.replace(/\s/g, '') === text.replace(/\s/g, '')) {
                        if (previous === text) {
                            return {rows: [{aweme_id: id, title, author, created, text,
                                status: 'article_dom', ...(hasMedia ? {has_media: true} : {})}]};
                        }
                        previous = text;
                    }
                }
            }
            await new Promise(resolve => setTimeout(resolve, 350));
        }
        return {error: 'ARTICLE_BODY_UNAVAILABLE'};
    }
    // Query the general results, not the videos-only tab. A card is never a verified share.
    if (!id) {
        for (let attempt = 0; attempt < 24; attempt++) {
            const blocked = gate();
            if (blocked) return {error: blocked};
            const rows = new Map();
            for (const link of document.querySelectorAll('a[href]')) {
                let url;
                try { url = new URL(link.href, location.href); } catch { continue; }
                if (url.origin !== location.origin) continue;
                const item = url.pathname.match(/^\/(?:video|note|article|slides)\/([0-9]{16,20})\/?$/)?.[1]
                    || url.searchParams.get('modal_id');
                if (!/^[0-9]{16,20}$/.test(item ?? '')) continue;
                const label = (link.closest('li')?.innerText || link.innerText ||
                    link.querySelector('img')?.alt || '').trim().slice(0, 420);
                if (label) {
                    const prev = rows.get(item);
                    if (!prev || label.length > prev.desc.length) {
                        rows.set(item, {aweme_id: item, desc: label});
                    }
                }
                if (rows.size === 30) break;
            }
            for (const card of document.querySelectorAll('[id^="waterfall_item_"]')) {
                if (rows.size >= 30) break;
                const item = card.id.match(/^waterfall_item_([0-9]{16,20})$/)?.[1];
                const label = card.innerText?.trim().slice(0, 420);
                if (item && label && !rows.has(item)) rows.set(item, {aweme_id: item, desc: label});
            }
            if (rows.size) return {rows: [...rows.values()]};
            if (/暂无相关搜索结果|没有找到相关结果/.test(document.body?.innerText || ''))
                return {rows: []};
            await new Promise(resolve => setTimeout(resolve, 400));
        }
        return {error: 'SEARCH_INCOMPLETE'};
    }
    const blocked = gate();
    if (blocked) return {error: blocked};
    let response;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);
    try {
        response = await fetch('https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=' + id + '&aid=6383', {
            method: 'GET',
            credentials: 'include',
            headers: {'Content-Type': 'application/json', Accept: 'application/json'},
            signal: controller.signal,
        });
    } catch {
        return {error: gate() || 'DETAIL_UNAVAILABLE'};
    } finally {
        clearTimeout(timer);
    }
    if (response.url) {
        let finalUrl;
        try { finalUrl = new URL(response.url, location.origin); }
        catch { return {error: 'UNEXPECTED_ORIGIN'}; }
        const sameBrand = finalUrl.protocol === 'https:' &&
            (finalUrl.hostname === 'www.douyin.com' || /^[a-z0-9-]+\.douyin\.com$/.test(finalUrl.hostname));
        if (!sameBrand || !finalUrl.pathname.startsWith('/aweme/')) {
            return {error: 'UNEXPECTED_ORIGIN'};
        }
    }
    if (response.status === 401) return {error: 'AUTH_REQUIRED'};
    if (response.status === 403) return {error: 'SECURITY_BLOCK'};
    if (response.status === 429) return {error: 'RATE_LIMITED'};
    if (!response.ok) return {error: 'DETAIL_UNAVAILABLE'};
    const payload = await response.json().catch(() => null);
    if (!payload || payload.status_code !== 0) {
        const message = String(payload?.status_msg ?? '');
        if (/验证|captcha|verify|风控/i.test(message)) return {error: 'SECURITY_BLOCK'};
        if (/登录|login/i.test(message)) return {error: 'AUTH_REQUIRED'};
        return {error: gate() || 'DETAIL_UNAVAILABLE'};
    }
    const d = payload.aweme_detail;
    if (!d) return {error: 'DETAIL_UNAVAILABLE'};
    if (d.aweme_id !== id) return {error: 'ARTICLE_ID_MISMATCH'};
    const info = d.article_info;
    const common = {aweme_id: id, author: d.author?.nickname, created: formatBeijing(d.create_time)};
    if (!info && Number(d.aweme_type) !== 163) {
        // Preserve metadata on video/photo shares, without returning playback URLs.
        return {rows: [{...common, desc: d.desc, images: d.images?.map(im => im?.url_list?.[0]),
            share_url: 'https://www.douyin.com/video/' + id,
            cover: d.video?.cover?.url_list?.[0], duration_s: Math.round((d.video?.duration || 0) / 1000),
            digg: d.statistics?.digg_count, comment: d.statistics?.comment_count,
            collect: d.statistics?.collect_count, share: d.statistics?.share_count}]};
    }
    let body = info?.article_content;
    if (typeof body === 'string') {
        try { body = JSON.parse(body); }
        catch { return {error: 'ARTICLE_BODY_UNAVAILABLE'}; }
    }
    const markdown = body?.markdown;
    if (typeof markdown !== 'string' || !markdown.trim()) return {error: 'ARTICLE_BODY_UNAVAILABLE'};
    if (markdown.length > 200000) return {error: 'OUTPUT_TOO_LARGE'};
    const preview = [info, body, d].some(x => x?.is_truncated || x?.is_preview || x?.has_more)
        || markdown.trim().length === 499 || Array.from(markdown.trim()).length === 499
        || markdown.trim() === info?.long_article_abstract;
    return {rows: [{...common, title: info.article_title || body.title, text: markdown,
        status: preview ? 'preview' : 'article'}]};
}

cli({
    site: 'douyin', name: 'lookup-read', access: 'read', browser: true,
    description: '只读作品详情和长文 Markdown，或用综合搜索定位标题候选',
    domain: 'www.douyin.com', strategy: Strategy.COOKIE,
    args: [{name: 'target', positional: true, required: true, help: '作品数字 ID、article:作品ID 或 title:标题'}],
    columns: ['aweme_id','title','author','created','text','status','has_media','desc','cover','images',
        'duration_s','digg','comment','collect','share','share_url'],
    func: async (page, {target}) => {
        const input = String(target ?? '');
        const article = input.startsWith('article:');
        const targetId = article ? input.slice(8) : input;
        const id = ID.test(targetId) ? targetId : '';
        const title = input.startsWith('title:') ? input.slice(6).trim() : '';
        if (!id && (!title || title.length > 240 || /[\x00-\x1f\x7f]/.test(title)))
            throw new ArgumentError('Expected an item ID or bounded title');
        const path = article ? '/article/' : '/video/';
        await page.goto(ORIGIN + (id ? path + id : '/search/' + encodeURIComponent(title)));
        if (id) await page.wait({time: 3});
        let out = await page.evaluate('(' + readPage.toString() + ')(' + JSON.stringify(id) + ',' + JSON.stringify(article) + ')');
        if (typeof out === 'string') {
            try { out = JSON.parse(out); } catch { out = null; }
        }
        if (out && typeof out === 'object' && 'session' in out && 'data' in out) out = out.data;
        if (out?.error === 'AUTH_REQUIRED') throw new AuthRequiredError('www.douyin.com', 'AUTH_REQUIRED');
        if (!Array.isArray(out?.rows)) {
            const allowed = ['UNEXPECTED_ORIGIN','SECURITY_BLOCK','RATE_LIMITED','DETAIL_UNAVAILABLE',
                'ARTICLE_ID_MISMATCH','ARTICLE_BODY_UNAVAILABLE','OUTPUT_TOO_LARGE','SEARCH_INCOMPLETE'];
            throw new CommandExecutionError(allowed.includes(out?.error) ? out.error : 'DETAIL_UNAVAILABLE');
        }
        return out.rows;
    },
});
