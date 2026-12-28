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
console.log(JSON.stringify({ ok: !problems.length, commands: extensions.map(item => item.key).sort(), problems }));
process.exitCode = problems.length ? 1 : 0;
