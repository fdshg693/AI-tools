import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { rename } from 'node:fs/promises';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { fetchedVersions, loadEntry, placeEntry, writeRelease, writeState } from '../src/cache';
import { tempDir, writeFiles } from './helpers';

function setUp(t: TestContext) {
  const root = tempDir(t);
  const [staging, dest] = [path.join(root, 'new'), path.join(root, '1.0.0')];
  writeFiles(staging, { file: 'new' });
  return { root, staging, dest, content: () => readFileSync(path.join(dest, 'file'), 'utf8') };
}

const locked = () => Object.assign(new Error('locked'), { code: 'EPERM' });
const never = async () => false;

describe('placeEntry', () => {
  it('replaces an old directory and leaves nothing else', async (t) => {
    const { root, staging, dest, content } = setUp(t);
    writeFiles(dest, { file: 'old' });
    await placeEntry(staging, dest, never);
    assert.equal(content(), 'new');
    assert.deepEqual(readdirSync(root), ['1.0.0']);
  });

  it('keeps the same package that another process stored', async (t) => {
    const { root, staging, dest, content } = setUp(t);
    writeFiles(dest, { file: 'other' });
    await placeEntry(staging, dest, async () => true);
    assert.equal(content(), 'other');
    assert.deepEqual(readdirSync(root), ['1.0.0']);
  });

  it('checks again when a directory appears just before the rename', async (t) => {
    const { root, staging, dest, content } = setUp(t);
    let calls = 0;
    await placeEntry(staging, dest, async () => true, async (source, target) => {
      if (++calls === 1) writeFiles(dest, { file: 'other' });
      await rename(source, target);
    });
    assert.equal(content(), 'other');
    assert.deepEqual(readdirSync(root), ['1.0.0']);
  });

  it('waits out a short lock', async (t) => {
    const { staging, dest, content } = setUp(t);
    let failures = 2;
    await placeEntry(staging, dest, never, async (source, target) => {
      if (failures-- > 0) throw locked();
      await rename(source, target);
    });
    assert.equal(content(), 'new');
  });

  it('puts the old directory back when it fails', async (t) => {
    const { staging, dest, content } = setUp(t);
    writeFiles(dest, { file: 'old' });
    const renamer = async (source: string, target: string) => {
      if (source === staging) throw Object.assign(new Error('full'), { code: 'ENOSPC' });
      await rename(source, target);
    };
    await assert.rejects(placeEntry(staging, dest, never, renamer), { code: 'ENOSPC' });
    assert.equal(content(), 'old');
  });
});

it('lists only complete versions of the same name', async (t) => {
  const root = tempDir(t);
  const add = async (dir: string, name: string, version: string, status = 'fetched') => {
    const target = path.join(root, 'pkg', dir);
    writeFiles(target, { 'tree/a.js': '' });
    await writeRelease(target, { checkedAt: 'now', name, version, manifest: {} });
    await writeState(target, { status, reason: '' });
  };
  await add('1.10.0', 'pkg', '1.10.0');
  await add('1.9.0', 'pkg', '1.9.0');
  await add('1.0.0-a.tmp-12', 'pkg', '1.0.0-a');
  await add('2.0.0', 'pkg', '2.0.0', 'metadata-only:over-size');
  await add('3.0.0', 'PKG', '3.0.0');
  writeFiles(path.join(root, 'pkg', '4.0.0'), { 'tree/a.js': '' });
  assert.deepEqual(fetchedVersions(root, 'pkg'), ['1.9.0', '1.10.0']);
  assert.deepEqual(fetchedVersions(root, 'none'), []);
  assert.equal(loadEntry(path.join(root, 'pkg', '3.0.0'), 'pkg'), undefined);
  assert.equal(existsSync(path.join(root, 'pkg', '1.9.0', '.complete')), true);
});
