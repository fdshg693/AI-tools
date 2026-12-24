import assert from 'node:assert/strict';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import {
  DEFAULT_MAX_BYTES,
  UsageError,
  describeSettings,
  globalConfigPath,
  loadSettings,
  type Host,
} from '../src/config';
import { tempDir, writeFiles } from './helpers';

/** A repository with a subdirectory as the cwd, and an own home. */
function setUp(t: TestContext) {
  const root = tempDir(t);
  const repo = path.join(root, 'repo');
  writeFiles(repo, { '.git': 'gitdir: x', 'sub/deep/file': '' });
  const host: Host = { cwd: path.join(repo, 'sub', 'deep'), env: {}, home: path.join(root, 'home') };
  const writeGlobal = (text: string) =>
    writeFiles(path.dirname(globalConfigPath(host)), { 'config.toml': text });
  return { root, repo, host, writeGlobal };
}

describe('loadSettings', () => {
  it('puts the default output below the git root', (t) => {
    const { repo, host } = setUp(t);
    const settings = loadSettings(host);
    assert.equal(settings.outputDir, path.join(repo, 'temp', 'npm-inspect'));
    assert.equal(settings.maxBytes, DEFAULT_MAX_BYTES);
    assert.deepEqual(settings.sources, { output_dir: 'default', max_bytes: 'default' });
  });

  it('anchors a project path to its file, and other ones to the git root', (t) => {
    const { repo, host, writeGlobal } = setUp(t);
    writeGlobal('output_dir = "global"\nmax_bytes = 7\n');
    assert.equal(loadSettings(host).outputDir, path.join(repo, 'global'));

    writeFiles(repo, { '.npminspect.toml': 'output_dir = "far"\nmax_bytes = 8\n' });
    writeFiles(repo, { 'sub/.npminspect.toml': 'output_dir = "near"\n' });
    const settings = loadSettings(host);
    assert.equal(settings.outputDir, path.join(repo, 'sub', 'near'));
    assert.equal(settings.maxBytes, 8);
    assert.equal(settings.configFiles.length, 3);

    host.env.NPMINSPECT_OUTPUT_DIR = 'env';
    host.env.NPMINSPECT_MAX_BYTES = '9';
    assert.equal(loadSettings(host).outputDir, path.join(repo, 'env'));
    assert.equal(loadSettings(host).maxBytes, 9);
  });

  it('treats an empty variable as set, and expands ~', (t) => {
    const { repo, host, writeGlobal } = setUp(t);
    writeGlobal('output_dir = "~/cache"\n');
    assert.equal(loadSettings(host).outputDir, path.join(host.home, 'cache'));
    host.env.NPMINSPECT_OUTPUT_DIR = '';
    assert.equal(loadSettings(host).outputDir, path.join(repo, 'temp', 'npm-inspect'));
  });

  it('does not look above the git root', (t) => {
    const { root, host } = setUp(t);
    writeFiles(root, { '.npminspect.toml': 'max_bytes = 5\n' });
    assert.equal(loadSettings(host).maxBytes, DEFAULT_MAX_BYTES);
  });

  it('stops at a bad file or value, and names it', (t) => {
    for (const text of ['x = 1', 'max_bytes = "1"', 'output_dir = 1', 'max_bytes =', 'max_bytes = 0']) {
      const { repo, host } = setUp(t);
      writeFiles(repo, { '.npminspect.toml': text });
      assert.throws(() => loadSettings(host), (error) => {
        assert.ok(error instanceof UsageError);
        assert.ok(error.message.includes(path.join(repo, '.npminspect.toml')), error.message);
        return true;
      });
    }
    for (const value of ['-1', '1.5', '1e3', 'many']) {
      const { host } = setUp(t);
      host.env.NPMINSPECT_MAX_BYTES = value;
      assert.throws(() => loadSettings(host), /env:NPMINSPECT_MAX_BYTES/);
    }
  });
});

it('finds the global config in its own variable, XDG, or the home', (t) => {
  const { root, host } = setUp(t);
  const at = (...parts: string[]) => path.join(root, ...parts, 'config.toml');
  assert.equal(globalConfigPath(host), at('home', '.config', 'npminspect'));
  host.env.XDG_CONFIG_HOME = path.join(root, 'xdg');
  assert.equal(globalConfigPath(host), at('xdg', 'npminspect'));
  host.env.NPMINSPECT_CONFIG_HOME = path.join(root, 'own');
  assert.equal(globalConfigPath(host), at('own'));
});

it('describes each setting with its source', (t) => {
  const { host } = setUp(t);
  host.env.NPMINSPECT_MAX_BYTES = '9';
  const lines = describeSettings(loadSettings(host), host);
  assert.ok(lines.includes('max_bytes: 9 (env:NPMINSPECT_MAX_BYTES)'));
  assert.ok(lines.some((line) => line.startsWith('global config:') && line.endsWith('(not found)')));
});
