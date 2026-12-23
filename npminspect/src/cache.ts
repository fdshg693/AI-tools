/** Cache layout, the completion marker, and safe replacement of files and directories. */

import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { mkdir, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import semver from 'semver';
import { isImportResult, type ImportResult } from './importer';
import { exactVersion, isObject, type Release } from './registry';

export const INDEX_NAME = 'index.md';
export const TREE_DIRNAME = 'tree';
const DIFF_DIRNAME = 'diff';
export const TARBALL_NAME = 'package.tgz';
const RELEASE_NAME = 'registry.json';
const TYPES_PACKAGE_NAME = 'types-package.json';
const IMPORTS_NAME = 'imports.json';
/** Written last, so it also marks the directory as complete. */
const STATE_NAME = '.complete';

export interface CacheState {
  /** `fetched`, or `metadata-only:<cause>`. */
  status: string;
  reason: string;
}

export interface CacheEntry {
  dir: string;
  state: CacheState;
  release: Release;
}

export function isFetched(entry: CacheEntry): boolean {
  return entry.state.status === 'fetched';
}

export function cacheDir(root: string, name: string, version: string): string {
  return path.join(root, ...name.split('/'), version);
}

export function stagingDir(finalDir: string): string {
  return `${finalDir}.tmp-${process.pid}`;
}

function readJson(file: string): Record<string, unknown> | undefined {
  try {
    const value: unknown = JSON.parse(readFileSync(file, 'utf8'));
    return isObject(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

/** The complete cache entry in `dir`, or undefined when anything in it is missing or broken. */
export function loadEntry(dir: string, name: string): CacheEntry | undefined {
  const state = readJson(path.join(dir, STATE_NAME));
  const release = readJson(path.join(dir, RELEASE_NAME));
  if (typeof state?.status !== 'string' || typeof state.reason !== 'string') return undefined;
  if (
    // Names that differ only in case share a directory on some disks.
    release?.name !== name ||
    typeof release.version !== 'string' ||
    typeof release.checkedAt !== 'string' ||
    !isObject(release.manifest)
  ) {
    return undefined;
  }
  const entry: CacheEntry = {
    dir,
    state: { status: state.status, reason: state.reason },
    release: release as unknown as Release,
  };
  return isFetched(entry) && !existsSync(path.join(dir, TREE_DIRNAME)) ? undefined : entry;
}

/** Versions of `name` whose files are here, oldest first. */
export function fetchedVersions(root: string, name: string): string[] {
  const parent = path.dirname(cacheDir(root, name, '0.0.0'));
  if (!existsSync(parent)) return [];
  return readdirSync(parent)
    .filter((version) => {
      // Working directories such as `1.0.0-a.tmp-12` also look like versions.
      if (exactVersion(version) !== version) return false;
      const entry = loadEntry(path.join(parent, version), name);
      return entry?.release.version === version && isFetched(entry);
    })
    .sort(semver.compare);
}

const RENAME_WAITS_MS = [10, 20, 50, 100, 200, 500, 1000];
const LOCK_CODES = new Set(['EPERM', 'EACCES', 'EBUSY']);

export type Rename = (source: string, target: string) => Promise<void>;

function errorCode(error: unknown): string {
  return String((error as NodeJS.ErrnoException).code);
}

/**
 * Rename, waiting out short locks. Windows refuses while a file is open, and file watchers open
 * new files briefly.
 */
async function renameWithRetry(
  source: string,
  target: string,
  { targetMayExist, renamer }: { targetMayExist: boolean; renamer: Rename },
): Promise<void> {
  for (const wait of RENAME_WAITS_MS) {
    try {
      await renamer(source, target);
      return;
    } catch (error) {
      if (!LOCK_CODES.has(errorCode(error))) throw error;
      // Windows gives the same codes for a directory that is already there.
      if (!targetMayExist && existsSync(target)) throw error;
      await sleep(wait);
    }
  }
  await renamer(source, target);
}

/** Readers see the old or the new content, never a part. The last writer wins. */
async function writeAtomic(file: string, content: string): Promise<void> {
  const temporary = `${file}.tmp-${process.pid}`;
  try {
    await writeFile(temporary, content);
    await renameWithRetry(temporary, file, { targetMayExist: true, renamer: rename });
  } catch (error) {
    await rm(temporary, { force: true });
    throw error;
  }
}

export async function writeRelease(dir: string, release: Release): Promise<void> {
  await writeAtomic(path.join(dir, RELEASE_NAME), `${JSON.stringify(release, null, 2)}\n`);
}

/** Whether `@types/<name>` exists; undefined when nobody asked yet. */
export function readTypesPackage(dir: string): boolean | undefined {
  const found = readJson(path.join(dir, TYPES_PACKAGE_NAME))?.found;
  return typeof found === 'boolean' ? found : undefined;
}

export async function writeTypesPackage(dir: string, found: boolean): Promise<void> {
  await writeAtomic(path.join(dir, TYPES_PACKAGE_NAME), `${JSON.stringify({ found })}\n`);
}

/** The successful results of `--import`, by entry point (`.` or `./sub`). */
export function readImports(dir: string): Map<string, ImportResult> {
  const found = Object.entries(readJson(path.join(dir, IMPORTS_NAME)) ?? {});
  return new Map(found.filter((item): item is [string, ImportResult] => isImportResult(item[1])));
}

export async function writeImports(
  dir: string,
  results: ReadonlyMap<string, ImportResult>,
): Promise<void> {
  const content = JSON.stringify(Object.fromEntries(results), null, 2);
  await writeAtomic(path.join(dir, IMPORTS_NAME), `${content}\n`);
}

export async function writeState(dir: string, state: CacheState): Promise<void> {
  await writeAtomic(path.join(dir, STATE_NAME), `${JSON.stringify(state, null, 2)}\n`);
}

export async function writeIndex(dir: string, markdown: string): Promise<string> {
  const file = path.join(dir, INDEX_NAME);
  await writeAtomic(file, markdown);
  return file;
}

/** Write the comparison of two versions next to their directories. */
export async function writeDiff(older: CacheEntry, newer: CacheEntry, markdown: string) {
  const dir = path.join(path.dirname(newer.dir), DIFF_DIRNAME);
  await mkdir(dir, { recursive: true });
  const file = path.join(dir, `${older.release.version}..${newer.release.version}.md`);
  await writeAtomic(file, markdown);
  return file;
}

/**
 * Move the finished `staging` to `finalDir`.
 *
 * What is at `finalDir` is replaced, and put back if that fails. But when `isCurrent` accepts it,
 * another process stored the same package in the meantime: then that one stays, and `staging` is
 * removed.
 */
export async function placeEntry(
  staging: string,
  finalDir: string,
  isCurrent: () => Promise<boolean>,
  renamer: Rename = rename,
): Promise<void> {
  const move = (source: string, target: string) =>
    renameWithRetry(source, target, { targetMayExist: false, renamer });
  const backup = `${finalDir}.old-${process.pid}`;
  // Another process can put a directory here between a check and the rename, so check again.
  for (let attempt = 1; ; attempt++) {
    if (existsSync(finalDir)) {
      if (await isCurrent()) {
        await rm(staging, { recursive: true, force: true });
        break;
      }
      await rm(backup, { recursive: true, force: true });
      try {
        await move(finalDir, backup);
      } catch (error) {
        // Gone: another process is replacing it too.
        if (errorCode(error) !== 'ENOENT') throw error;
      }
    }
    try {
      await move(staging, finalDir);
      break;
    } catch (error) {
      if (existsSync(finalDir) && attempt < 3) continue;
      if (!existsSync(finalDir) && existsSync(backup)) await move(backup, finalDir);
      throw error;
    }
  }
  // The new entry is in place; a leftover that is still open somewhere does no harm.
  await rm(backup, { recursive: true, force: true }).catch(() => undefined);
}
