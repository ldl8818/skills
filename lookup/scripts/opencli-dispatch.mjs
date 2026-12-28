// Fixed worker launched under upstream.py's shared usage lock: gives a site action its
// own ego TaskSpace, then returns OpenCLI's output and exit code unchanged.
import {spawn} from 'node:child_process';
import {commandOf, lookupOptions, project} from './opencli-options.mjs';
import {openSpaceEndpoint, usesSpace} from './opencli-space.mjs';

const [binary, ...input] = process.argv.slice(2);
const report = value => console.error(JSON.stringify(value));
let space, child, stopped, command = [];
for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(signal, () => { stopped = signal; child?.kill(signal); });

try {
  const {args, fields} = lookupOptions(input);
  const end = args.includes('--') ? args.indexOf('--') : args.length;
  let format = 'json';
  for (let i = 0; i < end; i++) {
    if (['-f', '--format'].includes(args[i])) format = args[++i];
    else if (/^(?:-f|--format)=/.test(args[i])) format = args[i].slice(args[i].indexOf('=') + 1);
  }
  if (fields && format !== 'json') throw Object.assign(new Error('Field selection requires JSON output'), {code: 'LOOKUP_FIELDS'});
  command = commandOf(args);
  const env = {...process.env};
  if (usesSpace(command)) {
    space = await openSpaceEndpoint(binary, 'lookup ' + command.slice(0, 2).join(' '));
    env.OPENCLI_CDP_ENDPOINT = space.endpoint;
  }
  child = spawn(binary, args, {env, stdio: fields ? ['inherit', 'pipe', 'inherit'] : 'inherit', shell: false});
  if (stopped) child.kill(stopped);
  let stdout = '';
  if (fields) child.stdout.setEncoding('utf8').on('data', chunk => { stdout += chunk; });
  const code = await new Promise((resolve, reject) => {
    child.on('error', reject);
    child.on('close', (status, signal) => resolve(status ?? (signal === 'SIGINT' ? 130 : signal === 'SIGHUP' ? 129 : 143)));
  });
  process.exitCode = code;
  if (fields) {
    let result;
    try { result = JSON.parse(stdout); } catch {}
    if (code === 0 && result?.ok) {
      try { result = {...result, data: project(result.data, fields)}; }
      catch (error) { result = {...result, ok: false, error: {code: error.code, message: error.message}, projection_failed: true}; process.exitCode = 1; }
      console.log(JSON.stringify(result));
    } else process.stdout.write(stdout);
  }
} catch (error) {
  report({ok: false, error: {code: error.code || 'LOOKUP_DISPATCH_FAILED', message: error.message}, outcome_unknown: false, retryable: false});
  process.exitCode = 1;
} finally {
  const receipt = await space?.close();
  if (receipt?.status === 'unavailable') report({error: {code: 'EGO_SPACE_UNAVAILABLE', message: receipt.message}, outcome_unknown: false, retryable: false});
  else if (receipt && !['closed', 'not_used'].includes(receipt.status)) report({warning: {code: 'EGO_SPACE_NOT_CLOSED', status: receipt.status, message: receipt.message}, recovery: receipt.recovery});
  if (receipt?.cookieReadBlocked && process.exitCode) report({error: {code: 'EGO_COOKIE_READ_BLOCKED',
    message: 'This command copies cookies out of the browser, which ego blocks. The page itself is still signed in, so signing in again does not help. '
      + (['whoami', 'login'].includes(command[1]) ? `Use \`auth status --site ${command[0]}\` to check the account, or ego-login.mjs to sign in.`
        : 'Its adapter has to let the page send the request.')}, retryable: false});
}
