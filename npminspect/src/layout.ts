/** Entry points, bundled type definitions, and test directories of an unpacked package. */

import { readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import { isObject, type JsonObject } from './registry';

/** One importable path of the package. File paths are relative to the tree, with `/`. */
export interface EntryPoint {
  /** `.` or `./sub`, as written in `exports`. */
  subpath: string;
  types?: string;
  /** What Node loads. */
  implementation?: string;
}

export interface Layout {
  entryPoints: EntryPoint[];
  /** Keys of `exports` that are not resolved: patterns with `*`, directories, and JSON files. */
  unresolved: string[];
}

export interface TreeFile {
  /** Relative to the tree, with `/`. */
  name: string;
  size: number;
}

const VIRTUAL_ROOT = '/v';
export const TS_LIB_DIR = '/ts-lib';
const TYPE_EXTENSION = /\.(?:[cm]?ts|tsx)$/;
const TEST_DIR_NAMES = new Set(['test', 'tests', '__tests__']);
const BUNDLED_DIR_NAME = 'node_modules';

const byCodeUnit = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

/** All files below `treeDir`, sorted by path. */
export function listTree(treeDir: string): TreeFile[] {
  const files: TreeFile[] = [];
  const visit = (dir: string, prefix: string): void => {
    for (const item of readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, item.name);
      if (item.isDirectory()) visit(full, `${prefix}${item.name}/`);
      else if (item.isFile()) files.push({ name: prefix + item.name, size: statSync(full).size });
    }
  };
  visit(treeDir, '');
  return files.sort((a, b) => byCodeUnit(a.name, b.name));
}

function directoriesOf(files: Iterable<string>): Set<string> {
  const dirs = new Set<string>();
  for (const file of files) {
    for (let end = file.lastIndexOf('/'); end > 0; end = file.lastIndexOf('/', end - 1)) {
      dirs.add(file.slice(0, end));
    }
  }
  return dirs;
}

/**
 * The file system that TypeScript sees: the package as `/v/node_modules/<name>`, and the standard
 * library of TypeScript itself. With the real one, it would also find the `node_modules`
 * directories above the cache, and the result would depend on where the command runs.
 *
 * It answers from the list of files, so names are case-sensitive on every disk.
 */
export class PackageHost implements ts.ModuleResolutionHost {
  readonly root: string;
  readonly useCaseSensitiveFileNames = true;
  private readonly files = new Map<string, string>();
  private readonly dirs: Set<string>;

  constructor(name: string, treeDir: string, files: readonly TreeFile[]) {
    this.root = `${VIRTUAL_ROOT}/node_modules/${name}`;
    for (const file of files) {
      this.files.set(`${this.root}/${file.name}`, path.join(treeDir, file.name));
    }
    const libDir = path.dirname(ts.getDefaultLibFilePath({}));
    for (const lib of readdirSync(libDir)) {
      if (/^lib\..*d\.ts$/.test(lib))
        this.files.set(`${TS_LIB_DIR}/${lib}`, path.join(libDir, lib));
    }
    this.dirs = directoriesOf(this.files.keys());
  }

  fileExists = (file: string): boolean => this.files.has(file);

  readFile = (file: string): string | undefined => {
    const real = this.files.get(file);
    return real === undefined ? undefined : ts.sys.readFile(real);
  };

  directoryExists = (dir: string): boolean => this.dirs.has(dir.replace(/\/$/, ''));

  getCurrentDirectory = (): string => VIRTUAL_ROOT;

  realpath = (file: string): string => file;

  /** The path in the tree, or undefined for a file outside the package. */
  toTreePath(file: string): string | undefined {
    return file.startsWith(`${this.root}/`) ? file.slice(this.root.length + 1) : undefined;
  }
}

export const RESOLUTION_OPTIONS: ts.CompilerOptions = {
  module: ts.ModuleKind.NodeNext,
  moduleResolution: ts.ModuleResolutionKind.NodeNext,
  target: ts.ScriptTarget.ESNext,
  types: [],
};

/** The type definitions for an import of `subpath`, or else for a `require`. */
function createTypeResolver(name: string, host: PackageHost) {
  const cache = ts.createModuleResolutionCache(VIRTUAL_ROOT, (file) => file, RESOLUTION_OPTIONS);
  return (subpath: string): string | undefined => {
    const specifier = name + subpath.slice(1);
    for (const [importer, mode] of [
      ['index.mts', ts.ModuleKind.ESNext],
      ['index.cts', ts.ModuleKind.CommonJS],
    ] as const) {
      const { resolvedModule } = ts.resolveModuleName(
        specifier,
        `${VIRTUAL_ROOT}/${importer}`,
        RESOLUTION_OPTIONS,
        host,
        cache,
        undefined,
        mode,
      );
      const file = resolvedModule && host.toTreePath(resolvedModule.resolvedFileName);
      if (file !== undefined && TYPE_EXTENSION.test(file)) return file;
    }
    return undefined;
  };
}

/** Follow `exports` as Node does. `null` means that the path is blocked. */
function resolveTarget(
  target: unknown,
  conditions: ReadonlySet<string>,
  exists: (file: string) => boolean,
): string | null | undefined {
  if (target === null) return null;
  if (typeof target === 'string') {
    if (!target.startsWith('./')) return undefined;
    const file = path.posix.normalize(target);
    return exists(file) && !TYPE_EXTENSION.test(file) ? file : undefined;
  }
  const options = Array.isArray(target)
    ? target
    : isObject(target)
      ? Object.entries(target).flatMap(([key, value]) => (conditions.has(key) ? [value] : []))
      : [];
  for (const option of options) {
    const found = resolveTarget(option, conditions, exists);
    if (found !== undefined && (found !== null || !Array.isArray(target))) return found;
  }
  return undefined;
}

const IMPORT_CONDITIONS = new Set(['node', 'import', 'default']);
const REQUIRE_CONDITIONS = new Set(['node', 'require', 'default']);

function resolveMain(manifest: JsonObject, exists: (file: string) => boolean): string | undefined {
  const main = typeof manifest.main === 'string' ? path.posix.normalize(manifest.main) : '';
  const bases = main && main !== '.' ? [main.replace(/\/$/, '')] : [];
  const candidates = bases.flatMap((base) => [
    base,
    `${base}.js`,
    `${base}.json`,
    `${base}.node`,
    `${base}/index.js`,
  ]);
  return [...candidates, 'index.js'].find((file) => exists(file) && !TYPE_EXTENSION.test(file));
}

/** The keys of `exports`, or only `.` when it has no subpaths. */
export function exportTargets(manifest: JsonObject): Map<string, unknown> {
  const { exports } = manifest;
  if (isObject(exports) && Object.keys(exports).some((key) => key.startsWith('.'))) {
    return new Map(Object.entries(exports).filter(([key]) => key.startsWith('.')));
  }
  return new Map([['.', exports]]);
}

export function readManifest(treeDir: string): JsonObject {
  try {
    const text = readFileSync(path.join(treeDir, 'package.json'), 'utf8').replace(/^\uFEFF/, '');
    const manifest: unknown = JSON.parse(text);
    return isObject(manifest) ? manifest : {};
  } catch {
    return {};
  }
}

export function findLayout(name: string, treeDir: string, files: readonly TreeFile[]): Layout {
  const manifest = readManifest(treeDir);
  const names = new Set(files.map((file) => file.name));
  const exists = (file: string): boolean => names.has(file);
  const typesOf = createTypeResolver(name, new PackageHost(name, treeDir, files));
  const hasExports = manifest.exports !== undefined && manifest.exports !== null;

  const layout: Layout = { entryPoints: [], unresolved: [] };
  for (const [subpath, target] of exportTargets(manifest)) {
    if (target === null && hasExports) continue;
    if (/\*|\/$|\.json$/.test(subpath)) {
      layout.unresolved.push(subpath);
      continue;
    }
    const implementation = hasExports
      ? (resolveTarget(target, IMPORT_CONDITIONS, exists) ??
        resolveTarget(target, REQUIRE_CONDITIONS, exists))
      : resolveMain(manifest, exists);
    const types = typesOf(subpath);
    layout.entryPoints.push({
      subpath,
      ...(types === undefined ? {} : { types }),
      ...(implementation ? { implementation } : {}),
    });
  }
  // `.` first; the rest stays in the order of the manifest.
  layout.entryPoints.sort((a, b) => Number(b.subpath === '.') - Number(a.subpath === '.'));
  return layout;
}

/**
 * The outermost directory of tests or bundled dependencies that contains `file`, if the index
 * should fold it. A test directory that holds an entry point is kept.
 */
export function foldableDir(file: string, layout: Layout): string | undefined {
  const parts = file.split('/');
  for (let end = 1; end < parts.length; end++) {
    const last = parts[end - 1]!;
    const dir = `${parts.slice(0, end).join('/')}/`;
    if (last === BUNDLED_DIR_NAME) return dir;
    const isEntry = layout.entryPoints.some(
      (entry) => entry.types?.startsWith(dir) || entry.implementation?.startsWith(dir),
    );
    if (TEST_DIR_NAMES.has(last) && !isEntry) return dir;
  }
  return undefined;
}
