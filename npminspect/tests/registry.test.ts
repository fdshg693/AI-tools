import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { NotFoundError, RuntimeError, UsageError } from '../src/config';
import {
  compareVersions,
  fetchRelease,
  matchesDist,
  parseSpecifier,
  readDist,
  type Release,
} from '../src/registry';
import { FakeRegistry, sha1, sha512, tarball, tempDir } from './helpers';

describe('parseSpecifier', () => {
  it('accepts names, complete versions, and dist-tags', () => {
    assert.deepEqual(parseSpecifier(' zod '), { name: 'zod', tag: 'latest' });
    assert.deepEqual(parseSpecifier('zod@4.1.0'), { name: 'zod', version: '4.1.0' });
    assert.deepEqual(parseSpecifier('@types/node'), { name: '@types/node', tag: 'latest' });
    assert.deepEqual(parseSpecifier('@types/node@22.0.0'), {
      name: '@types/node',
      version: '22.0.0',
    });
    assert.deepEqual(parseSpecifier('next@canary'), { name: 'next', tag: 'canary' });
    assert.deepEqual(parseSpecifier('a@v8-next'), { name: 'a', tag: 'v8-next' });
    assert.deepEqual(parseSpecifier('JSONStream@1.3.5'), { name: 'JSONStream', version: '1.3.5' });
  });

  it('drops build metadata, which is not a part of the version', () => {
    assert.equal(parseSpecifier('a@1.0.0-rc.1+build.5').version, '1.0.0-rc.1');
  });

  for (const raw of [
    '',
    '@',
    '@scope',
    'a@',
    'a@^1.2.0',
    'a@1.2',
    'a@1.x',
    'a@v1.2.3',
    'a@x',
    'a@*',
    'a@>=1 <2',
    'a@npm:b@1.0.0',
    'npm:a',
    'git+https://example.com/a.git',
    'https://example.com/a.tgz',
    './a',
    '../a',
    '..',
    '@a/..',
    'a/b',
    'a\\b',
  ]) {
    it(`rejects ${JSON.stringify(raw)}`, () => {
      assert.throws(() => parseSpecifier(raw), UsageError);
    });
  }
});

it('sorts versions by semver precedence', () => {
  const sorted = ['1.0.0-alpha', '1.0.0-alpha.1', '1.0.0-beta.2', '1.0.0-beta.11', '1.0.0', '1.2.0', '1.10.0'];
  assert.deepEqual([...sorted].reverse().sort(compareVersions), sorted);
});

describe('fetchRelease', () => {
  const registry = () =>
    new FakeRegistry({ name: '@s/pkg', version: '1.0.0', data: tarball({ 'a.js': '' }) });

  it('asks for one version, with an escaped scope', async () => {
    const fake = registry();
    const release = await fetchRelease({ name: '@s/pkg', tag: 'latest' }, fake.fetch);
    assert.equal(release.version, '1.0.0');
    assert.deepEqual(fake.requests, ['https://registry.npmjs.org/@s%2fpkg/latest']);
  });

  it('says whether the version or the package is missing', async () => {
    const fake = registry();
    await assert.rejects(fetchRelease({ name: '@s/pkg', version: '9.0.0' }, fake.fetch), (error) => {
      assert.ok(error instanceof NotFoundError);
      assert.match(error.message, /version "9\.0\.0" of @s\/pkg/);
      return true;
    });
    await assert.rejects(fetchRelease({ name: 'other', tag: 'latest' }, fake.fetch), {
      name: 'NotFoundError',
      message: 'package other is not on the npm registry',
    });
  });

  it('rejects a version that is not safe as a directory name', async () => {
    const fetcher = async () => Response.json({ version: '../../x' });
    await assert.rejects(fetchRelease({ name: 'a', tag: 'latest' }, fetcher), RuntimeError);
  });

  it('reports other answers as failures', async () => {
    for (const answer of [
      new Response('busy', { status: 503 }),
      new Response('<html>'),
      Response.json([1]),
    ]) {
      const fetcher = async () => answer;
      await assert.rejects(fetchRelease({ name: 'a', tag: 'latest' }, fetcher), RuntimeError);
    }
  });
});

describe('readDist', () => {
  const release = (dist: unknown): Release => ({
    checkedAt: '',
    name: 'a',
    version: '1.0.0',
    manifest: { dist },
  });

  it('uses https for an old tarball URL', () => {
    const dist = readDist(release({ tarball: 'http://registry.npmjs.org/a.tgz', shasum: 'x' }));
    assert.equal(dist.tarball, 'https://registry.npmjs.org/a.tgz');
  });

  it('rejects another host, a missing URL, and a missing checksum', () => {
    for (const dist of [
      { tarball: 'https://example.com/a.tgz', shasum: 'x' },
      { shasum: 'x' },
      undefined,
      { tarball: 'https://registry.npmjs.org/a.tgz' },
    ]) {
      assert.throws(() => readDist(release(dist)), RuntimeError);
    }
  });
});

it('checks the strongest checksum that the registry has', async (t) => {
  const file = path.join(tempDir(t), 'a.tgz');
  const data = Buffer.from('content');
  writeFileSync(file, data);
  const other = Buffer.from('other');
  const check = (dist: { integrity?: string; shasum?: string }) =>
    matchesDist(file, { tarball: '', ...dist });
  assert.equal(await check({ integrity: sha512(data), shasum: sha1(other) }), true);
  assert.equal(await check({ integrity: sha512(other), shasum: sha1(data) }), false);
  assert.equal(await check({ integrity: `sha1-AAAA ${sha512(data)}` }), true);
  assert.equal(await check({ shasum: sha1(data) }), true);
  assert.equal(await check({ shasum: sha1(other) }), false);
  assert.equal(await matchesDist(`${file}.none`, { tarball: '', shasum: sha1(data) }), false);
});
