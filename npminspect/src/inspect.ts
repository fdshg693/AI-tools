/** Orchestrate the registry lookup, the cache, the download, and the index. */

import { mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import { ArchiveError, unpackTarball } from './archive';
import {
  TARBALL_NAME,
  TREE_DIRNAME,
  cacheDir,
  fetchedVersions,
  isFetched,
  loadEntry,
  placeEntry,
  stagingDir,
  writeIndex,
  writeRelease,
  writeState,
  type CacheEntry,
  type CacheState,
} from './cache';
import { EXIT, RuntimeError, UNPACK_RATIO, errorText } from './config';
import { deprecation, renderIndex } from './index-file';
import {
  downloadTarball,
  fetchRelease,
  matchesDist,
  parseSpecifier,
  readDist,
  type Dist,
  type Fetch,
  type Release,
  type Specifier,
} from './registry';

export interface InspectOptions {
  outputDir: string;
  maxBytes: number;
  refresh?: boolean;
  fetcher?: Fetch;
}

export interface InspectOutcome {
  exitCode: number;
  indexPath: string;
  /** Messages for stderr. */
  notes: string[];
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

async function finish(entry: CacheEntry): Promise<InspectOutcome> {
  const { release, state, dir } = entry;
  const notes: string[] = [];
  const message = deprecation(release.manifest);
  if (message) notes.push(`${release.name}@${release.version} is deprecated: ${message}`);
  if (!isFetched(entry)) notes.push(`${state.status}: ${state.reason}`);
  return {
    exitCode: isFetched(entry) ? EXIT.success : EXIT.metadataOnly,
    indexPath: await writeIndex(dir, renderIndex(entry)),
    notes,
  };
}

export async function inspect(raw: string, options: InspectOptions): Promise<InspectOutcome> {
  const spec = parseSpecifier(raw);
  const root = options.outputDir;
  try {
    if (spec.version !== undefined && !options.refresh) {
      const cached = loadEntry(cacheDir(root, spec.name, spec.version), spec.name);
      if (cached !== undefined && isFetched(cached)) return await finish(cached);
    }
    const release = await lookUp(spec, root, options.fetcher ?? fetch);
    return await finish(await store(release, options));
  } catch (error) {
    // A full disk or a missing permission; there is nothing more to say than the message.
    if (error instanceof Error && 'syscall' in error) throw new RuntimeError(errorText(error));
    throw error;
  }
}
