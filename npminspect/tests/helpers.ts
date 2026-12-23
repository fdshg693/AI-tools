import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import type { TestContext } from 'node:test';
import { gzipSync } from 'node:zlib';
import { Header } from 'tar';
import type { Fetch } from '../src/registry';

export function tempDir(t: TestContext): string {
  const dir = mkdtempSync(path.join(tmpdir(), 'npminspect-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}

export function writeFiles(dir: string, files: Record<string, string>): void {
  for (const [name, content] of Object.entries(files)) {
    const file = path.join(dir, name);
    mkdirSync(path.dirname(file), { recursive: true });
    writeFileSync(file, content);
  }
}

export interface TarItem {
  /** The full path in the archive, also when it is not a safe one. */
  path: string;
  content?: string;
  type?: 'File' | 'SymbolicLink' | 'Link' | 'Directory';
}

export function rawTar(items: readonly TarItem[]): Buffer {
  const blocks = items.flatMap(({ path: name, content = '', type = 'File' }) => {
    const body = Buffer.from(content);
    const header = new Header({
      path: name,
      type,
      mode: 0o644,
      size: body.length,
      ...(type === 'SymbolicLink' || type === 'Link' ? { linkpath: 'target' } : {}),
    });
    header.encode();
    return [Buffer.from(header.block!), body, Buffer.alloc((512 - (body.length % 512)) % 512)];
  });
  return Buffer.concat([...blocks, Buffer.alloc(1024)]);
}

export function tarball(files: Record<string, string>, top = 'package'): Buffer {
  const items = Object.entries(files).map(([name, content]) => ({
    path: `${top}/${name}`,
    content,
  }));
  return gzipSync(rawTar(items));
}

export const sha512 = (data: Buffer): string =>
  `sha512-${createHash('sha512').update(data).digest('base64')}`;
export const sha1 = (data: Buffer): string => createHash('sha1').update(data).digest('hex');

export interface FakePackage {
  name: string;
  version: string;
  data: Buffer;
  manifest?: Record<string, unknown>;
  dist?: Record<string, unknown>;
}

/** An npm registry in memory. It records the requested URLs. */
export class FakeRegistry {
  readonly requests: string[] = [];
  /** What the registry has for `@types/<name>`: a manifest, or undefined for nothing. */
  types: Record<string, unknown> | undefined;
  offline = false;
  /** Runs before a tarball is sent. */
  onDownload: () => Promise<void> = async () => undefined;
  sendLength = true;

  constructor(public pkg: FakePackage) {}

  get downloads(): number {
    return this.requests.filter((url) => url.endsWith('.tgz')).length;
  }

  fetch: Fetch = async (url) => {
    this.requests.push(url);
    if (this.offline) throw new TypeError('fetch failed', { cause: new Error('no network') });
    const { name, version, data, manifest, dist } = this.pkg;
    const file = `https://registry.npmjs.org/${name}/-/${name.split('/').at(-1)}-${version}.tgz`;
    if (url === file) {
      await this.onDownload();
      const headers = this.sendLength ? { 'content-length': String(data.length) } : undefined;
      return new Response(new Uint8Array(data), headers ? { headers } : {});
    }
    const types = `@types/${name.replace(/^@/, '').replace('/', '__')}`;
    if (this.types && url === `https://registry.npmjs.org/${types.replace('/', '%2f')}/latest`) {
      return Response.json({ name: types, version: '1.0.0', ...this.types });
    }
    const base = `https://registry.npmjs.org/${name.replace('/', '%2f')}/`;
    if (!url.startsWith(base)) return Response.json('Not Found', { status: 404 });
    const wanted = url.slice(base.length);
    if (wanted !== version && wanted !== 'latest') {
      return Response.json(`version not found: ${wanted}`, { status: 404 });
    }
    return Response.json({
      name,
      version,
      ...manifest,
      dist: { tarball: file, integrity: sha512(data), shasum: sha1(data), ...dist },
    });
  };
}
