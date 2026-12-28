// Some sites want a request to repeat a token from the page's own cookies. Stock commands read
// the cookie store for it, which ego refuses. Here stock code only receives a placeholder, and
// the page fills in its own value when the request is made: the token never leaves the browser.
import { CommandExecutionError } from '@jackwener/opencli/errors';

// Only cookies the page's own scripts can read; an HttpOnly one can neither be used nor checked here.
export const SITES = {
    twitter: { host: 'x.com', secret: ['ct0'], plain: ['twid'] },
    youtube: { host: 'youtube.com', secret: ['__Secure-3PAPISID', 'SAPISID'], plain: [] },
    linkedin: { host: 'linkedin.com', secret: ['JSESSIONID'], plain: [] },
    maimai: { host: 'maimai.cn', secret: ['csrftoken'], plain: [] },
};
// LinkedIn wraps its value in quotes that do not belong to the token.
const read = name => `((document.cookie.match(/(?:^|; )${name}="?([^;"]*)/) || [])[1] || '')`;
const mark = name => `lookup-page-cookie:${name}`;
const onHost = (hostname, host) => hostname === host || String(hostname).endsWith('.' + host);

export function pageSession(page, site) {
    const { host, secret, plain } = SITES[site];
    const fill = code => {
        const text = secret.reduce((value, name) => value.replaceAll(JSON.stringify(mark(name)), read(name)), code);
        if (text.includes('lookup-page-cookie:')) throw new Error('a request token is used in a new way');
        return text;
    };
    const evaluate = name => async (code, ...args) => {
        if (typeof code === 'function' && JSON.stringify(args).includes('lookup-page-cookie:')) {
            code = `() => (${code})(${args.map(value => JSON.stringify(value) ?? 'undefined').join(', ')})`;
            args = [];
        }
        return page[name](typeof code === 'string' ? fill(code) : code, ...args);
    };
    const getCookies = async options => {
        const target = options?.url ? new URL(options.url).hostname : options?.domain;
        if (!onHost(String(target ?? '').replace(/^\./, ''), host)) return page.getCookies(options);
        const raw = await page.evaluate(`(() => ({ host: location.hostname,
            secret: { ${secret.map(name => `${JSON.stringify(name)}: !!${read(name)}`).join(', ')} },
            plain: { ${plain.map(name => `${JSON.stringify(name)}: ${read(name)}`).join(', ')} } }))()`);
        const state = raw?.data ?? raw;
        if (!onHost(state?.host, host)) throw new CommandExecutionError(`The page is not on ${host}, so its session cannot be checked.`, 'Retry once the site opens normally.');
        const found = [
            ...secret.filter(name => state.secret[name]).map(name => ({ name, value: mark(name) })),
            ...plain.filter(name => state.plain[name]).map(name => ({ name, value: state.plain[name] })),
        ];
        // Answers .find() only. Stock hands this list to its downloader, which must get no cookies.
        return Object.defineProperty([], 'find', { value: match => found.find(match) });
    };
    return new Proxy(page, { get(target, name) {
        if (name === 'getCookies') return getCookies;
        const value = Reflect.get(target, name, target);
        if (typeof value !== 'function') return value;
        return name === 'evaluate' || name === 'evaluateOnce' ? evaluate(name) : value.bind(target);
    } });
}
