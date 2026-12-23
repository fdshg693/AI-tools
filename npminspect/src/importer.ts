/**
 * `--import`: install a package with its dependencies in a temporary directory, import it in a
 * child process, and list the names that exist at run time.
 *
 * This runs code of the package and of its dependencies with the permissions of the user. Only
 * `node_modules` and the pnpm store are separate. Install scripts never run.
 */

import { spawn, type ChildProcess } from 'node:child_process';
import { existsSync, rmSync } from 'node:fs';
import { copyFile, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import {
  DEPENDENCY_COOLDOWN_DAYS,
  IMPORT_NAME_LIMIT,
  IMPORT_REASON_LIMIT,
  IMPORT_TIMEOUT_MS,
  INSTALL_TIMEOUT_MS,
  MIN_PNPM_MAJOR,
  REGISTRY_URL,
  UsageError,
  errorText,
  oneLine,
} from './config';
import { isObject } from './registry';

export type Env = Record<string, string | undefined>;

export interface ImportResult {
  /** The Node.js version that ran the import. */
  node: string;
  /** Keys of the module namespace. */
  names: string[];
  /** Keys of `module.exports`, for a CommonJS module. */
  defaultNames?: string[];
}

export interface ImportFailure {
  error: string;
}

export interface ImportRequest {
  tarball: string;
  /** The package name. */
  name: string;
  /** `.` or `./sub`. */
  subpath: string;
  env: Env;
}

export type Importer = (request: ImportRequest) => Promise<ImportResult | ImportFailure>;

export interface ImportTimeouts {
  installMs: number;
  importMs: number;
}

const WINDOWS = process.platform === 'win32';
const RESULT_NAME = 'result.json';
const RUNNER_NAME = 'runner.mjs';

/**
 * Runs in the child process. The result goes to a file, because the package can print anything.
 * `require` resolves what `import` cannot, such as `lodash/fp`, or an entry only for `require`.
 */
const RUNNER = `import { statSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

const [specifier, output] = process.argv.slice(2);
const require = createRequire(import.meta.url);
const finish = (result) => {
  writeFileSync(output, JSON.stringify(result));
  process.exit(0);
};
const fail = (error) => {
  let text = 'unknown error';
  try {
    text = error instanceof Error ? error.name + ': ' + error.message : String(error);
  } catch {}
  finish({ error: text });
};
process.on('uncaughtException', fail);

let target = specifier;
try {
  const url = import.meta.resolve(specifier);
  if (!statSync(fileURLToPath(url)).isFile()) throw new Error();
  target = url;
} catch {
  try {
    target = pathToFileURL(require.resolve(specifier)).href;
  } catch {}
}
try {
  const namespace = await import(target);
  const keys = Object.keys(namespace);
  const isCommonJs =
    keys.includes('module.exports') ||
    (target.startsWith('file:') && require.cache[fileURLToPath(target)] !== undefined);
  const value = namespace.default;
  const hasKeys = (typeof value === 'object' && value !== null) || typeof value === 'function';
  finish({
    node: process.version,
    names: keys.filter((key) => key !== 'module.exports'),
    ...(isCommonJs && { defaultNames: hasKeys && !Array.isArray(value) ? Object.keys(value) : [] }),
  });
} catch (error) {
  fail(error);
}
`;

/** `.` or `./sub` for what `--module` takes: that form, or what an import statement has. */
export function parseModule(text: string, name: string): string {
  const subpath =
    text === name ? '.' : text.startsWith(`${name}/`) ? `.${text.slice(name.length)}` : text;
  const segments = subpath.split('/').slice(1);
  const isValid =
    subpath === '.' ||
    (/^\.\/[^\s\\]+$/.test(subpath) &&
      segments.every((part) => part !== '' && part !== '.' && part !== '..'));
  if (!isValid) {
    throw new UsageError(
      `"${oneLine(text)}" is not an entry point: use ".", "./sub", or "${name}/sub"`,
    );
  }
  return subpath;
}

const specifierOf = (name: string, subpath: string): string => name + subpath.slice(1);

/** Without the pnpm and npm settings, which would win over those of the temporary directory. */
export function installEnv(env: Env): Env {
  return Object.fromEntries(Object.entries(env).filter(([key]) => !/^p?npm_config_/i.test(key)));
}

/** Also without what makes Node.js load other code. */
function importEnv(env: Env): Env {
  return Object.fromEntries(
    Object.entries(installEnv(env)).filter(([key]) => !/^node_(?:options|path)$/i.test(key)),
  );
}

export function findPnpm(env: Env): string | undefined {
  const search = Object.entries(env).find(([key]) => key.toUpperCase() === 'PATH')?.[1] ?? '';
  const names = WINDOWS ? ['pnpm.exe', 'pnpm.cmd'] : ['pnpm'];
  return search
    .split(path.delimiter)
    .filter((dir) => path.isAbsolute(dir))
    .flatMap((dir) => names.map((name) => path.join(dir, name)))
    .find((file) => existsSync(file));
}

/** pnpm reads this before `.npmrc` and the global settings. JSON is valid YAML. */
function workspaceSettings(dir: string): string {
  return JSON.stringify({
    packages: [],
    registries: { default: `${REGISTRY_URL}/` },
    minimumReleaseAge: DEPENDENCY_COOLDOWN_DAYS * 24 * 60,
    ignoreScripts: true,
    // With hard links to the store of the user, the imported code could change that store.
    storeDir: path.join(dir, 'store'),
    cacheDir: path.join(dir, 'cache'),
    packageImportMethod: 'copy',
  });
}

/** Stop a child with everything it started. */
function killTree(child: ChildProcess): void {
  if (child.pid === undefined) return;
  if (WINDOWS) {
    spawn('taskkill', ['/T', '/F', '/PID', String(child.pid)], {
      stdio: 'ignore',
      windowsHide: true,
    }).on('error', () => child.kill());
    return;
  }
  try {
    // The child leads its own process group.
    process.kill(-child.pid, 'SIGKILL');
  } catch {
    // Nothing is left of it.
  }
}

interface Finished {
  /** Undefined when the child ran too long or did not start. */
  code?: number | null;
  output: string;
  error?: string;
}

interface RunOptions {
  cwd: string;
  env: Env;
  timeoutMs: number;
  capture: boolean;
  onStart: (child: ChildProcess) => void;
}

function runChild(
  file: string,
  args: readonly string[],
  { cwd, env, timeoutMs, capture, onStart }: RunOptions,
): Promise<Finished> {
  // Node.js starts a .cmd file only through the shell. All arguments are constants there.
  const shell = file.endsWith('.cmd');
  return new Promise((resolve) => {
    let output = '';
    let error: string | undefined;
    const command = shell ? [`"${file}"`, ...args].join(' ') : file;
    const child = spawn(command, shell ? [] : args, {
      cwd,
      env,
      shell,
      detached: !WINDOWS,
      windowsHide: true,
      stdio: ['ignore', capture ? 'pipe' : 'ignore', capture ? 'pipe' : 'ignore'],
    });
    onStart(child);
    for (const stream of [child.stdout, child.stderr]) {
      stream?.setEncoding('utf8').on('data', (text: string) => (output += text));
    }
    const timer = setTimeout(() => {
      error = `timed out after ${timeoutMs / 1000} seconds`;
      killTree(child);
    }, timeoutMs);
    const finish = (result: Finished) => {
      clearTimeout(timer);
      resolve(result);
    };
    child.once('error', (cause) =>
      finish({ output, error: `could not start: ${errorText(cause)}` }),
    );
    child.once('close', (code) => {
      // What the package left running would outlive the command.
      if (!WINDOWS) killTree(child);
      finish(error === undefined ? { code, output } : { output, error });
    });
  });
}

function shorten(text: string): string {
  const line = oneLine(text);
  return line.length <= IMPORT_REASON_LIMIT ? line : `${line.slice(0, IMPORT_REASON_LIMIT - 1)}…`;
}

/** The message of pnpm on one line, without the progress lines before it. */
export function installError({ code, output, error }: Finished): string {
  if (error !== undefined) return error;
  const start = output.search(/(?:Error: )?\[?ERR_/);
  const message = shorten(start < 0 ? output : output.slice(start)) || `exit code ${code}`;
  if (!output.includes('ERR_PNPM_NO_MATURE_MATCHING_VERSION')) return message;
  return shorten(
    `a dependency was published less than ${DEPENDENCY_COOLDOWN_DAYS} days ago; ` +
      `try an older version of the package (${message})`,
  );
}

const isNames = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === 'string');

export function isImportResult(value: unknown): value is ImportResult {
  return (
    isObject(value) &&
    typeof value.node === 'string' &&
    isNames(value.names) &&
    (value.defaultNames === undefined || isNames(value.defaultNames))
  );
}

/** Never rejects because of the package; only when the temporary directory cannot be used. */
export async function importIsolated(
  { tarball, name, subpath, env }: ImportRequest,
  timeouts: ImportTimeouts = {
    installMs: INSTALL_TIMEOUT_MS,
    importMs: IMPORT_TIMEOUT_MS,
  },
): Promise<ImportResult | ImportFailure> {
  const pnpm = findPnpm(env);
  if (pnpm === undefined) return { error: 'pnpm was not found on PATH; --import needs it' };

  // Not in the repository: pnpm would take the directory for a part of its workspace.
  const dir = await mkdtemp(path.join(tmpdir(), 'npminspect-import-'));
  let current: ChildProcess | undefined;
  const onStart = (child: ChildProcess) => (current = child);
  const onSignal = () => {
    if (current) killTree(current);
    try {
      rmSync(dir, { recursive: true, force: true });
    } catch {
      // Still in use; the system cleans its temporary directory.
    }
    process.exit(130);
  };
  process.once('SIGINT', onSignal);
  process.once('SIGTERM', onSignal);
  try {
    await writeFile(path.join(dir, 'package.json'), '{"private":true}\n');
    await writeFile(path.join(dir, 'pnpm-workspace.yaml'), workspaceSettings(dir));
    await copyFile(tarball, path.join(dir, 'package.tgz'));
    const install = {
      cwd: dir,
      env: installEnv(env),
      timeoutMs: timeouts.installMs,
      capture: true,
      onStart,
    };

    // An older pnpm would ignore settings that it does not know, such as the release age.
    const version = await runChild(pnpm, ['--version'], install);
    const major = /^(\d+)\.\d+\.\d+/m.exec(version.output)?.[1];
    if (version.code !== 0 || major === undefined) {
      return { error: `pnpm --version failed: ${installError(version)}` };
    }
    if (Number(major) < MIN_PNPM_MAJOR) {
      return {
        error: `--import needs pnpm ${MIN_PNPM_MAJOR} or later, not ${major}`,
      };
    }
    const installed = await runChild(pnpm, ['add', './package.tgz', '--ignore-scripts'], install);
    if (installed.code !== 0) return { error: `the install failed: ${installError(installed)}` };

    const specifier = specifierOf(name, subpath);
    const failed = (reason: string) => ({
      error: `the import of ${specifier} failed: ${shorten(reason)}`,
    });
    const resultFile = path.join(dir, RESULT_NAME);
    await writeFile(path.join(dir, RUNNER_NAME), RUNNER);
    const { code, error } = await runChild(
      process.execPath,
      [path.join(dir, RUNNER_NAME), specifier, resultFile],
      {
        cwd: dir,
        env: importEnv(env),
        timeoutMs: timeouts.importMs,
        capture: false,
        onStart,
      },
    );
    if (error !== undefined) return failed(error);
    let result: unknown;
    try {
      result = JSON.parse(await readFile(resultFile, 'utf8'));
    } catch {
      return failed(`Node.js stopped with exit code ${code} before the import finished`);
    }
    if (isObject(result) && typeof result.error === 'string') return failed(result.error);
    return isImportResult(result) ? result : failed('the result cannot be read');
  } finally {
    process.off('SIGINT', onSignal);
    process.off('SIGTERM', onSignal);
    // Windows can hold files of a process that just ended.
    await rm(dir, {
      recursive: true,
      force: true,
      maxRetries: 5,
      retryDelay: 200,
    }).catch(() => undefined);
  }
}

function namesLine(label: string, names: readonly string[]): string {
  const shown = names.slice(0, IMPORT_NAME_LIMIT).map((name) => `\`${oneLine(name)}\``);
  const rest = names.length - shown.length;
  const list = shown.length ? `: ${shown.join(', ')}` : '';
  return `- ${label}: ${names.length}${list}${rest > 0 ? ` (${rest} more)` : ''}`;
}

/** Lines of the Import section; none when there is nothing to show. */
export function formatImports(
  name: string,
  results: ReadonlyMap<string, ImportResult | ImportFailure>,
): string[] {
  return [...results].flatMap(([subpath, result], index) => {
    const lines = [...(index ? [''] : []), `### ${oneLine(specifierOf(name, subpath))}`, ''];
    if ('error' in result) return [...lines, `- Failed: ${oneLine(result.error)}`];
    const { node, names, defaultNames } = result;
    lines.push(`- Node.js: ${oneLine(node)}`, namesLine('Names', names));
    if (defaultNames) {
      const known = new Set(names);
      const rest = defaultNames.filter((item) => !known.has(item));
      lines.push(namesLine('Names only in `default` (`module.exports`)', rest));
    }
    return lines;
  });
}
