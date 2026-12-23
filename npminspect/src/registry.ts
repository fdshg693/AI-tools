/** Package specifiers, and requests to the npm registry. */

import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { open } from 'node:fs/promises';
import {
  IDLE_TIMEOUT_MS,
  NotFoundError,
  REGISTRY_URL,
  RuntimeError,
  UsageError,
  errorText,
  oneLine,
} from './config';

export interface Specifier {
  name: string;
  /** An exact version without `+build`, or undefined for a dist-tag. */
  version?: string;
  tag?: string;
}

export type JsonObject = Record<string, unknown>;

/** What the registry said about one version, and when. */
export interface Release {
  checkedAt: string;
  name: string;
  version: string;
  manifest: JsonObject;
}

export interface Dist {
  tarball: string;
  integrity?: string;
  shasum?: string;
  unpackedSize?: number;
}

export type Fetch = (url: string, init: RequestInit) => Promise<Response>;

const NAME = /^(?:@[a-z0-9~-][\w.~-]*\/)?[a-z0-9~-][\w.~-]*$/i;
const PRERELEASE = String.raw`(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?`;
const VERSION = new RegExp(String.raw`^(\d+\.\d+\.\d+${PRERELEASE})(?:\+[0-9A-Za-z.-]+)?$`);
const TAG = /^[a-z][\w.-]*$/i;
/** `v1`, `v1.2.3`, and `x` are ranges for npm, so they cannot be dist-tags. */
const RANGE_LIKE_TAG = /^(?:v\d+|x)(?:\.|$)/i;

export function isObject(value: unknown): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** The version without `+build`, or undefined if it is not a complete version. */
export function exactVersion(text: string): string | undefined {
  return VERSION.exec(text)?.[1];
}

export function parseSpecifier(raw: string): Specifier {
  const text = raw.trim();
  const form = 'pass NAME, NAME@VERSION, or NAME@TAG';
  if (!text) throw new UsageError(`the package name is empty; ${form}`);
  // A leading @ starts a scope.
  const at = text.indexOf('@', 1);
  const name = at === -1 ? text : text.slice(0, at);
  if (!NAME.test(name)) {
    throw new UsageError(`"${oneLine(text)}" is not an npm package name; ${form}`);
  }
  if (at === -1) return { name, tag: 'latest' };
  const wanted = text.slice(at + 1);
  const version = exactVersion(wanted);
  if (version !== undefined) return { name, version };
  if (TAG.test(wanted) && !RANGE_LIKE_TAG.test(wanted)) return { name, tag: wanted };
  throw new UsageError(
    `"${oneLine(wanted)}" is not a complete version or a dist-tag; ` +
      'ranges, URLs, and aliases are not supported',
  );
}

/** Semver precedence, for sorting. */
export function compareVersions(a: string, b: string): number {
  const split = (version: string): [string[], string[]] => {
    const dash = version.indexOf('-');
    const core = dash === -1 ? version : version.slice(0, dash);
    return [core.split('.'), dash === -1 ? [] : version.slice(dash + 1).split('.')];
  };
  const compareIds = (x: string, y: string): number => {
    const [xNumber, yNumber] = [/^\d+$/.test(x), /^\d+$/.test(y)];
    if (xNumber && yNumber) return Number(x) - Number(y);
    if (xNumber !== yNumber) return xNumber ? -1 : 1;
    return x < y ? -1 : x > y ? 1 : 0;
  };
  const compareLists = (x: string[], y: string[]): number => {
    for (let i = 0; i < Math.min(x.length, y.length); i++) {
      const order = compareIds(x[i]!, y[i]!);
      if (order) return order;
    }
    return x.length - y.length;
  };
  const [aCore, aPre] = split(a);
  const [bCore, bPre] = split(b);
  const core = compareLists(aCore, bCore);
  if (core) return core;
  // A version without a prerelease comes after its prereleases.
  if (!aPre.length || !bPre.length) return bPre.length - aPre.length;
  return compareLists(aPre, bPre);
}

/** Run `use` with a signal that aborts when `touch` is not called for `IDLE_TIMEOUT_MS`. */
async function withIdleTimeout<T>(
  use: (signal: AbortSignal, touch: () => void) => Promise<T>,
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => {
    controller.abort(new Error(`no data for ${IDLE_TIMEOUT_MS / 1000} seconds`));
  }, IDLE_TIMEOUT_MS);
  try {
    return await use(controller.signal, () => timer.refresh());
  } finally {
    clearTimeout(timer);
  }
}

export async function fetchRelease(spec: Specifier, fetcher: Fetch): Promise<Release> {
  const wanted = spec.version ?? spec.tag ?? 'latest';
  const url = `${REGISTRY_URL}/${spec.name.replace('/', '%2f')}/${encodeURIComponent(wanted)}`;
  let status: number;
  let body: string;
  try {
    [status, body] = await withIdleTimeout(async (signal) => {
      const response = await fetcher(url, { signal, headers: { accept: 'application/json' } });
      return [response.status, await response.text()];
    });
  } catch (error) {
    throw new RuntimeError(`the request to the npm registry failed: ${errorText(error)}`);
  }
  if (status === 404) {
    // The two cases differ only in the body.
    const kind = spec.version === undefined ? 'dist-tag' : 'version';
    throw new NotFoundError(
      /version not found/i.test(body)
        ? `${kind} "${wanted}" of ${spec.name} is not on the npm registry`
        : `package ${spec.name} is not on the npm registry`,
    );
  }
  if (status !== 200) throw new RuntimeError(`the npm registry answered HTTP ${status} for ${url}`);

  let manifest: unknown;
  try {
    manifest = JSON.parse(body);
  } catch (error) {
    throw new RuntimeError(`the npm registry sent invalid JSON: ${errorText(error)}`);
  }
  if (!isObject(manifest)) throw new RuntimeError('the npm registry did not send a JSON object');
  // The version becomes a directory name, so never take it unchecked.
  const version = spec.version ?? exactVersion(String(manifest.version));
  if (version === undefined) {
    throw new RuntimeError(`the npm registry sent an unusable version for ${spec.name}@${wanted}`);
  }
  return { checkedAt: new Date().toISOString(), name: spec.name, version, manifest };
}

export function readDist(release: Release): Dist {
  const dist = isObject(release.manifest.dist) ? release.manifest.dist : {};
  const text = (value: unknown) => (typeof value === 'string' && value ? value : undefined);
  const integrity = text(dist.integrity);
  const shasum = text(dist.shasum);
  const id = `${release.name}@${release.version}`;
  let url: URL | undefined;
  try {
    url = new URL(String(dist.tarball));
  } catch {
    // Reported below.
  }
  if (url?.protocol === 'http:') url.protocol = 'https:';
  if (url?.origin !== new URL(REGISTRY_URL).origin) {
    throw new RuntimeError(`the tarball of ${id} is not on ${REGISTRY_URL}`);
  }
  if (!integrity && !shasum) {
    throw new RuntimeError(`the npm registry has no checksum for ${id}`);
  }
  return {
    tarball: url.href,
    ...(integrity ? { integrity } : {}),
    ...(shasum ? { shasum } : {}),
    ...(typeof dist.unpackedSize === 'number' ? { unpackedSize: dist.unpackedSize } : {}),
  };
}

/**
 * Download into `target`. Returns the size, or the reason why it is over `maxBytes`; then the
 * file is incomplete.
 */
export async function downloadTarball(
  dist: Dist,
  target: string,
  maxBytes: number,
  fetcher: Fetch,
): Promise<{ size: number } | { overSize: string }> {
  try {
    return await withIdleTimeout(async (signal, touch) => {
      const response = await fetcher(dist.tarball, { signal });
      if (response.status !== 200 || response.body === null) {
        await response.body?.cancel();
        throw new Error(`HTTP ${response.status} for ${dist.tarball}`);
      }
      const announced = Number(response.headers.get('content-length') ?? 0);
      if (announced > maxBytes) {
        await response.body.cancel();
        return { overSize: `the tarball is ${announced} bytes (max ${maxBytes})` };
      }
      let size = 0;
      const file = await open(target, 'w');
      try {
        // Leaving the loop early cancels the download.
        for await (const chunk of response.body as unknown as AsyncIterable<Uint8Array>) {
          touch();
          size += chunk.byteLength;
          if (size > maxBytes) return { overSize: `the tarball is over ${maxBytes} bytes` };
          await file.writeFile(chunk);
        }
      } finally {
        await file.close();
      }
      return { size };
    });
  } catch (error) {
    throw new RuntimeError(`the download of the tarball failed: ${errorText(error)}`);
  }
}

/** Whether `file` is the tarball that the registry describes. False if it cannot be read. */
export async function matchesDist(file: string, dist: Dist): Promise<boolean> {
  let algorithm = 'sha1';
  let encoding: 'base64' | 'hex' = 'hex';
  let expected = dist.shasum ? [dist.shasum.toLowerCase()] : [];
  // Subresource integrity: only the strongest algorithm counts, and any of its values may match.
  const parts = (dist.integrity ?? '').split(/\s+/).map((part) => /^(\w+)-([^?]+)/.exec(part));
  for (const candidate of ['sha512', 'sha384', 'sha256', 'sha1']) {
    const values = parts.flatMap((part) => (part?.[1] === candidate ? [part[2]!] : []));
    if (values.length) {
      [algorithm, encoding, expected] = [candidate, 'base64', values];
      break;
    }
  }
  const hash = createHash(algorithm);
  try {
    for await (const chunk of createReadStream(file)) hash.update(chunk as Buffer);
  } catch {
    return false;
  }
  return expected.includes(hash.digest(encoding));
}
