// Best-effort notices never share the business stdout or issue platform requests.
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const helper = fileURLToPath(new URL('./upstream.py', import.meta.url));
const python = 'python3';
function inspect(args, env = process.env) {
  const result = spawnSync(python, [helper, ...args], {
    env, encoding: 'utf8', timeout: 1500, maxBuffer: 65536,
  });
  if (result.error) {
    if (result.error.code === 'ENOENT') return null;
    return { error: 'UPDATE_HELPER_UNAVAILABLE' };
  }
  if (result.status !== 0) {
    try { return { error: JSON.parse(result.stderr).error ?? 'UPDATE_HELPER_FAILED' }; }
    catch { return { error: 'UPDATE_HELPER_FAILED' }; }
  }
  try { return JSON.parse(result.stdout); } catch { return null; }
}
export function opencliExecutable(env = process.env) {
  const result = inspect(['resolve'], env);
  if (result?.error) throw new Error(result.error);
  if (process.platform === 'darwin' && (!result?.binary || result.supervised === false)) {
    throw new Error('OPENCLI_USAGE_LOCK_UNAVAILABLE');
  }
  return result?.binary ? { binary: result.binary, supervised: result.supervised !== false } : { binary: 'opencli', supervised: false };
}
export function egoCommand(binary) {
  return process.platform === 'darwin'
    ? [python, ['-B', helper, 'ego-use', binary]]
    : [binary, ['nodejs']];
}
export function supervisedCommand(selected, args, native = false, site = '') {
  return selected.supervised
    ? [python, [helper, native ? 'native-use' : 'use', '--expected', selected.binary, '--node', process.execPath, ...(site ? ['--site=' + site] : []), '--', ...args]]
    : native ? [process.execPath, [fileURLToPath(new URL('./opencli-dispatch.mjs', import.meta.url)), selected.binary, ...args]] : [selected.binary, args];
}
export function checkUpdates(dependency, current, env = process.env) {
  if (env.CI) return;
  inspect(['check', dependency, '--background', ...(current ? ['--current', current] : [])], env);
  reportUpdates(dependency, env);
}
export function reportUpdates(dependency, env = process.env) {
  if (env.CI) return;
  const result = inspect(['notices', dependency], env);
  for (const notice of result?.notices ?? []) {
    console.error('LOOKUP_UPSTREAM_NOTICE ' + JSON.stringify(notice));
  }
}
