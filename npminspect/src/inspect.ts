/** Orchestrate the registry lookup, the cache, the download, and the index. */

import { mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import semver from 'semver';
import { ArchiveError, unpackTarball } from './archive';
import {
  TARBALL_NAME,
  TREE_DIRNAME,
  cacheDir,
  fetchedVersions,
  isFetched,
  loadEntry,
  placeEntry,
  readImports,
  readTypesPackage,
  stagingDir,
  writeDiff,
  writeImports,
  writeIndex,
  writeRelease,
  writeState,
  writeTypesPackage,
  type CacheEntry,
  type CacheState,
} from './cache';
import { EXIT, NotFoundError, RuntimeError, UNPACK_RATIO, UsageError, errorText } from './config';
import { renderDiff, type Side } from './diff';
import {
  formatImports,
  importIsolated,
  parseModule,
  type Env,
  type ImportFailure,
  type ImportResult,
  type Importer,
} from './importer';
import { deprecation, renderIndex, type Contents } from './index-file';
import { findLayout, listTree } from './layout';
import {
  downloadTarball,
  exactVersion,
  fetchRelease,
  matchesDist,
  parseSpecifier,
  readDist,
  type Dist,
  type Fetch,
  type Release,
  type Specifier,
} from './registry';
import { findSymbol, formatSurface, readApi, readSurface, type TypesPackage } from './surface';
import { parseSymbol, type SymbolQuery } from './symbol';

export interface InspectOptions {
  outputDir: string;
  maxBytes: number;
  refresh?: boolean;
  fetcher?: Fetch;
  /** Look for this definition, as given to `--symbol`. */
  symbol?: string;
  /** Compare with this version, as given to `--diff`. */
  diff?: string;
  /** Install the package and import it, which runs its code. */
  runImport?: boolean;
  /** The entry point to import, as given to `--module`. */
  module?: string;
  /** The environment of the processes that `runImport` starts. */
  env?: Env;
  importer?: Importer;
  /** How a path is printed; as it is by default. */
  display?: (file: string) => string;
}

export interface InspectOutcome {
  exitCode: number;
  indexPath: string;
  /** The comparison that `diff` asks for. */
  diffPath?: string;
  /** Messages for stderr. */
  notes: string[];
  /** The matches of `symbol`. */
  lines: string[];
}

/** What to do with the files, once they are in the cache. */
interface Task {
  /** Undefined when the command promises to send no requests. */
  fetcher?: Fetch;
  query?: SymbolQuery;
  /** Read what `--diff` compares. */
  compare?: boolean;
  /** Import this entry point, `.` or `./sub`. */
  runImport?: { subpath: string; env: Env; importer: Importer };
  display: (file: string) => string;
}

async function lookUp(spec: Specifier, root: string, fetcher: Fetch): Promise<Release> {
  try {
    return await fetchRelease(spec, fetcher);
  } catch (error) {
    if (!(error instanceof RuntimeError)) throw error;
    // Never fall back to these: an old version must not pass for the wanted one.
    const cached = fetchedVersions(root, spec.name);
    if (!cached.length) throw error;
    throw new RuntimeError(
      `${error.message}\ncached versions: ${cached.join(', ')} ` +
        `(readable without network access as ${spec.name}@VERSION)`,
    );
  }
}

/** Fill `staging` with the tarball and its files, or say why there are none. */
async function fetchFiles(
  dist: Dist,
  staging: string,
  { maxBytes, fetcher = fetch }: InspectOptions,
): Promise<CacheState> {
  const maxTotal = maxBytes * UNPACK_RATIO;
  const overSize = (reason: string) => ({ status: 'metadata-only:over-size', reason });
  if (dist.unpackedSize !== undefined && dist.unpackedSize > maxTotal) {
    return overSize(`the unpacked files are ${dist.unpackedSize} bytes (max ${maxTotal})`);
  }
  const tarball = path.join(staging, TARBALL_NAME);
  const result = await downloadTarball(dist, tarball, maxBytes, fetcher);
  if ('overSize' in result) {
    await rm(tarball, { force: true });
    return overSize(result.overSize);
  }
  if (!(await matchesDist(tarball, dist))) {
    throw new RuntimeError(`the checksum of ${dist.tarball} does not match the npm registry`);
  }
  const file = `${dist.tarball.split('/').at(-1)} (${result.size} bytes)`;
  try {
    const skipped = await unpackTarball(tarball, path.join(staging, TREE_DIRNAME), maxTotal);
    const note = skipped ? `; links and special files not unpacked: ${skipped}` : '';
    return { status: 'fetched', reason: file + note };
  } catch (error) {
    if (!(error instanceof ArchiveError)) throw error;
    await rm(tarball, { force: true });
    if (error.tooLarge) return overSize(`${file} was not unpacked: ${error.message}`);
    return {
      status: 'metadata-only:unextractable',
      reason: `${file} was not unpacked: ${error.message}`,
    };
  }
}

/** Reuse or fill the cache directory of `release`, which was just looked up. */
async function store(release: Release, options: InspectOptions): Promise<CacheEntry> {
  const dir = cacheDir(options.outputDir, release.name, release.version);
  const dist = readDist(release);
  const isCurrent = async (): Promise<boolean> => {
    const entry = loadEntry(dir, release.name);
    return (
      entry !== undefined && isFetched(entry) && matchesDist(path.join(dir, TARBALL_NAME), dist)
    );
  };
  if (await isCurrent()) {
    await writeRelease(dir, release);
  } else {
    const staging = stagingDir(dir);
    await rm(staging, { recursive: true, force: true });
    await mkdir(staging, { recursive: true });
    try {
      const state = await fetchFiles(dist, staging, options);
      await writeRelease(staging, release);
      await writeState(staging, state);
      await placeEntry(staging, dir, isCurrent);
    } catch (error) {
      await rm(staging, { recursive: true, force: true });
      throw error;
    }
  }
  const entry = loadEntry(dir, release.name);
  if (entry === undefined) throw new RuntimeError(`the cache could not be read back: ${dir}`);
  return entry;
}

/**
 * Look for `@types/<name>`, once for each cached version. Without `fetcher`, only say what is
 * known. A failed request must not stop the index.
 */
async function findTypesPackage(
  { dir, release }: CacheEntry,
  fetcher: Fetch | undefined,
): Promise<TypesPackage> {
  if (release.name.startsWith('@types/')) return { state: 'none' };
  const name = `@types/${release.name.replace(/^@/, '').replace('/', '__')}`;
  let found = readTypesPackage(dir);
  if (found === undefined && fetcher) {
    try {
      // A deprecated one is an empty stub: the package has its own types by now.
      const types = await fetchRelease({ name, tag: 'latest' }, fetcher);
      found = !deprecation(types.manifest);
    } catch (error) {
      if (error instanceof NotFoundError) found = false;
      else if (!(error instanceof RuntimeError)) throw error;
    }
    if (found !== undefined) await writeTypesPackage(dir, found);
  }
  if (found === undefined) return { state: 'unchecked', name };
  return found ? { state: 'found', name } : { state: 'none' };
}

async function readContents(entry: CacheEntry, { fetcher, query, compare, display }: Task) {
  const { name } = entry.release;
  const treeDir = path.join(entry.dir, TREE_DIRNAME);
  const files = listTree(treeDir);
  const layout = findLayout(name, treeDir, files);
  const isTyped = layout.entryPoints.some((point) => point.types !== undefined);
  const input = { name, treeDir, files, entryPoints: layout.entryPoints };
  const [surface, typesPackage, search, api] = await Promise.all([
    readSurface(input),
    isTyped ? undefined : findTypesPackage(entry, fetcher),
    query && findSymbol(input, { ...query, prefix: `${display(treeDir)}/` }),
    compare ? readApi(input) : undefined,
  ]);
  const contents: Contents = {
    files,
    layout,
    surface: formatSurface(surface, typesPackage),
  };
  return { contents, search, api };
}

/** The import section, with the stored results, and why the import of this run failed. */
async function readImportSection({ dir, release }: CacheEntry, { runImport }: Task) {
  const stored = readImports(dir);
  const shown = new Map<string, ImportResult | ImportFailure>(stored);
  let error: string | undefined;
  if (runImport && !stored.has(runImport.subpath)) {
    const { subpath, env, importer } = runImport;
    const tarball = path.join(dir, TARBALL_NAME);
    const result = await importer({ tarball, name: release.name, subpath, env });
    shown.set(subpath, result);
    if ('error' in result) error = result.error;
    else await writeImports(dir, stored.set(subpath, result));
  }
  return { lines: formatImports(release.name, shown), error };
}

type Finished = InspectOutcome & { side: Side };

async function finish(entry: CacheEntry, task: Task): Promise<Finished> {
  const { release, state, dir } = entry;
  const side: Side = { entry };
  const notes: string[] = [];
  const message = deprecation(release.manifest);
  if (message) notes.push(`${release.name}@${release.version} is deprecated: ${message}`);
  if (!isFetched(entry)) {
    notes.push(`${state.status}: ${state.reason}`);
    if (task.runImport) notes.push('nothing was imported: there are no files');
    const indexPath = await writeIndex(dir, renderIndex(entry, undefined));
    return { exitCode: EXIT.metadataOnly, indexPath, notes, lines: [], side };
  }
  const { contents, search, api } = await readContents(entry, task);
  if (api) {
    side.contents = { files: contents.files, layout: contents.layout, api };
    if ('error' in api) notes.push(`the names of ${release.version} are missing: ${api.error}`);
  }
  const imports = await readImportSection(entry, task);
  contents.imports = imports.lines;
  if (imports.error !== undefined) notes.push(imports.error);
  const indexPath = await writeIndex(dir, renderIndex(entry, contents));
  const exitCode = imports.error === undefined ? EXIT.success : EXIT.importFailed;
  if (!search) return { exitCode, indexPath, notes, lines: [], side };
  if ('error' in search) {
    notes.push(`the search failed: ${search.error}`);
    return { exitCode: EXIT.runtime, indexPath, notes, lines: [], side };
  }
  notes.push(...search.notes);
  const found = search.lines.length ? EXIT.success : EXIT.symbolNotFound;
  return { exitCode: found, indexPath, notes, lines: search.lines, side };
}

/** The version in the cache, or what the registry says about it. Writes nothing. */
async function locate(spec: Specifier, options: InspectOptions): Promise<CacheEntry | Release> {
  const root = options.outputDir;
  if (spec.version !== undefined && !options.refresh) {
    const cached = loadEntry(cacheDir(root, spec.name, spec.version), spec.name);
    if (cached !== undefined && isFetched(cached)) return cached;
  }
  return lookUp(spec, root, options.fetcher ?? fetch);
}

async function complete(
  found: CacheEntry | Release,
  options: InspectOptions,
  task: Task,
): Promise<Finished> {
  if ('dir' in found) return finish(found, task);
  const fetcher = options.fetcher ?? fetch;
  return finish(await store(found, options), { ...task, fetcher });
}

async function compare(
  spec: Specifier,
  wanted: string,
  options: InspectOptions,
  task: Task,
): Promise<InspectOutcome> {
  const version = exactVersion(wanted.trim());
  if (version === undefined) {
    throw new UsageError(`--diff takes a complete version such as 1.2.3, not "${wanted}"`);
  }
  const rejectSame = (other: string | undefined): void => {
    if (other === version) {
      throw new UsageError(`--diff needs two different versions; both are ${version}`);
    }
  };
  rejectSame(spec.version);
  // Look up both before any file is written: either one can be missing on the registry.
  const first = await locate(spec, options);
  rejectSame('dir' in first ? first.release.version : first.version);
  const second = await locate({ name: spec.name, version }, options);

  const outcomes: Finished[] = [];
  // One after the other: an analysis can take much memory.
  for (const found of [first, second]) {
    outcomes.push(await complete(found, options, { ...task, compare: true }));
  }
  const [older, newer] = outcomes
    .map((outcome) => outcome.side)
    .sort((a, b) => semver.compare(a.entry.release.version, b.entry.release.version)) as [
    Side,
    Side,
  ];
  const markdown = renderDiff([older, newer], task.display);
  return {
    exitCode: outcomes.find((outcome) => outcome.exitCode)?.exitCode ?? EXIT.success,
    indexPath: outcomes[0]!.indexPath,
    diffPath: await writeDiff(older.entry, newer.entry, markdown),
    notes: outcomes.flatMap((outcome) => outcome.notes),
    lines: [],
  };
}

export async function inspect(raw: string, options: InspectOptions): Promise<InspectOutcome> {
  const spec = parseSpecifier(raw);
  const query = options.symbol === undefined ? undefined : parseSymbol(options.symbol);
  if (options.module !== undefined && !options.runImport) {
    throw new UsageError('--module needs --import');
  }
  const runImport = options.runImport && {
    subpath: parseModule(options.module ?? '.', spec.name),
    env: options.env ?? {},
    importer: options.importer ?? importIsolated,
  };
  const task: Task = {
    ...(query ? { query } : {}),
    ...(runImport ? { runImport } : {}),
    display: options.display ?? ((file) => file),
  };
  if (query && options.diff !== undefined) {
    throw new UsageError('--symbol and --diff cannot be used together');
  }
  if (runImport && (query || options.diff !== undefined)) {
    throw new UsageError('--import cannot be used with --symbol or --diff');
  }
  try {
    if (options.diff !== undefined) return await compare(spec, options.diff, options, task);
    return await complete(await locate(spec, options), options, task);
  } catch (error) {
    // A full disk or a missing permission; there is nothing more to say than the message.
    if (error instanceof Error && 'syscall' in error) throw new RuntimeError(errorText(error));
    throw error;
  }
}
