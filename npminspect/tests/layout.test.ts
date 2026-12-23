import assert from 'node:assert/strict';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { findLayout, foldableDir, listTree } from '../src/layout';
import { tempDir, writeFiles } from './helpers';

function layoutOf(t: TestContext, manifest: object, files: string[], name = 'pkg') {
  const dir = path.join(tempDir(t), 'node_modules', 'outer', 'tree');
  const contents = Object.fromEntries(files.map((file) => [file, '']));
  writeFiles(dir, { ...contents, 'package.json': JSON.stringify(manifest) });
  // A real node_modules above the cache must not be found.
  writeFiles(path.join(dir, '..', '..'), { 'pkg/index.d.ts': '', '@types/pkg/index.d.ts': '' });
  return findLayout(name, dir, listTree(dir));
}

describe('findLayout', () => {
  it('uses main and types without exports', (t) => {
    const layout = layoutOf(t, { main: './lib', types: 'lib/types.d.ts' }, [
      'lib/index.js',
      'lib/types.d.ts',
    ]);
    assert.deepEqual(layout.entryPoints, [
      { subpath: '.', types: 'lib/types.d.ts', implementation: 'lib/index.js' },
    ]);
  });

  it('falls back to index.js, and finds the declarations next to it', (t) => {
    const layout = layoutOf(t, {}, ['index.js', 'index.d.ts'], '@s/pkg');
    assert.deepEqual(layout.entryPoints, [
      { subpath: '.', types: 'index.d.ts', implementation: 'index.js' },
    ]);
  });

  it('reports a package without type definitions', (t) => {
    const layout = layoutOf(t, { main: 'a' }, ['a.js']);
    assert.deepEqual(layout.entryPoints, [{ subpath: '.', implementation: 'a.js' }]);
  });

  it('resolves conditions in order, and nested ones', (t) => {
    const layout = layoutOf(
      t,
      {
        exports: {
          './b': { require: './b.cjs' },
          '.': {
            browser: './browser.js',
            import: { types: './a.d.mts', default: './a.mjs' },
            require: './a.cjs',
          },
        },
      },
      ['browser.js', 'a.d.mts', 'a.mjs', 'a.cjs', 'b.cjs', 'b.d.cts'],
    );
    assert.deepEqual(layout.entryPoints, [
      { subpath: '.', types: 'a.d.mts', implementation: 'a.mjs' },
      { subpath: './b', types: 'b.d.cts', implementation: 'b.cjs' },
    ]);
  });

  it('finds types that only a require can see', (t) => {
    const exports = { import: './a.mjs', require: { types: './a.d.cts', default: './a.cjs' } };
    const layout = layoutOf(t, { exports }, ['a.mjs', 'a.d.cts', 'a.cjs']);
    assert.deepEqual(layout.entryPoints, [
      { subpath: '.', types: 'a.d.cts', implementation: 'a.mjs' },
    ]);
  });

  it('understands typesVersions', (t) => {
    const typesVersions = { '>=4.0': { '*': ['new/*'] } };
    const layout = layoutOf(t, { types: 'index.d.ts', typesVersions }, [
      'index.d.ts',
      'new/index.d.ts',
    ]);
    assert.equal(layout.entryPoints[0]?.types, 'new/index.d.ts');
  });

  it('does not resolve patterns and JSON, and leaves out blocked paths', (t) => {
    const exports = {
      '.': './a.js',
      './*': './*.js',
      './dir/': './dir/',
      './package.json': './package.json',
      './private': null,
      './gone': './gone.js',
    };
    const layout = layoutOf(t, { exports }, ['a.js']);
    assert.deepEqual(layout.entryPoints, [
      { subpath: '.', implementation: 'a.js' },
      { subpath: './gone' },
    ]);
    assert.deepEqual(layout.unresolved, ['./*', './dir/', './package.json']);
  });

  it('accepts a broken package.json', (t) => {
    const dir = tempDir(t);
    writeFiles(dir, { 'package.json': '{', 'index.js': '' });
    assert.deepEqual(findLayout('pkg', dir, listTree(dir)).entryPoints, [
      { subpath: '.', implementation: 'index.js' },
    ]);
  });
});

it('folds tests and bundled dependencies, but not a directory with an entry point', () => {
  const layout = { entryPoints: [{ subpath: './test', types: 'test/index.d.ts' }], unresolved: [] };
  assert.equal(foldableDir('test/index.d.ts', layout), undefined);
  assert.equal(foldableDir('lib/__tests__/deep/a.js', layout), 'lib/__tests__/');
  assert.equal(foldableDir('node_modules/a/test/b.js', layout), 'node_modules/');
  assert.equal(foldableDir('testing/a.js', layout), undefined);
  assert.equal(foldableDir('tests', layout), undefined);
});
