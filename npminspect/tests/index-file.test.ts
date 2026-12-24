import assert from 'node:assert/strict';
import path from 'node:path';
import { describe, it } from 'node:test';
import {
  foldTree,
  formatLargeFiles,
  formatTree,
  recommendedPaths,
  renderIndex,
} from '../src/index-file';
import { findLayout, listTree, type Layout } from '../src/layout';
import { tempDir, writeFiles } from './helpers';

const NO_ENTRIES: Layout = { entryPoints: [], unresolved: [] };
const bytes = (lines: string[]) => Buffer.byteLength(`${lines.join('\n')}\n`);
const file = (name: string, size = 10) => ({ name, size });

describe('formatTree', () => {
  const files = ['a/b/1.js', 'a/b/2.js', 'a/3.js', 'c.js'].map((name) => file(name));

  it('lists every file when they fit', () => {
    assert.deepEqual(formatTree(files).at(0), '- tree/a/b/1.js (10 bytes)');
    assert.equal(formatTree(files).length, 4);
    assert.deepEqual(formatTree([]), ['- (none)']);
  });

  it('folds at the deepest level that fits, and keeps the totals', () => {
    const many = Array.from({ length: 50 }, (_, i) => file(`a/b/${i}.js`));
    const lines = formatTree([...many, file('a/3.js'), file('c.js')], 2000, 400);
    assert.match(lines[0]!, /collapsed to keep this list within 400 bytes/);
    assert.deepEqual(lines.slice(1), [
      '- tree/a/b/ (collapsed: 50 files, 500 bytes)',
      '- tree/a/3.js (10 bytes)',
      '- tree/c.js (10 bytes)',
    ]);
  });

  it('cuts the list when the top level is too large', () => {
    const many = Array.from({ length: 100 }, (_, i) => file(`${i}.js`));
    const lines = formatTree(many, 2000, 500);
    assert.ok(bytes(lines) <= 500);
    assert.match(lines.at(-1)!, /truncated: showing \d+ of 100 entries/);
    assert.equal(formatTree(many, 3).at(-1), '- (truncated: showing 3 of 100 entries)');
  });

  it('keeps a strange file name on one line', () => {
    assert.deepEqual(formatTree([file('a\n## b')]), ['- tree/a ## b (10 bytes)']);
  });
});

it('folds tests into one line at the first position', () => {
  const files = [file('a.js'), file('test/1.js'), file('test/sub/2.js'), file('z.js')];
  assert.deepEqual(foldTree(files, NO_ENTRIES), [
    file('a.js'),
    { name: 'test/', size: 20, folded: 2 },
    file('z.js'),
  ]);
});

it('lists large sources by size and marks minified ones', (t) => {
  const dir = tempDir(t);
  const contents = {
    'lines.js': 'let a = 1;\n'.repeat(6000),
    'packed.min.js': 'x'.repeat(70_000),
    'types.d.mts': 'type A = 1;\n'.repeat(5000),
    'lines.js.map': 'x'.repeat(90_000),
    'small.js': 'x',
  };
  writeFiles(dir, contents);
  const files = Object.entries(contents).map(([name, content]) => file(name, content.length));
  assert.deepEqual(formatLargeFiles([...files, { ...file('test/', 99_999), folded: 3 }], dir), [
    '- tree/packed.min.js (70000 bytes, minified)',
    '- tree/lines.js (66000 bytes)',
    '- tree/types.d.mts (60000 bytes)',
  ]);
});

it('recommends the entry point before others, up to 8 paths', () => {
  const others = Array.from({ length: 10 }, (_, i) => ({ subpath: `./${i}`, types: `${i}.d.ts` }));
  const layout: Layout = {
    entryPoints: [{ subpath: '.', types: 'i.d.ts', implementation: 'i.js' }, ...others],
    unresolved: [],
  };
  const files = ['README.de.md', 'README.md', 'i.js', 'package.json'].map((name) => file(name));
  assert.deepEqual(recommendedPaths(files, layout), [
    'package.json',
    'README.md',
    'i.d.ts',
    'i.js',
    '0.d.ts',
    '1.d.ts',
    '2.d.ts',
    '3.d.ts',
  ]);
});

describe('renderIndex', () => {
  const render = (dir: string, manifest: Record<string, unknown>) => {
    const treeDir = path.join(dir, 'tree');
    const files = listTree(treeDir);
    const checkedAt = '2026-01-01T00:00:00.000Z';
    return renderIndex(
      {
        dir,
        state: { status: 'fetched', reason: 'pkg.tgz' },
        release: { checkedAt, name: '@s/pkg', version: '1.0.0', manifest },
      },
      { files, layout: findLayout('@s/pkg', treeDir, files), surface: ['- a: b'] },
    );
  };

  it('has the sections in a fixed order', (t) => {
    const dir = tempDir(t);
    writeFiles(path.join(dir, 'tree'), { 'package.json': '{}', 'index.js': '' });
    const markdown = render(dir, {});
    assert.deepEqual(markdown.match(/^## .*/gm), [
      '## Metadata',
      '## Status',
      '## Recommended paths',
      '## Public surface',
      '## Large files',
      '## File tree',
    ]);
    assert.match(markdown, /- Registry checked: 2026-01-01T00:00:00\.000Z/);
    assert.match(markdown, /## Public surface\n\n- a: b\n/);
  });

  it('shows the metadata, whatever its types are', (t) => {
    const dir = tempDir(t);
    writeFiles(path.join(dir, 'tree'), { 'package.json': '{}', 'index.d.ts': '' });
    const markdown = render(dir, {
      description: 'one\n## two',
      license: { type: 'MIT' },
      engines: ['node', 'rhino'],
      bin: './cli.js',
      scripts: { postinstall: 'node x.js', test: 'x' },
      dependencies: { a: '^1.0.0', native: '1' },
      optionalDependencies: { native: '1' },
      peerDependencies: { react: '*', vue: '*' },
      peerDependenciesMeta: { vue: { optional: true } },
      deprecated: false,
    });
    for (const line of [
      '- Description: one ## two',
      '- License: MIT',
      '- Engines: node, rhino',
      '- Bin: pkg ./cli.js',
      '- Dependencies:\n  - a ^1.0.0\n- Peer dependencies:\n  - react *\n  - vue * (optional)',
      '- Optional dependencies:\n  - native 1',
      '- Install scripts: postinstall (not run)',
      '- Deprecated: no',
      '- Type definitions: bundled',
      '- Entry points: `.`',
    ]) {
      assert.ok(markdown.includes(`${line}\n`), line);
    }
  });
});
