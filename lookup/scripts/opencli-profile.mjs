#!/usr/bin/env node
// A confirmed binding pins Browser Bridge routing independently of aliases/defaults.
import { existsSync, readFileSync, realpathSync } from 'node:fs'
import { homedir } from 'node:os'
import { isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

function reject(code, message) {
  throw Object.assign(new Error(message), {code})
}
function readJson(path, required) {
  try {
    const value = JSON.parse(readFileSync(path, 'utf8'))
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error()
    return value
  } catch (error) {
    if (!required && error.code === 'ENOENT') return {}
    reject('OPENCLI_PROFILE_REJECTED', `Missing or invalid profile configuration: ${path}`)
  }
}
function validId(value) {
  return typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(value)
}
export function realHomeFallback(env = process.env) {
  const realHome = env.AGY_REAL_HOME?.trim()
  if (!realHome || !isAbsolute(realHome)) return null
  const currentHome = env.HOME?.trim() || homedir()
  if (currentHome && resolve(realHome) === resolve(currentHome)) return null
  return resolve(realHome)
}
export function realHomeEnv(baseEnv = process.env, effectiveHome = null) {
  if (!effectiveHome) return {...baseEnv}
  return {
    ...baseEnv,
    HOME: effectiveHome,
    XDG_CONFIG_HOME: join(effectiveHome, '.config'),
    XDG_DATA_HOME: join(effectiveHome, '.local', 'share'),
    XDG_STATE_HOME: join(effectiveHome, '.local', 'state'),
    XDG_CACHE_HOME: join(effectiveHome, '.cache'),
  }
}

export function resolveBinding(selectors = [], env = process.env) {
  const currentHome = env.HOME?.trim() || homedir()
  const lookupConfigDir = env.LOOKUP_CONFIG_DIR?.trim()
  const configRoot = env.XDG_CONFIG_HOME || join(currentHome, '.config')
  const primaryPath = lookupConfigDir
    ? join(lookupConfigDir, 'opencli-binding.json')
    : join(configRoot, 'lookup', 'opencli-binding.json')
  let bindingPath = primaryPath
  let effectiveHome = null
  if (!lookupConfigDir && !existsSync(primaryPath)) {
    const fallbackHome = realHomeFallback(env)
    const fallbackPath = fallbackHome ? join(fallbackHome, '.config', 'lookup', 'opencli-binding.json') : null
    if (fallbackPath && existsSync(fallbackPath)) {
      bindingPath = fallbackPath
      effectiveHome = fallbackHome
    }
  }
  const binding = readJson(bindingPath, true)
  if (binding.version !== 1 || binding.browser !== 'ego-lite' || !validId(binding.context_id)) {
    reject('OPENCLI_PROFILE_REJECTED', 'Confirm an actual ego-lite contextId in opencli-binding.json')
  }
  const transport = env.LOOKUP_OPENCLI_TRANSPORT ?? 'bridge'
  if (!['bridge', 'cdp'].includes(transport)) {
    reject('OPENCLI_TRANSPORT_REJECTED', 'LOOKUP_OPENCLI_TRANSPORT must be bridge or cdp')
  }
  if (transport === 'cdp') {
    let endpoint
    try { endpoint = new URL(env.OPENCLI_CDP_ENDPOINT ?? '') }
    catch { reject('OPENCLI_TRANSPORT_REJECTED', 'The CDP route requires a confirmed ego-lite endpoint') }
    if (!['http:', 'https:', 'ws:', 'wss:'].includes(endpoint.protocol)
        || !endpoint.hostname || endpoint.username || endpoint.password
        || env.OPENCLI_CDP_ENDPOINT !== binding.cdp_endpoint) {
      reject('OPENCLI_TRANSPORT_REJECTED', 'CDP endpoint must match the confirmed ego-lite binding')
    }
  } else if (env.OPENCLI_CDP_ENDPOINT) {
    reject('OPENCLI_TRANSPORT_REJECTED', 'Explicitly select the confirmed CDP route before setting an endpoint')
  }
  const opencliHome = effectiveHome || currentHome
  const profiles = readJson(join(env.OPENCLI_CONFIG_DIR || join(opencliHome, '.opencli'),
    'browser-profiles.json'), false)
  const aliases = profiles.aliases ?? {}
  if (!aliases || typeof aliases !== 'object' || Array.isArray(aliases)) {
    reject('OPENCLI_PROFILE_REJECTED', 'Invalid OpenCLI aliases')
  }
  const selected = Object.hasOwn(env, 'LOOKUP_OPENCLI_PROFILE')
    ? env.LOOKUP_OPENCLI_PROFILE : binding.context_id
  for (const value of [binding.context_id, selected, ...selectors]) {
    const target = Object.hasOwn(aliases, value) ? aliases[value] : value
    if (!validId(value) || target !== binding.context_id) {
      reject('OPENCLI_PROFILE_REJECTED', 'Profile must resolve to the confirmed ego-lite contextId')
    }
  }
  return {
    profile: binding.context_id,
    browser: binding.browser,
    transport,
    ...(effectiveHome ? {effective_home: effectiveHome} : {}),
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { console.log(JSON.stringify(resolveBinding())) }
  catch (error) {
    console.error(JSON.stringify({error: {code: error.code, message: error.message},
      phase: 'entry', outcome_unknown: false, retryable: false}))
    process.exitCode = 78
  }
}
