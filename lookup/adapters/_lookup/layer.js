// Extends stock OpenCLI commands from outside: no stock file is copied or edited.
// A site file calls extend() once per command. The stock command still does the work;
// hooks see what its page calls return, adjust one script, or add fields to the rows.
import { pathToFileURL } from 'node:url';
import { cli, getRegistry } from '@jackwener/opencli/registry';
import { CommandExecutionError } from '@jackwener/opencli/errors';
import { pageSession } from './session.js';

export const fail = (key, message, hint = 'Run `python3 scripts/upstream.py adapters check` in the lookup skill.') =>
    new CommandExecutionError(`lookup adapter ${key}: ${message}`, hint);

/** Shown by `opencli list`, so scripts/adapters.py can tell that an extension is really in use. */
const MARK = '[lookup]';

/** Every extension registered in this process, for scripts/adapters-check.mjs. */
export const extensions = [];

/** Browser results arrive bare or as {session, data}. */
export const unwrap = value => value && typeof value === 'object' && 'session' in value && 'data' in value ? value.data : value;

/** Replace each passage exactly once; a passage that moved or changed upstream is an error. */
export function edit(code, changes) {
    return changes.reduce((text, [before, after]) => {
        const parts = text.split(before);
        if (parts.length !== 2) throw new Error(`stock script changed near ${JSON.stringify(before.trim().slice(0, 80))}`);
        return parts.join(after);
    }, code);
}

/**
 * spec:
 *   columns(stock)            new column list
 *   session                   site whose request token must stay inside the page (session.js)
 *   kwargs(kwargs)            arguments handed to the stock command
 *   scripts: [{ when, edit, result, needed }]
 *                             when(code) picks one in-page script; edit lists passages to change;
 *                             result(value, ctx, code) sees or replaces what the changed script returned.
 *                             It must run at least once unless needed(ctx) is false.
 *   goto(url)                 address to open instead of the one the stock command asks for
 *   result(value, ctx)        sees every page result
 *   run(next, ctx)            surrounds the whole stock run
 *   after(rows, ctx)          adds fields to the final result; ctx.stockModule(file) loads a stock neighbour
 */
export function extend(key, spec) {
    const base = getRegistry().get(key);
    if (!base) throw new Error(`lookup adapters: OpenCLI no longer has ${key}`);
    const scripts = spec.scripts ?? [];
    extensions.push({ key, scripts, session: spec.session });
    let loading;
    const extended = cli({ ...base, description: `${base.description ?? ''} ${MARK}`.trim(),
        columns: spec.columns ? spec.columns(base.columns ?? []) : base.columns, func: async (rawPage, kwargs, debug) => {
        const stock = await (loading ??= loadStock(base, key));
        getRegistry().set(key, extended); // Loading the stock file registered it again.
        const page = spec.session ? pageSession(rawPage, spec.session) : rawPage;
        const ctx = { key, page, kwargs,
            // Another export from the stock command's own directory.
            stockModule: name => import(new URL(name, pathToFileURL(base._modulePath)).href) };
        const used = new Set();
        const stockErrors = new WeakSet();
        // Stock code catches and rewords errors, so ours are kept and reported as themselves.
        const own = async work => {
            try { return await work(); }
            catch (error) {
                if (!stockErrors.has(error)) ctx.error ??= error instanceof CommandExecutionError ? error : fail(key, error.message);
                throw error;
            }
        };
        const call = async (name, args) => {
            try { return await page[name](...args); }
            catch (error) { if (error && typeof error === 'object') stockErrors.add(error); throw error; }
        };
        const evaluate = name => (code, ...rest) => own(async () => {
            const script = typeof code === 'string' ? scripts.find(item => item.when(code)) : null;
            if (script) used.add(script);
            const sent = script?.edit ? edit(code, script.edit) : code;
            let value = await call(name, [sent, ...rest]);
            if (script?.result) value = await script.result(value, ctx, sent) ?? value;
            await spec.result?.(unwrap(value), ctx);
            return value;
        });
        const requests = () => own(async () => {
            const value = await call('getInterceptedRequests', []);
            for (const item of Array.isArray(value) ? value : []) await spec.result?.(unwrap(item), ctx);
            return value;
        });
        const watched = new Proxy(page, { get(target, name) {
            const value = Reflect.get(target, name, target);
            if (typeof value !== 'function') return value;
            if (name === 'evaluate' || name === 'evaluateOnce') return evaluate(name);
            if (name === 'goto' && spec.goto) return (url, ...rest) => target.goto(spec.goto(url), ...rest);
            return name === 'getInterceptedRequests' ? requests : value.bind(target);
        } });
        const next = () => stock.func(watched, spec.kwargs ? spec.kwargs(kwargs) : kwargs, debug);
        let rows;
        try { rows = await (spec.run ? spec.run(next, ctx) : next()); }
        catch (error) { throw ctx.error ?? error; }
        if (ctx.error) throw ctx.error;
        for (const script of scripts) {
            if (!used.has(script) && script.needed?.(ctx) !== false) throw fail(key, 'the page script it adjusts never ran');
        }
        return spec.after ? await spec.after(rows, ctx) : rows;
    } });
}

// Built-ins are registered from a manifest and imported on first use. `_modulePath` is the
// only OpenCLI internal this layer relies on.
async function loadStock(base, key) {
    if (!base._modulePath) return base;
    await import(pathToFileURL(base._modulePath).href);
    const stock = getRegistry().get(key);
    if (typeof stock?.func !== 'function') throw fail(key, 'the stock command did not load');
    return stock;
}
