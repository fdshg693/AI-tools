/**
 * Shared constants, error types, and the layered settings.
 *
 * Every read of the process environment or of a config file is here. Resolution, highest first
 * (maintenance/docs/tool-conventions.md in the umbrella repository):
 *
 * 1. Environment variables, also when they are set to an empty string.
 * 2. `.npminspect.toml`, from the cwd up to the git root. The nearest file wins for each key.
 * 3. `config.toml` in the config home.
 * 4. Built-in defaults.
 */

import { existsSync, readFileSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { parse as parseToml } from 'smol-toml';

export const EXIT = {
  success: 0,
  runtime: 1,
  usage: 2,
  notFound: 3,
  metadataOnly: 4,
  importFailed: 5,
  symbolNotFound: 6,
} as const;

/** A failure that ends the command with one message and a fixed exit code. */
export class CliError extends Error {
  constructor(
    message: string,
    readonly exitCode: number,
  ) {
    super(message);
    this.name = new.target.name;
  }
}

export class UsageError extends CliError {
  constructor(message: string) {
    super(message, EXIT.usage);
  }
}

export class NotFoundError extends CliError {
  constructor(message: string) {
    super(message, EXIT.notFound);
  }
}

export class RuntimeError extends CliError {
  constructor(message: string) {
    super(message, EXIT.runtime);
  }
}

export const DEFAULT_OUTPUT_DIR = 'temp/npm-inspect';
export const DEFAULT_MAX_BYTES = 50_000_000;
/** A tarball may unpack to this many times the download limit. */
export const UNPACK_RATIO = 10;

export const REGISTRY_URL = 'https://registry.npmjs.org';
/** Give up when the registry sends nothing for this long. */
export const IDLE_TIMEOUT_MS = 30_000;

export const TREE_ENTRY_LIMIT = 2000;
/** UTF-8 size of the file tree section. A larger tree is folded by depth. */
export const TREE_BYTE_LIMIT = 25_000;
export const RECOMMENDED_PATH_LIMIT = 8;
/** Entry points named in the Metadata section; some packages have hundreds. */
export const SUBPATH_LIMIT = 30;

/** Source files worth searching instead of reading in full. */
export const LARGE_FILE_BYTES = 50_000;
export const LARGE_FILE_LIMIT = 10;
/** Above this average line length, a file cannot be read by line ranges. */
export const MINIFIED_BYTES_PER_LINE = 300;

/** Modules shown in the public surface, names of each, and characters of a line. */
export const SURFACE_MODULE_LIMIT = 8;
export const SURFACE_NAME_LIMIT = 200;
export const SURFACE_LINE_LIMIT = 160;
/** Names on one line: globals, modules that are not shown, and other names of a module. */
export const SURFACE_LIST_LIMIT = 100;
export const SURFACE_TIMEOUT_MS = 60_000;
export const SURFACE_MEMORY_MB = 2048;

/** Output limits of `--symbol`. */
export const SYMBOL_MATCH_LIMIT = 50;
export const SYMBOL_SIGNATURE_LIMIT = 1000;
/** Files searched for a class that is not public, to find what it inherits. */
export const SYMBOL_OWNER_FILE_LIMIT = 50;

/** Output limits of `--diff`: lines of each list, and other places named for one difference. */
export const DIFF_LIST_LIMIT = 200;
/** Lines of each list of files when the whole file is too large: names matter more. */
export const DIFF_REDUCED_FILE_LIMIT = 40;
export const DIFF_ALSO_LIMIT = 5;
/** Longer signatures are cut to the part where they start to differ. */
export const DIFF_SIGNATURE_LIMIT = 300;
export const DIFF_CONTEXT_CHARS = 60;
/** UTF-8 size of the whole file. Details go first, then the lists get shorter. */
export const DIFF_BYTE_LIMIT = 48_000;

/** Limits of `--import`. */
export const INSTALL_TIMEOUT_MS = 300_000;
export const IMPORT_TIMEOUT_MS = 60_000;
/** Dependencies must have been public for this long. */
export const DEPENDENCY_COOLDOWN_DAYS = 7;
/** The oldest pnpm that is known to follow all settings of the temporary directory. */
export const MIN_PNPM_MAJOR = 12;
export const IMPORT_REASON_LIMIT = 500;
export const IMPORT_NAME_LIMIT = 1000;

export const PROJECT_CONFIG_NAME = '.npminspect.toml';
const GLOBAL_CONFIG_NAME = 'config.toml';
const CONFIG_HOME_ENV = 'NPMINSPECT_CONFIG_HOME';

const SETTINGS = {
  output_dir: { env: 'NPMINSPECT_OUTPUT_DIR', type: 'string' },
  max_bytes: { env: 'NPMINSPECT_MAX_BYTES', type: 'number' },
} as const;
type SettingKey = keyof typeof SETTINGS;

/** What the settings depend on. Tests replace it. */
export interface Host {
  cwd: string;
  env: Record<string, string | undefined>;
  home: string;
}

export function processHost(): Host {
  return { cwd: process.cwd(), env: process.env, home: homedir() };
}

interface ConfigFile {
  path: string;
  scope: 'project' | 'global';
  values: Partial<Record<SettingKey, unknown>>;
}

interface Resolved {
  value: unknown;
  source: string;
  /** Directory for relative paths; only a project file sets it. */
  baseDir?: string;
}

export interface Settings {
  outputDir: string;
  maxBytes: number;
  gitRoot: string | undefined;
  globalConfig: string;
  configFiles: string[];
  sources: Record<SettingKey, string>;
}

/** Nearest ancestor with `.git`: a directory, or a file in a worktree. */
export function findGitRoot(start: string): string | undefined {
  for (let dir = path.resolve(start); ; dir = path.dirname(dir)) {
    if (existsSync(path.join(dir, '.git'))) return dir;
    if (path.dirname(dir) === dir) return undefined;
  }
}

function expandHome(value: string, host: Host): string {
  return value === '~' || /^~[\\/]/.test(value) ? path.join(host.home, value.slice(1)) : value;
}

export function globalConfigPath(host: Host): string {
  const own = host.env[CONFIG_HOME_ENV]?.trim();
  if (own) return path.resolve(host.cwd, expandHome(own, host), GLOBAL_CONFIG_NAME);
  const xdg = host.env.XDG_CONFIG_HOME?.trim();
  const base = xdg ? expandHome(xdg, host) : path.join(host.home, '.config');
  return path.resolve(host.cwd, base, 'npminspect', GLOBAL_CONFIG_NAME);
}

function isFile(file: string): boolean {
  return statSync(file, { throwIfNoEntry: false })?.isFile() ?? false;
}

function projectConfigPaths(cwd: string, gitRoot: string | undefined): string[] {
  const found: string[] = [];
  for (let dir = path.resolve(cwd); ; dir = path.dirname(dir)) {
    const file = path.join(dir, PROJECT_CONFIG_NAME);
    if (isFile(file)) found.push(file);
    if (gitRoot === undefined || dir === gitRoot) return found;
  }
}

function readConfig(file: string, scope: ConfigFile['scope']): ConfigFile {
  let values: Record<string, unknown>;
  try {
    values = parseToml(readFileSync(file, 'utf8'));
  } catch (error) {
    throw new UsageError(`cannot read the config file ${file}: ${errorText(error)}`);
  }
  for (const [key, value] of Object.entries(values)) {
    if (!Object.hasOwn(SETTINGS, key)) {
      const known = Object.keys(SETTINGS).join(', ');
      throw new UsageError(`unknown key "${key}" in ${file} (known keys: ${known})`);
    }
    const expected = SETTINGS[key as SettingKey].type;
    if (typeof value !== expected) {
      throw new UsageError(`"${key}" in ${file} must be a ${expected}, got ${typeof value}`);
    }
  }
  return { path: file, scope, values };
}

function parseMaxBytes({ value, source }: Resolved): number {
  if (value === undefined || (typeof value === 'string' && value.trim() === '')) {
    return DEFAULT_MAX_BYTES;
  }
  const number = typeof value === 'string' && !/^\s*\d+\s*$/.test(value) ? NaN : Number(value);
  if (!Number.isSafeInteger(number) || number <= 0) {
    throw new UsageError(
      `max_bytes must be a positive integer, got "${String(value)}" (${source})`,
    );
  }
  return number;
}

export function loadSettings(host: Host = processHost()): Settings {
  const gitRoot = findGitRoot(host.cwd);
  const globalConfig = globalConfigPath(host);
  // Read every file in reach, so that a typo is reported even when another layer wins.
  const files = projectConfigPaths(host.cwd, gitRoot).map((file) => readConfig(file, 'project'));
  if (isFile(globalConfig)) files.push(readConfig(globalConfig, 'global'));

  const resolve = (key: SettingKey): Resolved => {
    const { env } = SETTINGS[key];
    if (host.env[env] !== undefined) return { value: host.env[env], source: `env:${env}` };
    const file = files.find((candidate) => candidate.values[key] !== undefined);
    if (file === undefined) return { value: undefined, source: 'default' };
    return {
      value: file.values[key],
      source: file.path,
      // A global "temp/x" means "in each repository", so it does not anchor to its own file.
      ...(file.scope === 'project' ? { baseDir: path.dirname(file.path) } : {}),
    };
  };

  const output = resolve('output_dir');
  const maxBytes = resolve('max_bytes');
  const rawOutput = String(output.value ?? '').trim() || DEFAULT_OUTPUT_DIR;
  const base = output.baseDir ?? gitRoot ?? host.cwd;
  return {
    outputDir: path.resolve(base, expandHome(rawOutput, host)),
    maxBytes: parseMaxBytes(maxBytes),
    gitRoot,
    globalConfig,
    configFiles: files.map((file) => file.path),
    sources: { output_dir: output.source, max_bytes: maxBytes.source },
  };
}

export function describeSettings(settings: Settings, host: Host = processHost()): string[] {
  const { configFiles, globalConfig, sources } = settings;
  const missing = configFiles.includes(globalConfig) ? '' : ' (not found)';
  return [
    `cwd: ${host.cwd}`,
    `git root: ${settings.gitRoot ?? '(none)'}`,
    `global config: ${globalConfig}${missing}`,
    'config files (highest priority first):',
    ...(configFiles.length ? configFiles.map((file) => `  ${file}`) : ['  (none)']),
    `output_dir: ${settings.outputDir} (${sources.output_dir})`,
    `max_bytes: ${settings.maxBytes} (${sources.max_bytes})`,
  ];
}

/** One line for a message: the cause of a failed `fetch` is only in `cause`. */
export function errorText(error: unknown): string {
  if (!(error instanceof Error)) return oneLine(String(error));
  const cause = error.cause instanceof Error ? ` (${error.cause.message})` : '';
  return oneLine(`${error.message}${cause}`);
}

/** Registry data and file names are untrusted: keep each one on its line of the index. */
export function oneLine(text: string): string {
  return text.replace(/[\s\p{Cc}\u2028\u2029]+/gu, ' ').trim();
}
