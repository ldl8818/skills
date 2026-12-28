#!/usr/bin/env node
// Render every diagram source here to ../<name>.png with the version from SKILL.md, inside one
// owned ego TaskSpace. A fingerprint of source + version is stored in the PNG, so that
// tests/test_diagrams.py fails when either changes without a new render.
import {createHash} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import {mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {crc32} from 'node:zlib';

const here = fileURLToPath(new URL('.', import.meta.url));
const root = join(here, '../..');

function stamp(png, value) {
  const body = Buffer.from(`tEXtlookup-source\0${value}`, 'latin1');
  const size = Buffer.alloc(4), sum = Buffer.alloc(4);
  size.writeUInt32BE(body.length - 4); sum.writeUInt32BE(crc32(body));
  const headerEnd = 33; // Signature (8) and the fixed-size IHDR chunk (25).
  return Buffer.concat([png.subarray(0, headerEnd), size, body, sum, png.subarray(headerEnd)]);
}

// An idle background page paints no frame, so its first capture hangs; the next one succeeds.
async function capture(page, width, height) {
  for (let attempt = 1; ; attempt++) {
    await page.cdp('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 2, mobile: false});
    try { return Buffer.from((await page.cdp('Page.captureScreenshot', {format: 'png'}, {timeout: 3000})).data, 'base64'); }
    catch (error) { if (attempt === 4) throw error; }
  }
}

export default async function render(task) {
  const version = 'v' + /^\s+version: "([^"]+)"/m.exec(readFileSync(join(root, 'SKILL.md'), 'utf8'))[1];
  const area = mkdtempSync(join(tmpdir(), 'lookup-diagram-')), done = [];
  try {
    for (const file of readdirSync(here).filter(name => name.endsWith('.html')).sort()) {
      const source = readFileSync(join(here, file), 'utf8'), filled = source.replaceAll('{{version}}', version);
      const [width, height] = /<meta name="size" content="(\d+)x(\d+)">/.exec(source).slice(1).map(Number);
      writeFileSync(join(area, file), filled);
      const page = await task.newPage();
      await page.goto(pathToFileURL(join(area, file)).href);
      await new Promise(resolve => setTimeout(resolve, 800));
      // Browser extensions append their own floating buttons after our elements.
      const {result} = await page.cdp('Runtime.evaluate', {returnByValue: true, expression: `(() => {
        const own = new DOMParser().parseFromString(${JSON.stringify(filled)}, 'text/html').body.children.length;
        [...document.body.children].slice(own).forEach(node => node.remove());
        [...document.documentElement.children].filter(node => node !== document.head && node !== document.body).forEach(node => node.remove());
        return [...document.querySelectorAll('body *')].filter(node => { const box = node.getBoundingClientRect();
          return box.bottom > ${height} || box.right > ${width} || node.scrollWidth > node.clientWidth + 1 && getComputedStyle(node).display !== 'inline'; })
          .map(node => node.textContent.trim().slice(0, 30));
      })()`});
      if (result.value.length) throw new Error(`${file}: content does not fit: ${result.value.join(' | ')}`);
      const png = await capture(page, width, height);
      const fingerprint = createHash('sha256').update(version + '\n' + source).digest('hex');
      writeFileSync(join(here, '..', file.replace(/html$/, 'png')), stamp(png, fingerprint));
      done.push(file);
    }
  } catch (error) { return {version, rendered: done, problem: error.message}; } // ego-run hides thrown messages.
  finally { rmSync(area, {recursive: true, force: true}); }
  return {version, rendered: done};
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  const area = mkdtempSync(join(tmpdir(), 'lookup-diagram-lease-'));
  const lease = join(area, 'lease.json');
  const {stdout: output} = spawnSync(process.execPath, [join(root, 'scripts/ego-run.mjs'), 'run', lease, 'lookup diagrams', fileURLToPath(import.meta.url)],
    {encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit']});
  console.log(output.trim());
  const result = JSON.parse(output.trim().split('\n').at(-1));
  if (result.cleanup?.status === 'closed') rmSync(area, {recursive: true, force: true}); // Otherwise the lease is still needed.
  if (!result.ok || result.value?.problem) process.exitCode = 1;
}
