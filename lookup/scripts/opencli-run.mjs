#!/usr/bin/env node
// lookup policy boundary; execution and async lifecycle belong to OpenCLI.
import { spawn, spawnSync } from 'node:child_process'
import { opencliExecutable, supervisedCommand, checkUpdates, reportUpdates } from './upstream-client.mjs'
import { realHomeEnv, resolveBinding } from './opencli-profile.mjs'
import { lookupOptions } from './opencli-native.mjs'

function fail(code, message) {
  console.error(JSON.stringify({error: {code, message}, phase: 'entry', outcome_unknown: false, retryable: false}))
  process.exit(78)
}
const input = process.argv.slice(2)
let parsed
try { parsed = lookupOptions(input) } catch (error) { fail(error.code, error.message) }
const args = parsed.args
const options = args.slice(0, args.includes('--') ? args.indexOf('--') : args.length)
function values(name) {
  return options.flatMap((arg, index) => arg === name ? [options[index + 1] ?? '']
    : arg.startsWith(name + '=') ? [arg.slice(name.length + 1)] : [])
}
let profile
let effectiveHome
try { ({profile, effective_home: effectiveHome} = resolveBinding(values('--profile'))) }
catch (error) { fail(error.code, error.message) }
if (process.env.OPENCLI_DAEMON_PORT?.trim()) {
  fail('OPENCLI_CONFIG_REJECTED', 'OpenCLI 2 no longer supports OPENCLI_DAEMON_PORT; remove the old setting')
}
const command = args.filter((arg, index) => arg !== '--profile' && !arg.startsWith('--profile=')
  && args[index - 1] !== '--profile' && arg !== '--')
const sites = values('--site')
if (command[0] === 'auth' && ['status', 'refresh'].includes(command[1])
    && !options.some(arg => ['--help', '-h'].includes(arg))
    && (!sites.length || sites.some(value => !value.split(',').some(site => site.trim())))) {
  fail('OPENCLI_AUTH_SITE_REQUIRED', 'Auth checks require an explicit --site list')
}
const budget = process.env.LOOKUP_OPENCLI_TIMEOUT_MS ?? '90000'
if (!/^[0-9]+$/.test(budget) || !Number.isSafeInteger(Number(budget))
    || Number(budget) < 1 || Number(budget) > 3600000) {
  fail('OPENCLI_RUN_CONFIG_INVALID', 'LOOKUP_OPENCLI_TIMEOUT_MS must be an integer from 1 to 3600000')
}
const runtimeBaseEnv = realHomeEnv(process.env, effectiveHome)
const env = {...runtimeBaseEnv, OPENCLI_PROFILE: profile, OPENCLI_CLOSE_OWNED_TAB: '1'}
const started = Date.now()
let selected
try { selected = opencliExecutable(runtimeBaseEnv) }
catch (error) { fail('LOOKUP_UPSTREAM_STATE_INVALID', error.message) }
const version = spawnSync(selected.binary, ['--version'], {
  env, encoding: 'utf8', timeout: Math.min(5000, Number(budget)), maxBuffer: 65536,
})
if (version.error || version.status !== 0) {
  fail('OPENCLI_VERSION_UNAVAILABLE', 'Cannot read the installed opencli --version')
}
const match = /^2\.(\d+)\.(\d+)\s*$/.exec(version.stdout)
if (!match || (Number(match[1]) === 0 && Number(match[2]) < 2)) {
  fail('OPENCLI_VERSION_UNSUPPORTED', 'Requires OpenCLI >=2.0.2 <3; qualify changed contracts before upgrading')
}
if (!options.some(arg => ['--version', '--help', '-h'].includes(arg))) {
  checkUpdates('opencli', version.stdout.trim(), runtimeBaseEnv)
}
const remaining = Number(budget) - (Date.now() - started)
if (remaining <= 0) fail('OPENCLI_ENTRY_TIMEOUT', 'Budget exhausted before dispatch')
// Forward a concrete ID, so an alias/default can never silently select another browser.
const pinnedArgs = args.map((arg, index) => index >= options.length ? arg
  : arg.startsWith('--profile=') ? '--profile=' + profile
  : options[index - 1] === '--profile' ? profile : arg)
const supported = ['xiaohongshu/note', 'bilibili/subtitle'].includes(command.slice(0,2).join('/'))
const nativeWorker = !options.some(arg => ['--version', '--help', '-h'].includes(arg)) && (supported || parsed.fields || parsed.engine === 'ego')
const forwarded = [...(nativeWorker ? ['--lookup-engine', parsed.engine, ...(parsed.fields ? ['--lookup-fields', parsed.fields.join(',')] : [])] : []), ...pinnedArgs]
const [executable, dispatchArgs] = supervisedCommand(selected, forwarded, nativeWorker)
const detached = !selected.supervised && process.platform !== 'win32'
const child = spawn(executable, dispatchArgs, {env, stdio: 'inherit', shell: false, detached})
let stoppedCode
let killTimer
function signalChild(sig) {
  if (detached && child.pid) {
    try { process.kill(-child.pid, sig); return } catch {}
  }
  try { child.kill(sig) } catch {}
}
function stop(signal, code, reason) {
  if (stoppedCode) return
  stoppedCode = code
  console.error(JSON.stringify({error: {code: 'OUTCOME_UNKNOWN', original_code: reason,
    message: 'CLI stopped; browser work may continue. Inspect the original outcome before retrying.'},
  phase: 'action', outcome_unknown: true, retryable: false}))
  signalChild(signal)
  // The supervisor owns its process group and usage lock through cancellation
  // (up to 2s grace). Keep a later fallback timer so a stuck supervisor exits.
  killTimer = setTimeout(() => signalChild('SIGKILL'), selected.supervised ? 5000 : 500)
}
const timer = setTimeout(() => stop('SIGTERM', 75, 'OPENCLI_RUN_DEADLINE_EXCEEDED'), remaining)
for (const [signal, code] of [['SIGINT', 130], ['SIGTERM', 143], ['SIGHUP', 129]]) {
  process.on(signal, () => stop(signal, code, 'OPENCLI_RUN_INTERRUPTED'))
}
child.on('error', error => {
  clearTimeout(timer)
  clearTimeout(killTimer)
  fail('OPENCLI_START_FAILED', error.message)
})
child.on('close', (code, signal) => {
  clearTimeout(timer)
  clearTimeout(killTimer)
  if (!runtimeBaseEnv.CI && !options.some(arg => ['--version', '--help', '-h'].includes(arg))) reportUpdates('opencli', runtimeBaseEnv)
  process.exitCode = stoppedCode ?? code ?? (signal === 'SIGINT' ? 130 : signal === 'SIGHUP' ? 129 : 143)
})
