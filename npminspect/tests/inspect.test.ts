import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { NotFoundError, RuntimeError } from '../src/config';
import type { ImportFailure, ImportRequest, ImportResult } from '../src/importer';
import { inspect } from '../src/inspect';
import { FakeRegistry, sha1, tarball, tempDir, type FakePackage } from './helpers';

const FILES = { 'package.json': '{"main":"index.js"}', 'index.js': 'module.exports = 1;\n' };

function setUp(t: TestContext, pkg: Partial<FakePackage> = {}) {
  const outputDir = tempDir(t);
  const registry = new FakeRegistry({
    name: 'pkg',
    version: '1.0.0',
    data: tarball(FILES),
    ...pkg,
  });
  const dir = path.join(outputDir, registry.pkg.name, registry.pkg.version);
  return {
    outputDir,
    registry,
    dir,
    run: (spec: string, options: { refresh?: boolean; maxBytes?: number } = {}) =>
      inspect(spec, { outputDir, maxBytes: 100_000, fetcher: registry.fetch, ...options }),
    index: () => readFileSync(path.join(dir, 'index.md'), 'utf8'),
  };
}

// Each run starts a worker thread, and each test has its own directory.
const PARALLEL = { concurrency: 4 };

describe('inspect', PARALLEL, () => {
  it('stores the package and writes the index', async (t) => {
    const box = setUp(t);
    const outcome = await box.run('pkg');
    assert.equal(outcome.exitCode, 0);
    assert.equal(outcome.indexPath, path.join(box.dir, 'index.md'));
    assert.deepEqual(outcome.notes, []);
    assert.deepEqual(readdirSync(box.dir).sort(), [
      '.complete',
      'index.md',
      'package.tgz',
      'registry.json',
      'tree',
      'types-package.json',
    ]);
    assert.match(box.index(), /- State: fetched\n- Reason: pkg-1\.0\.0\.tgz \(\d+ bytes\)/);
  });

  it('keeps a scope as its own directory', async (t) => {
    const box = setUp(t, { name: '@s/pkg' });
    const { indexPath } = await box.run('@s/pkg');
    assert.equal(
      path.relative(box.outputDir, indexPath),
      path.join('@s', 'pkg', '1.0.0', 'index.md'),
    );
  });

  it('sends nothing for a cached version, and builds the index again', async (t) => {
    const box = setUp(t);
    await box.run('pkg');
    const index = box.index();
    writeFileSync(path.join(box.dir, 'index.md'), 'old');
    box.registry.offline = true;
    const before = box.registry.requests.length;
    assert.equal((await box.run('pkg@1.0.0')).exitCode, 0);
    assert.equal((await box.run('pkg@1.0.0+build')).exitCode, 0);
    assert.equal(box.registry.requests.length, before);
    assert.equal(box.index(), index);
  });

  it('asks the registry for a name or a dist-tag, but downloads once', async (t) => {
    const box = setUp(t);
    await box.run('pkg');
    await box.run('pkg');
    await box.run('pkg@latest');
    // Three lookups, the tarball, and one question for @types/pkg.
    assert.equal(box.registry.requests.length, 5);
    assert.equal(box.registry.downloads, 1);
  });

  it('does not use the cache in place of a failed request', async (t) => {
    const box = setUp(t);
    box.registry.offline = true;
    await assert.rejects(box.run('pkg'), (error) => {
      assert.ok(error instanceof RuntimeError);
      assert.match(error.message, /no network/);
      assert.doesNotMatch(error.message, /cached/);
      return true;
    });
    box.registry.offline = false;
    await box.run('pkg');
    box.registry.offline = true;
    await assert.rejects(box.run('pkg'), /cached versions: 1\.0\.0 .*pkg@VERSION/);
  });

  it('leaves nothing for a missing package', async (t) => {
    const box = setUp(t);
    await assert.rejects(box.run('other'), NotFoundError);
    assert.deepEqual(readdirSync(box.outputDir), []);
  });

  it('updates the deprecated state with --refresh, without a download', async (t) => {
    const box = setUp(t);
    await box.run('pkg');
    assert.match(box.index(), /- Deprecated: no\n/);
    box.registry.pkg.manifest = { deprecated: 'use\nother' };
    assert.deepEqual((await box.run('pkg@1.0.0')).notes, []);
    const outcome = await box.run('pkg@1.0.0', { refresh: true });
    assert.equal(outcome.exitCode, 0);
    assert.deepEqual(outcome.notes, ['pkg@1.0.0 is deprecated: use other']);
    assert.match(box.index(), /- Deprecated: use other\n/);
    assert.equal(box.registry.downloads, 1);
  });

  it('downloads again when the tarball changed', async (t) => {
    const box = setUp(t);
    await box.run('pkg');
    box.registry.pkg.data = tarball({ 'new.js': '' });
    await box.run('pkg', { refresh: true });
    assert.deepEqual(readdirSync(path.join(box.dir, 'tree')), ['new.js']);
  });

  it('fetches again when the cache is incomplete', async (t) => {
    for (const missing of ['.complete', 'registry.json', 'tree']) {
      const box = setUp(t);
      await box.run('pkg');
      rmSync(path.join(box.dir, missing), { recursive: true });
      assert.equal((await box.run('pkg@1.0.0')).exitCode, 0);
      assert.equal(box.registry.downloads, 2, missing);
    }
  });

  it('uses the shasum of an old package', async (t) => {
    const data = tarball(FILES);
    const box = setUp(t, { data, dist: { integrity: undefined, shasum: sha1(data) } });
    assert.equal((await box.run('pkg')).exitCode, 0);
  });

  it('keeps nothing when the checksum is wrong', async (t) => {
    const box = setUp(t, { dist: { integrity: 'sha512-AAAA' } });
    await assert.rejects(box.run('pkg'), /checksum/);
    assert.deepEqual(readdirSync(path.join(box.outputDir, 'pkg')), []);
  });

  it('uses what another process stored during the download', async (t) => {
    const box = setUp(t);
    const other = new FakeRegistry(box.registry.pkg);
    box.registry.onDownload = async () => {
      // The same process would share the working directory, so store it elsewhere and copy.
      const elsewhere = tempDir(t);
      await inspect('pkg', { outputDir: elsewhere, maxBytes: 100_000, fetcher: other.fetch });
      const { cpSync } = await import('node:fs');
      cpSync(path.join(elsewhere, 'pkg', '1.0.0'), box.dir, { recursive: true });
      writeFileSync(path.join(box.dir, 'tree', 'marker'), '');
    };
    assert.equal((await box.run('pkg')).exitCode, 0);
    assert.equal(existsSync(path.join(box.dir, 'tree', 'marker')), true);
    assert.deepEqual(readdirSync(path.join(box.outputDir, 'pkg')), ['1.0.0']);
  });
});

describe('import', PARALLEL, () => {
  function setUpImport(t: TestContext) {
    const box = setUp(t);
    const calls: ImportRequest[] = [];
    const fake: { reply: ImportResult | ImportFailure } = {
      reply: { node: 'v1.0.0', names: ['a'] },
    };
    const importer = async (request: ImportRequest) => {
      calls.push(request);
      return fake.reply;
    };
    const run = (spec: string, module?: string, maxBytes = 100_000) =>
      inspect(spec, {
        outputDir: box.outputDir,
        maxBytes,
        fetcher: box.registry.fetch,
        runImport: true,
        importer,
        ...(module === undefined ? {} : { module }),
      });
    return { ...box, calls, fake, runImport: run };
  }

  it('adds the last section, and keeps it for each entry point', async (t) => {
    const box = setUpImport(t);
    assert.equal((await box.runImport('pkg')).exitCode, 0);
    assert.match(box.index(), /## File tree\n[^#]*\n## Import\n\n### pkg\n[^#]*`a`\n$/);
    await box.runImport('pkg@1.0.0');
    assert.equal(box.calls.length, 1);
    await box.runImport('pkg@1.0.0', './sub');
    assert.deepEqual(
      box.calls.map((call) => call.subpath),
      ['.', './sub'],
    );
    assert.equal(box.calls[0]!.tarball, path.join(box.dir, 'package.tgz'));
    await box.run('pkg@1.0.0');
    assert.match(box.index(), /### pkg\n[^]*### pkg\/sub\n/);
  });

  it('writes a failure to the index of this run only, and tries again', async (t) => {
    const box = setUpImport(t);
    box.fake.reply = { error: 'broken' };
    const outcome = await box.runImport('pkg');
    assert.deepEqual([outcome.exitCode, outcome.notes], [5, ['broken']]);
    assert.match(box.index(), /## Import\n\n### pkg\n\n- Failed: broken\n$/);
    await box.run('pkg@1.0.0');
    assert.doesNotMatch(box.index(), /## Import/);
    await box.runImport('pkg@1.0.0');
    assert.equal(box.calls.length, 2);
  });

  it('imports nothing for metadata-only', async (t) => {
    const box = setUpImport(t);
    assert.equal((await box.runImport('pkg', undefined, 10)).exitCode, 4);
    assert.equal(box.calls.length, 0);
  });
});

describe('types package', PARALLEL, () => {
  const line = (box: ReturnType<typeof setUp>) =>
    /^- No type definitions.*$/m.exec(box.index())?.[0];

  it('names the package with the types, and remembers it', async (t) => {
    const box = setUp(t, { name: '@s/pkg' });
    box.registry.types = {};
    await box.run('@s/pkg');
    assert.match(line(box)!, /Types: `npminspect @types\/s__pkg`$/);
    box.registry.offline = true;
    await box.run('@s/pkg@1.0.0');
    assert.match(line(box)!, /Types: /);
  });

  it('does not name a deprecated stub or a missing package', async (t) => {
    for (const types of [{ deprecated: 'has its own types' }, undefined]) {
      const box = setUp(t);
      box.registry.types = types;
      await box.run('pkg');
      assert.doesNotMatch(line(box)!, /@types/);
    }
  });

  it('says so when it was never checked, until --refresh', async (t) => {
    const box = setUp(t);
    box.registry.types = {};
    await box.run('pkg');
    rmSync(path.join(box.dir, 'types-package.json'));
    const before = box.registry.requests.length;
    await box.run('pkg@1.0.0');
    assert.equal(box.registry.requests.length, before);
    assert.match(line(box)!, /`@types\/pkg` was not checked/);
    await box.run('pkg@1.0.0', { refresh: true });
    assert.match(line(box)!, /Types: /);
  });

  it('writes the index when the question fails', async (t) => {
    const box = setUp(t);
    const { fetch } = box.registry;
    box.registry.fetch = (url, init) =>
      url.includes('@types') ? Promise.reject(new TypeError('no')) : fetch(url, init);
    assert.equal(
      (await inspect('pkg', { ...box, maxBytes: 1e5, fetcher: box.registry.fetch })).exitCode,
      0,
    );
    assert.match(line(box)!, /was not checked/);
  });

  it('does not ask for a package with type definitions', async (t) => {
    const box = setUp(t, { data: tarball({ 'index.d.ts': 'export const a: 1;' }) });
    await box.run('pkg');
    assert.equal(box.registry.requests.length, 2);
    assert.equal(line(box), undefined);
    assert.match(box.index(), /- a: tree\/index\.d\.ts:1-1 const a: 1\n/);
  });
});

describe('metadata-only', () => {
  it('does not download when the unpacked size is over the limit', async (t) => {
    const box = setUp(t, { dist: { unpackedSize: 1_000_001 } });
    const outcome = await box.run('pkg');
    assert.equal(outcome.exitCode, 4);
    assert.equal(box.registry.downloads, 0);
    assert.match(outcome.notes[0]!, /over-size: the unpacked files are 1000001 bytes/);
    assert.match(box.index(), /- Type definitions: \(unknown\)/);
    assert.match(box.index(), /## File tree\n\n- \(none\)/);
  });

  for (const sendLength of [true, false]) {
    it(`stops a large download ${sendLength ? 'by its header' : 'while it runs'}`, async (t) => {
      const box = setUp(t);
      box.registry.sendLength = sendLength;
      assert.equal((await box.run('pkg', { maxBytes: 100 })).exitCode, 4);
      assert.match(box.index(), sendLength ? /tarball is \d+ bytes/ : /tarball is over 100 bytes/);
      assert.equal(existsSync(path.join(box.dir, 'package.tgz')), false);
    });
  }

  it('tries again the next time', async (t) => {
    const box = setUp(t);
    await box.run('pkg', { maxBytes: 100 });
    assert.equal((await box.run('pkg@1.0.0')).exitCode, 0);
    assert.match(box.index(), /- State: fetched\n/);
  });

  it('writes an index for a tarball that cannot be unpacked', async (t) => {
    const box = setUp(t, { data: Buffer.from('broken') });
    assert.equal((await box.run('pkg')).exitCode, 4);
    assert.match(box.index(), /- State: metadata-only:unextractable/);
    assert.deepEqual(readdirSync(box.dir).sort(), ['.complete', 'index.md', 'registry.json']);
  });
});
