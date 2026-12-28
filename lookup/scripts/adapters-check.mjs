// Offline: do lookup's adapters still fit this OpenCLI? No site, browser or user directory is used.
// usage: node adapters-check.mjs <opencli package> <runtime directory holding clis/ and node_modules/>
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [root, runtime] = process.argv.slice(2);
const load = file => import(pathToFileURL(file).href);
const problems = [];
const { getRegistry } = await load(join(runtime, 'node_modules/@jackwener/opencli/dist/src/registry-api.js'));
const manifest = JSON.parse(readFileSync(join(root, 'cli-manifest.json'), 'utf8'));
for (const entry of manifest) {
  if (entry.site && entry.name) getRegistry().set(`${entry.site}/${entry.name}`, { ...entry, func: async () => [] });
}
const { extensions } = await load(join(runtime, 'clis/_lookup/layer.js'));
const { SITES } = await load(join(runtime, 'clis/_lookup/session.js'));
const sites = readdirSync(join(runtime, 'clis')).filter(site => existsSync(join(runtime, 'clis', site, 'lookup.js')));
for (const site of sites) {
  try { await load(join(runtime, 'clis', site, 'lookup.js')); }
  catch (error) { problems.push({ site, problem: error.message }); }
}
for (const { key, scripts } of extensions) {
  const directory = join(root, 'clis', key.split('/')[0]);
  const sources = readdirSync(directory).filter(name => name.endsWith('.js') && !name.includes('.test.'))
    .map(name => readFileSync(join(directory, name), 'utf8'));
  for (const { edit } of scripts.filter(script => script.edit)) {
    const missing = sources.map(text => edit.filter(([passage]) => text.split(passage).length !== 2));
    const closest = missing.reduce((best, item) => item.length < best.length ? item : best, edit);
    for (const [passage] of closest) problems.push({ command: key, problem: 'stock script changed', passage: passage.trim().slice(0, 120) });
  }
}

// Commands that still copy a token out of the browser although the page could sign for them.
// Not a problem of the upgrade itself, so they are listed without failing the check.
function readsCookies(directory) {
  const files = readdirSync(directory).filter(name => name.endsWith('.js') && !name.includes('.test.'));
  // Top-level blocks and explicit imports, so a file is not blamed for a helper it never calls.
  const blocks = files.flatMap(file => {
    const text = readFileSync(join(directory, file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    const imports = [...text.matchAll(/^import\s*\{([^}]*)\}\s*from\s*'\.\/([^']+)'/gm)]
      .flatMap(([, names, from]) => names.split(',').map(item => item.trim().split(/\s+as\s+/)).map(([name, local = name]) => [local, `${from}:${name}`]));
    return text.split(/^(?=(?:export )?(?:async )?(?:function|const|cli)\b)/m).map(body => {
      const name = body.match(/^(?:export )?(?:async )?(?:function\*?|const)\s+(\w+)/)?.[1];
      return { file, body, id: name && `${file}:${name}`, local: name, imports };
    });
  });
  const visible = new Map(files.map(file => [file, new Map(blocks.filter(block => block.file === file)
    .flatMap(block => [...block.imports, ...(block.id ? [[block.local, block.id]] : [])]))]));
  const readers = new Set();
  const reads = ({ file, body, id }) => /\bgetCookies\s*\(/.test(body) || [...visible.get(file)].some(([local, target]) =>
    target !== id && readers.has(target) && new RegExp(`\\b${local}\\b`).test(body));
  for (let size = -1; size !== readers.size;) {
    size = readers.size;
    for (const block of blocks) if (block.id && reads(block)) readers.add(block.id);
  }
  return file => blocks.some(block => block.file === file && /\bcli\s*\(/.test(block.body) && reads(block));
}
const signed = new Set(extensions.filter(item => item.session).map(item => item.key));
const unsigned = [];
for (const site of new Set(manifest.map(entry => entry.site))) {
  if (!SITES[site] && !Object.keys(SITES).some(name => site.startsWith(name + '-'))) continue;
  const reads = readsCookies(join(root, 'clis', site));
  for (const { name, modulePath } of manifest.filter(entry => entry.site === site)) {
    const key = `${site}/${name}`;
    // Account checks need HttpOnly cookies; `auth status` answers them.
    if (!signed.has(key) && !['login', 'whoami'].includes(name) && reads((modulePath ?? `${key}.js`).split('/').at(-1))) unsigned.push(key);
  }
}
console.log(JSON.stringify({ ok: !problems.length, commands: extensions.map(item => item.key).sort(), problems, unsigned: unsigned.sort() }));
process.exitCode = problems.length ? 1 : 0;
