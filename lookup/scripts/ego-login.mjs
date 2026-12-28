#!/usr/bin/env node
// Open a sign-in page in its own ego TaskSpace and hand it to the user. Never reads the page.
import {spawnSync} from 'node:child_process';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {realpathSync} from 'node:fs';
import {egoBinary} from './opencli-space.mjs';
import {egoCommand} from './upstream-client.mjs';

export async function openForUser(url, name, {createTaskSpace}) {
  const task = await createTaskSpace(name);
  try {
    const page = await task.newPage(); // p1 may be an extension-owned new-tab page.
    await page.goto(url);
    await task.handOff();
  } catch (error) {
    await task.finish({keep: []}).catch(() => {});
    throw error;
  }
  return {ok: true, space: name};
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  const [url, label = 'sign in'] = process.argv.slice(2);
  if (!URL.canParse(url ?? '') || new URL(url).protocol !== 'https:') {
    console.log(JSON.stringify({ok: false, error: {code: 'LOGIN_URL_INVALID'}})); process.exit(2);
  }
  const marker = '@@LOOKUP_LOGIN@@', name = `lookup ${label} ${Date.now().toString(36)}`;
  const [binary, args] = egoCommand(egoBinary());
  const run = spawnSync(binary, args, {encoding: 'utf8', timeout: 45000, input:
    `const m = await import(${JSON.stringify(import.meta.url)});
let out; try { out = await m.openForUser(${JSON.stringify(url)}, ${JSON.stringify(name)}, {createTaskSpace}); }
catch (error) { out = {ok: false, error: {code: 'LOGIN_HANDOFF_FAILED', message: error.message}}; }
console.log(${JSON.stringify(marker)} + JSON.stringify(out));`});
  const line = `${run.stdout}\n${run.stderr}`.split('\n').find(value => value.trim().startsWith(marker));
  const result = line ? JSON.parse(line.trim().slice(marker.length)) : {ok: false, error: {code: 'EGO_SPACE_UNAVAILABLE'}};
  console.log(JSON.stringify(result));
  process.exitCode = result.ok ? 0 : 1;
}
