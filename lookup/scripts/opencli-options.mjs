// lookup-only options and output field selection; OpenCLI never sees them.
function reject(code, message) { throw Object.assign(new Error(message), {code}); }

export function lookupOptions(input) {
  const args = [];
  let fields = null;
  for (let i = 0; i < input.length; i++) {
    if (input[i] === '--') { args.push(...input.slice(i)); break; }
    const match = /^--lookup-fields(?:=(.*))?$/.exec(input[i]);
    if (!match) { args.push(input[i]); continue; }
    const value = match[1] ?? input[++i];
    if (typeof value !== 'string' || !value || value.startsWith('--')) reject('LOOKUP_OPTIONS', 'Missing lookup option value');
    fields = value.split(',');
  }
  if (fields && (new Set(fields).size !== fields.length || fields.some(x => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(x)))) reject('LOOKUP_OPTIONS', 'Fields must be distinct identifiers');
  return {args, fields};
}

// The command and its arguments, without the global --profile and the -- separator. The runner and
// the worker both decide with this whether a Space is needed, so they can never disagree.
export function commandOf(args) {
  return args.filter((arg, i) => arg !== '--' && arg !== '--profile' && !arg.startsWith('--profile=') && args[i - 1] !== '--profile');
}

export function project(data, fields) {
  if (!fields) return data;
  if (Array.isArray(data) && data.length && data.every(x => x && typeof x.field === 'string' && Object.hasOwn(x, 'value'))) {
    if (fields.some(f => !data.some(x => x.field === f))) reject('LOOKUP_FIELDS', 'Requested fields are absent');
    return data.filter(x => fields.includes(x.field));
  }
  const rows = Array.isArray(data) ? data : [data];
  if (!rows.length) return data;
  if (rows.some(x => !x || typeof x !== 'object' || fields.some(f => !Object.hasOwn(x, f)))) reject('LOOKUP_FIELDS', 'Requested fields are absent');
  const result = rows.map(x => Object.fromEntries(fields.filter(f => Object.hasOwn(x, f)).map(f => [f, x[f]])));
  return Array.isArray(data) ? result : result[0];
}
