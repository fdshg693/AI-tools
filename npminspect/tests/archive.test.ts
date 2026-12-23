import assert from 'node:assert/strict';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { gzipSync } from 'node:zlib';
import { ArchiveError, unpackTarball } from '../src/archive';
import { rawTar, tarball, tempDir, type TarItem } from './helpers';

function setUp(t: TestContext, data: Buffer) {
  const dir = tempDir(t);
  const archive = path.join(dir, 'package.tgz');
  writeFileSync(archive, data);
  const dest = path.join(dir, 'tree');
  return {
    dest,
    unpack: (limit = 1_000_000, windows?: boolean) => unpackTarball(archive, dest, limit, windows),
    read: (name: string) => readFileSync(path.join(dest, name), 'utf8'),
  };
}

const packed = (...items: TarItem[]) => gzipSync(rawTar(items));

/** Rejects with an ArchiveError, and leaves nothing behind. */
async function assertFails(
  { dest, unpack }: ReturnType<typeof setUp>,
  message: RegExp,
  { limit, tooLarge = false, windows }: { limit?: number; tooLarge?: boolean; windows?: boolean } = {},
) {
  await assert.rejects(unpack(limit, windows), (error) => {
    assert.ok(error instanceof ArchiveError, String(error));
    assert.match(error.message, message);
    assert.equal(error.tooLarge, tooLarge);
    return true;
  });
  assert.equal(existsSync(dest), false);
}

describe('unpackTarball', () => {
  it('removes the top-level directory, whatever its name is', async (t) => {
    const box = setUp(t, tarball({ 'index.js': 'a', 'lib/b.js': 'b' }, 'node'));
    assert.equal(await box.unpack(), 0);
    assert.equal(box.read('index.js'), 'a');
    assert.equal(box.read('lib/b.js'), 'b');
  });

  it('counts links and does not create them', async (t) => {
    const box = setUp(
      t,
      packed(
        { path: 'package/dir', type: 'Directory' },
        { path: 'package/a.js', content: 'a' },
        { path: 'package/link', type: 'SymbolicLink' },
        { path: 'package/hard', type: 'Link' },
      ),
    );
    assert.equal(await box.unpack(), 2);
    assert.equal(existsSync(path.join(box.dest, 'link')), false);
  });

  it('keeps the last file of a repeated name', async (t) => {
    const box = setUp(
      t,
      packed({ path: 'package/a', content: 'first' }, { path: 'package/a', content: '2' }),
    );
    await box.unpack();
    assert.equal(box.read('a'), '2');
  });

  for (const name of ['package/../../evil.js', '/package/evil.js', 'C:/package/evil.js']) {
    it(`rejects ${name}`, async (t) => {
      const good = { path: 'package/a.js', content: 'a' };
      await assertFails(setUp(t, packed(good, { path: name, content: 'x' })), /outside/);
    });
  }

  it('rejects a backslash path on Windows', async (t) => {
    const box = setUp(t, packed({ path: 'package\\..\\..\\evil.js', content: 'x' }));
    await assertFails(box, /outside/, { windows: true });
  });

  for (const name of ['a:b', 'aux.js', 'dir./a', 'what?']) {
    it(`rejects ${name} on Windows`, async (t) => {
      const box = setUp(t, packed({ path: `package/${name}`, content: 'x' }));
      await assertFails(box, /file name on Windows/, { windows: true });
    });
  }

  it('does not lose one of two names that differ in case', async (t) => {
    const dir = tempDir(t);
    writeFileSync(path.join(dir, 'probe'), '');
    const ignoresCase = existsSync(path.join(dir, 'PROBE'));
    const box = setUp(t, tarball({ 'Readme.md': 'a', 'readme.md': 'b' }));
    if (ignoresCase) {
      await assertFails(box, /only in case/);
    } else {
      await box.unpack();
      assert.deepEqual([box.read('Readme.md'), box.read('readme.md')], ['a', 'b']);
    }
  });

  it('limits the size of the files', async (t) => {
    const box = setUp(t, tarball({ a: 'x'.repeat(600), b: 'x'.repeat(600) }));
    await assertFails(box, /exceed 1000 bytes/, { limit: 1000, tooLarge: true });
  });

  it('limits the size that is hidden in headers', async (t) => {
    const items = Array.from({ length: 3000 }, (_, i) => ({ path: `package/${i}` }));
    const box = setUp(t, packed(...items));
    await assertFails(box, /decompressed archive is too large/, { limit: 1000, tooLarge: true });
  });

  it('rejects broken archives', async (t) => {
    const raw = rawTar([
      { path: 'package/a.js', content: 'a'.repeat(3000) },
      { path: 'package/b.js', content: 'b' },
    ]);
    const badHeader = Buffer.from(raw);
    badHeader[512 + 3072] = 0x21; // the name of the second file, so its checksum is wrong
    const whole = gzipSync(raw);
    for (const data of [
      Buffer.from('not a gzip file'),
      whole.subarray(0, whole.length - 20),
      gzipSync(raw.subarray(0, 1500)),
      gzipSync(badHeader),
    ]) {
      await assertFails(setUp(t, data), /./);
    }
  });

  it('rejects an archive without files', async (t) => {
    await assertFails(setUp(t, packed({ path: 'package', type: 'Directory' })), /no files/);
  });
});
