/** Unpack a package tarball for reading. Nothing in it is ever run. */

import { createReadStream, existsSync } from 'node:fs';
import { mkdir, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { createGunzip } from 'node:zlib';
import { entries } from 'tar';
import { errorText, oneLine } from './config';

/** The tarball cannot be unpacked completely and safely. */
export class ArchiveError extends Error {
  constructor(
    message: string,
    readonly tooLarge = false,
  ) {
    super(message);
  }
}

const FILE_TYPES = new Set(['File', 'OldFile', 'ContiguousFile']);
const DIRECTORY_TYPES = new Set(['Directory', 'GNUDumpDir']);
// `a:b` would silently write to a stream of `a`, and Windows drops a trailing dot or space.
const BAD_ON_WINDOWS = /[<>:"|?*\p{Cc}]|[. ]$|^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)/iu;

/** Stop a gzip bomb that hides its size in headers instead of in the files. */
async function* gunzipLimited(archive: string, limit: number): AsyncGenerator<Uint8Array> {
  const source = createReadStream(archive);
  const gunzip = createGunzip();
  source.on('error', (error) => gunzip.destroy(error));
  let total = 0;
  try {
    for await (const chunk of source.pipe(gunzip)) {
      total += (chunk as Buffer).length;
      if (total > limit) throw new ArchiveError('the decompressed archive is too large', true);
      yield chunk as Buffer;
    }
  } finally {
    source.destroy();
  }
}

/** `name` without the top-level directory, whatever that is called; undefined for nothing. */
function innerName(name: string, windows: boolean): string | undefined {
  const parts = name.split('/').filter((part) => part !== '' && part !== '.');
  if (name.startsWith('/') || /^[a-z]:/i.test(name) || parts.includes('..')) {
    throw new ArchiveError(`"${oneLine(name)}" points outside the archive`);
  }
  const inner = parts.slice(1);
  if (windows && inner.some((part) => BAD_ON_WINDOWS.test(part))) {
    throw new ArchiveError(`"${oneLine(name)}" is not a possible file name on Windows`);
  }
  return inner.join('/') || undefined;
}

/**
 * Unpack `archive` into the new directory `dest`. Returns the number of links and special files
 * that were left out. On failure `dest` is removed.
 */
export async function unpackTarball(
  archive: string,
  dest: string,
  maxTotal: number,
  windows = process.platform === 'win32',
): Promise<number> {
  const written = new Set<string>();
  let skipped = 0;
  let total = 0;
  // Headers and padding come on top of the file sizes.
  const input = gunzipLimited(archive, 2 * maxTotal + 1024 * 1024);
  try {
    await mkdir(dest, { recursive: true });
    // Without `strict`, broken entries only cause warnings and are left out.
    const options = { strict: true, platform: windows ? 'win32' : 'posix' } as const;
    for await (const entry of entries(input, options)) {
      if (DIRECTORY_TYPES.has(entry.type)) continue;
      if (!FILE_TYPES.has(entry.type)) {
        skipped++;
        continue;
      }
      const inner = innerName(entry.path, windows);
      if (inner === undefined) continue;
      total += entry.size;
      if (total > maxTotal) {
        throw new ArchiveError(`the unpacked files exceed ${maxTotal} bytes`, true);
      }
      const target = path.join(dest, inner);
      // An archive may repeat a name. A different name for an existing file means that this disk
      // ignores case, and writing would lose one of the two.
      if (!written.has(inner) && existsSync(target)) {
        throw new ArchiveError(`"${oneLine(inner)}" differs from another file only in case`);
      }
      written.add(inner);
      await mkdir(path.dirname(target), { recursive: true });
      await writeFile(target, entry.body as unknown as AsyncIterable<Uint8Array>);
    }
    if (!written.size) throw new ArchiveError('the archive has no files');
  } catch (error) {
    await rm(dest, { recursive: true, force: true });
    if (error instanceof ArchiveError) throw error;
    throw new ArchiveError(errorText(error));
  }
  return skipped;
}
