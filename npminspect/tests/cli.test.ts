import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { displayPath, run } from '../src/cli';
import { FakeRegistry, tarball, tempDir, writeFiles } from './helpers';

function setUp(t: TestContext) {
  const root = tempDir(t);
  writeFiles(root, { 'repo/.git': '', 'repo/sub/file': '' });
  const registry = new FakeRegistry({
    name: 'pkg',
    version: '1.0.0',
    data: tarball({ 'index.js': '' }),
  });
  t.mock.method(globalThis, 'fetch', registry.fetch);
  const env: Record<string, string> = {};
  return {
    registry,
    env,
    run: async (args: string[], cwd = 'repo') => {
      const [stdout, stderr]: [string[], string[]] = [[], []];
      const host = { cwd: path.join(root, cwd), env, home: path.join(root, 'home') };
      const io = { stdout: (x: string) => stdout.push(x), stderr: (x: string) => stderr.push(x) };
      const code = await run(args, io, host);
      return { code, stdout, stderr: stderr.join('\n') };
    },
  };
}

describe('run', () => {
  it('prints only the path, relative to the cwd', async (t) => {
    const box = setUp(t);
    assert.deepEqual(await box.run(['pkg']), {
      code: 0,
      stdout: ['temp/npm-inspect/pkg/1.0.0/index.md'],
      stderr: '',
    });
  });

  it('prints an absolute path when the file is not below the cwd', async (t) => {
    const { stdout } = await setUp(t).run(['pkg'], 'repo/sub');
    assert.ok(path.isAbsolute(stdout[0]!));
    assert.match(stdout[0]!, /\/repo\/temp\/npm-inspect\/pkg\/1\.0\.0\/index\.md$/);
    assert.doesNotMatch(stdout[0]!, /\\/);
  });

  it('prints the path also for metadata-only', async (t) => {
    const box = setUp(t);
    box.env.NPMINSPECT_MAX_BYTES = '10';
    const { code, stdout, stderr } = await box.run(['pkg']);
    assert.equal(code, 4);
    assert.equal(stdout.length, 1);
    assert.match(stderr, /over-size/);
  });

  it('prints the matches of --symbol, and the index path only on stderr', async (t) => {
    const box = setUp(t);
    box.registry.pkg.data = tarball({
      'index.js': 'exports.f = function (a) {};',
    });
    assert.deepEqual(await box.run(['pkg', '--symbol', 'f']), {
      code: 0,
      stdout: ['temp/npm-inspect/pkg/1.0.0/tree/index.js:1-1: exports.f = function (a)'],
      stderr: '',
    });
    const index = 'index: temp/npm-inspect/pkg/1.0.0/index.md';
    assert.deepEqual(await box.run(['pkg@1.0.0', '--symbol', 'g']), {
      code: 6,
      stdout: [],
      stderr: `symbol not found: g\n${index}`,
    });
  });

  it('prints only the path of the comparison for --diff', async (t) => {
    const box = setUp(t);
    await box.run(['pkg']);
    box.registry.pkg.version = '2.0.0';
    assert.deepEqual(await box.run(['pkg', '--diff', '1.0.0']), {
      code: 0,
      stdout: ['temp/npm-inspect/pkg/diff/1.0.0..2.0.0.md'],
      stderr: '',
    });
  });

  it('keeps stdout empty for --symbol without files', async (t) => {
    const box = setUp(t);
    box.env.NPMINSPECT_MAX_BYTES = '10';
    const { code, stdout, stderr } = await box.run(['pkg', '--symbol', 'f']);
    assert.deepEqual([code, stdout], [4, []]);
    assert.match(stderr, /over-size[^]*index: .*index\.md$/);
  });

  it('keeps stdout empty on failures', async (t) => {
    const box = setUp(t);
    const codes: Record<string, number> = { other: 3, 'pkg@2.0.0': 3, 'pkg@^1': 2 };
    for (const [spec, code] of Object.entries(codes)) {
      const result = await box.run([spec]);
      assert.deepEqual([result.code, result.stdout], [code, []], spec);
      assert.notEqual(result.stderr, '');
    }
    box.registry.offline = true;
    const result = await box.run(['pkg']);
    assert.deepEqual([result.code, result.stdout], [1, []]);
  });

  it('rejects wrong arguments', async (t) => {
    const box = setUp(t);
    for (const args of [
      [],
      ['a', 'b'],
      ['--nope', 'a'],
      ['--refresh=yes', 'a'],
      ['a', '--symbol', 'a b'],
      ['a', '--diff', '1'],
      ['a', '--diff', '1.0.0', '--symbol', 'b'],
      ['a', '--module', '.'],
      ['a', '--import', '--module', 'b'],
      ['a', '--import', '--symbol', 'b'],
      ['a', '--import', '--diff', '1.0.0'],
    ]) {
      assert.equal((await box.run(args)).code, 2, args.join(' '));
    }
    assert.deepEqual(box.registry.requests, []);
  });

  it('prints the version without reading any config', async (t) => {
    const box = setUp(t);
    box.env.NPMINSPECT_MAX_BYTES = 'broken';
    const manifest = readFileSync(new URL('../package.json', import.meta.url), 'utf8');
    const { version } = JSON.parse(manifest) as { version: string };
    assert.deepEqual(await box.run(['--version']), {
      code: 0,
      stdout: [`npminspect ${version}`],
      stderr: '',
    });
    assert.equal((await box.run(['--help'])).code, 0);
    assert.equal((await box.run(['pkg'])).code, 2);
  });

  it('shows the config without a package', async (t) => {
    const box = setUp(t);
    const { code, stdout } = await box.run(['--show-config']);
    assert.equal(code, 0);
    assert.ok(stdout.includes('max_bytes: 50000000 (default)'));
    assert.deepEqual(box.registry.requests, []);
  });
});

it('does not take a name that starts with two dots for a parent', () => {
  const cwd = path.resolve('repo');
  assert.equal(displayPath(path.join(cwd, '..cache', 'a.md'), cwd), '..cache/a.md');
});
