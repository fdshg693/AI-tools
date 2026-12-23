import assert from 'node:assert/strict';
import { chmodSync, existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { IMPORT_REASON_LIMIT, UsageError } from '../src/config';
import {
  formatImports,
  importIsolated,
  installEnv,
  installError,
  parseModule,
} from '../src/importer';
import { tempDir, writeFiles } from './helpers';

/** Stands in for pnpm: `add` copies the prepared files, and records how it was called. */
const FAKE_PNPM = `
import { cpSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
const home = import.meta.dirname;
const args = process.argv.slice(2);
if (args[0] === '--version') {
  console.log(readFileSync(path.join(home, 'version'), 'utf8'));
} else {
  writeFileSync(path.join(home, 'call.json'), JSON.stringify({
    args,
    cwd: process.cwd(),
    settings: JSON.parse(readFileSync('pnpm-workspace.yaml', 'utf8')),
    tarball: readFileSync('package.tgz', 'utf8'),
    config: Object.keys(process.env).filter((key) => /npm_config_/i.test(key)),
  }));
  cpSync(path.join(home, 'files'), path.join('node_modules', 'pkg'), { recursive: true });
}
`;

function setUp(t: TestContext, files: Record<string, string>, version = '12.29.0') {
  const root = tempDir(t);
  const bin = path.join(root, 'with space');
  writeFiles(bin, { 'fake.mjs': FAKE_PNPM, version });
  writeFiles(path.join(bin, 'files'), files);
  writeFiles(root, { 'pkg.tgz': 'data' });
  writeFileSync(path.join(bin, 'pnpm.cmd'), `@"${process.execPath}" "%~dp0fake.mjs" %*\r\n`);
  const script = `#!/bin/sh\nexec "${process.execPath}" "$(dirname "$0")/fake.mjs" "$@"\n`;
  writeFileSync(path.join(bin, 'pnpm'), script);
  chmodSync(path.join(bin, 'pnpm'), 0o755);
  // Without the real PATH, so that no real pnpm can be found.
  const system = process.platform === 'win32' ? 'C:\\Windows\\System32' : '/usr/bin:/bin';
  const env: Record<string, string | undefined> = {
    ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !/^path$/i.test(key))),
    PATH: [bin, system].join(path.delimiter),
  };
  return {
    root,
    env,
    call: () => JSON.parse(readFileSync(path.join(bin, 'call.json'), 'utf8')),
    run: (subpath = '.', importMs = 30_000) =>
      importIsolated(
        { tarball: path.join(root, 'pkg.tgz'), name: 'pkg', subpath, env },
        { installMs: 30_000, importMs },
      ),
  };
}

const ESM = { 'package.json': '{"type":"module","main":"index.js"}' };

describe('importIsolated', { concurrency: 4 }, () => {
  it('installs the tarball without scripts and with its own settings, then cleans up', async (t) => {
    const box = setUp(t, { ...ESM, 'index.js': 'export const b = 1; export default { x: 1 };' });
    box.env.PNPM_CONFIG_registry = 'https://example.com/';
    assert.deepEqual(await box.run(), { node: process.version, names: ['b', 'default'] });
    const { args, cwd, settings, tarball, config } = box.call();
    assert.deepEqual(args, ['add', './package.tgz', '--ignore-scripts']);
    assert.equal(tarball, 'data');
    assert.deepEqual(config, []);
    assert.equal(settings.minimumReleaseAge, 10080);
    assert.equal(settings.ignoreScripts, true);
    assert.equal(settings.packageImportMethod, 'copy');
    assert.deepEqual(settings.registries, { default: 'https://registry.npmjs.org/' });
    assert.equal(path.dirname(settings.storeDir), path.dirname(settings.cacheDir));
    assert.equal(existsSync(cwd), false);
  });

  it('lists the keys of module.exports for CommonJS, whatever the package prints', async (t) => {
    const box = setUp(t, {
      'index.js': `console.log('{"names":["no"]}');
        const all = () => 1;
        for (const name of ['a', 'b']) all[name] = 1;
        module.exports = all;`,
    });
    const result = await box.run();
    assert.deepEqual(result, {
      node: process.version,
      names: ['default'],
      defaultNames: ['a', 'b'],
    });
  });

  it('finds an entry point that only require can resolve', async (t) => {
    const box = setUp(t, { 'index.js': '', 'fp.js': 'exports.f = 1;' });
    const result = await box.run('./fp');
    assert.ok('names' in result);
    assert.deepEqual(result.defaultNames, ['f']);
  });

  it('gives the reason when the import fails', async (t) => {
    const cases: [string, RegExp][] = [
      ['throw new TypeError("no\\nwindow");', /^the import of pkg failed: TypeError: no window$/],
      ['process.exit(0);', /exit code 0 before the import finished$/],
      ['await new Promise(() => {});', /exit code 13 before the import finished$/],
      [
        'setTimeout(() => { throw new Error("late"); }); await new Promise((r) => setTimeout(r, 9e4));',
        /Error: late$/,
      ],
    ];
    for (const [code, expected] of cases) {
      const result = await setUp(t, { ...ESM, 'index.js': code }).run();
      assert.ok('error' in result, code);
      assert.match(result.error, expected);
    }
  });

  it('stops an import that does not end, with the processes that it started', async (t) => {
    const box = setUp(t, {
      ...ESM,
      'index.js': `import { spawn } from 'node:child_process';
        import { writeFileSync } from 'node:fs';
        const child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)']);
        writeFileSync(process.env.PID_FILE, String(child.pid));
        for (;;);`,
    });
    const pidFile = path.join(box.root, 'pid');
    box.env.PID_FILE = pidFile;
    const result = await box.run('.', 3000);
    assert.deepEqual(result, { error: 'the import of pkg failed: timed out after 3 seconds' });
    const pid = Number(readFileSync(pidFile, 'utf8'));
    // The system may need a moment to remove it.
    for (let left = 50; ; left--) {
      try {
        process.kill(pid, 0);
      } catch {
        break;
      }
      assert.ok(left > 0, 'the started process still runs');
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.equal(existsSync(box.call().cwd), false);
  });

  it('needs a pnpm that knows the settings', async (t) => {
    const box = setUp(t, {}, '10.1.0');
    assert.deepEqual(await box.run(), { error: '--import needs pnpm 12 or later, not 10' });
    box.env.PATH = box.root;
    assert.deepEqual(await box.run(), {
      error: 'pnpm was not found on PATH; --import needs it',
    });
  });
});

it('removes the pnpm and npm settings from the environment', () => {
  const env = { pnpm_config_registry: 'a', NPM_CONFIG_x: 'b', npm_execpath: 'c', PATH: 'd' };
  assert.deepEqual(installEnv(env), { npm_execpath: 'c', PATH: 'd' });
});

it('takes the message of pnpm without its progress', () => {
  const output = 'Progress: resolved 0\nError: ERR_PNPM_FETCH_404\n\n  × not found\n';
  assert.equal(installError({ code: 1, output }), 'Error: ERR_PNPM_FETCH_404 × not found');
  assert.equal(installError({ code: 7, output: '' }), 'exit code 7');
  const young = `Error: ERR_PNPM_NO_MATURE_MATCHING_VERSION ${'x'.repeat(5000)}`;
  const reason = installError({ code: 1, output: young });
  assert.match(reason, /^a dependency was published less than 7 days ago; try an older version/);
  assert.ok(reason.length <= IMPORT_REASON_LIMIT);
});

it('reads --module in both forms', () => {
  assert.equal(parseModule('.', '@s/p'), '.');
  assert.equal(parseModule('./v4/a', '@s/p'), './v4/a');
  assert.equal(parseModule('@s/p', '@s/p'), '.');
  assert.equal(parseModule('@s/p/v4', '@s/p'), './v4');
  for (const text of ['', 'v4', '..', './', './../x', './a//b', './a b', '/x', 'file:///x']) {
    assert.throws(() => parseModule(text, '@s/p'), UsageError, text);
  }
});

it('formats every entry point, and names in default only once', () => {
  const lines = formatImports(
    'pkg',
    new Map([
      ['.', { node: 'v22.0.0', names: ['a', 'default'], defaultNames: ['a', 'b\n## c'] }],
      ['./x', { error: 'no' }],
    ]),
  );
  assert.deepEqual(lines, [
    '### pkg',
    '',
    '- Node.js: v22.0.0',
    '- Names: 2: `a`, `default`',
    '- Names only in `default` (`module.exports`): 1: `b ## c`',
    '',
    '### pkg/x',
    '',
    '- Failed: no',
  ]);
});
