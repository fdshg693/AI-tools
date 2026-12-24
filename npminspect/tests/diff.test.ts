import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { collectApi, comparisonKey } from '../src/api';
import type { CacheEntry } from '../src/cache';
import { NotFoundError, UsageError } from '../src/config';
import { renderDiff, withoutHash, type Side } from '../src/diff';
import { inspect } from '../src/inspect';
import { findLayout, listTree } from '../src/layout';
import { FakeRegistry, tarball, tempDir, writeFiles } from './helpers';

type Files = Record<string, string>;
interface Version {
  files?: Files;
  manifest?: Record<string, unknown>;
}

function sideOf(t: TestContext, version: string, { files, manifest = {} }: Version): Side {
  const dir = tempDir(t);
  const entry: CacheEntry = {
    dir,
    state: files
      ? { status: 'fetched', reason: 'pkg.tgz' }
      : { status: 'metadata-only:over-size', reason: 'too large' },
    release: { checkedAt: '', name: 'pkg', version, manifest },
  };
  if (!files) return { entry };
  const treeDir = path.join(dir, 'tree');
  mkdirSync(treeDir);
  writeFiles(treeDir, { 'package.json': JSON.stringify(manifest), ...files });
  const list = listTree(treeDir);
  const layout = findLayout('pkg', treeDir, list);
  const api = collectApi({ name: 'pkg', treeDir, files: list, entryPoints: layout.entryPoints });
  return { entry, contents: { files: list, layout, api } };
}

/** The comparison of 1.0.0 with 2.0.0. */
function diff(t: TestContext, before: Version, after: Version, byteLimit?: number): string {
  const sides = [sideOf(t, '1.0.0', before), sideOf(t, '2.0.0', after)] as const;
  return renderDiff(sides, (file) => path.basename(file), byteLimit);
}

const types = (before: string, after: string): [Version, Version] => [
  { files: { 'index.d.ts': before } },
  { files: { 'index.d.ts': after } },
];

function section(text: string, title: string): string {
  const [, rest = ''] = text.split(`## ${title}\n\n`);
  return rest.split(/\n(?=## )/)[0]!.trimEnd();
}
const namesOf = (text: string) => section(text, 'Public names');

describe('metadata', () => {
  it('lists what changed in the manifest', (t) => {
    const text = section(
      diff(
        t,
        {
          manifest: {
            engines: { node: '>=16' },
            bin: './cli.js',
            dependencies: { a: '^1', b: '^1', o: '1' },
            optionalDependencies: { o: '1' },
            peerDependencies: { p: '1' },
          },
        },
        {
          manifest: {
            type: 'module',
            engines: { node: '>=20' },
            bin: { pkg: 'cli.js' },
            dependencies: { a: '^2', c: '^1' },
            peerDependencies: { p: '1' },
            peerDependenciesMeta: { p: { optional: true } },
          },
        },
      ),
      'Metadata',
    );
    assert.equal(
      text,
      `- Engines:
  - changed: node >=16 -> >=20
- Type: commonjs -> module
- Bin: unchanged (1)
- Dependencies:
  - removed: b ^1
  - added: c ^1
  - changed: a ^1 -> ^2
- Peer dependencies:
  - changed: p 1 -> 1 (optional)
- Optional dependencies:
  - removed: o 1
- Entry points: 1 -> 1`,
    );
  });

  it('lists entry points, without blocked ones, before the names', (t) => {
    const text = diff(
      t,
      { files: {}, manifest: { exports: { '.': './a.js', './old': './a.js', './x': './a.js' } } },
      { files: {}, manifest: { exports: { '.': './a.js', './new': './a.js', './x': null } } },
    );
    assert.match(text, /#### Removed entry points \(2\)\n\n- \.\/old\n- \.\/x\n/);
    assert.match(text, /#### Added entry points \(1\)\n\n- \.\/new\n/);
    assert.ok(text.indexOf('Removed entry points') < text.indexOf('## Public names'));
  });

  it('says when only one version limits the paths', (t) => {
    const text = diff(t, {}, { manifest: { exports: './a.js' } });
    assert.match(text, /Only 1\.0\.0 has no `exports`/);
    assert.doesNotMatch(diff(t, {}, {}), /has no `exports`/);
  });

  it('is all there is when a version has no files', (t) => {
    const text = diff(t, { files: { 'index.js': '' } }, {});
    assert.match(text, /## Notes\n\n- 2\.0\.0 has no files here \(too large\)/);
    assert.doesNotMatch(text, /## (?:Files|Public names)/);
  });
});

describe('files', () => {
  it('compares contents, and counts tests', (t) => {
    const text = diff(
      t,
      { files: { 'a.txt': 'one', 'b.txt': 'b', 'same.txt': 's', 'test/x.txt': '1' } },
      { files: { 'a.txt': 'two', 'c.txt': 'cc', 'same.txt': 's', 'test/x.txt': '2' } },
    );
    assert.equal(
      section(text, 'Files'),
      `#### Removed (1)

- tree/b.txt (1 bytes)

#### Added (1)

- tree/c.txt (2 bytes)

#### Changed (1)

- tree/a.txt (3 -> 3 bytes)

- In test directories and bundled \`node_modules\`: 0 removed, 0 added, 1 changed`,
    );
  });

  it('matches bundled files whose names have a hash', (t) => {
    const text = diff(
      t,
      {
        files: {
          'dist/index-gE3uGlDW.d.ts': 'a',
          'dist/same-ABCDEFG2.js': 's',
          'dist/word-krZefcrg.js': 'w',
          'dist/chunk-AAAAAAA2.js': '1',
          'dist/chunk-BBBBBBB2.js': '2',
        },
      },
      {
        files: {
          'dist/index-3H9aarcE.d.ts': 'bb',
          'dist/same-ABCDEFG3.js': 's',
          'dist/word-D9y8RRq8.js': 'w',
          'dist/chunk-CCCCCCC2.js': '1',
          'dist/only-CCCCCCC2.js': '1',
        },
      },
    );
    assert.equal(
      section(text, 'Files'),
      `#### Added (1)

- tree/dist/only-CCCCCCC2.js (1 bytes)

#### Changed (2)

- tree/dist/chunk-*.js (2 -> 1 files, 2 -> 1 bytes)
- tree/dist/index-*.d.ts (1 -> 2 bytes)`,
    );
  });

  it('does not take words for hashes', () => {
    for (const name of [
      'a/_baseTrim.js',
      'x-internal.d.ts',
      'x-MyWidget.js',
      'x.min.js',
      'ABCDEFG2.js',
    ]) {
      assert.equal(withoutHash(name), name);
    }
    assert.equal(withoutHash('d-ABCDEFG2/m.0123456789abcdef.js'), 'd-ABCDEFG2/m.*.js');
  });
});

describe('public names', () => {
  it('lists removed, added, and changed names', (t) => {
    const text = diff(
      t,
      ...types(
        'export declare const a: 1;\nexport declare function f(x: string): void;\nexport type S = 1;',
        '\nexport declare const b: 1;\nexport declare function f(x: number): void;\nexport type S = 1;',
      ),
    );
    assert.equal(
      namesOf(text),
      `### .

- Names: 3 -> 3

#### Removed (1)

- a: tree/index.d.ts:1-1 const a: 1

#### Added (1)

- b: tree/index.d.ts:2-2 const b: 1

#### Changed (1)

- f
  - 1.0.0: tree/index.d.ts:2-2 function f(x: string): void
  - 2.0.0: tree/index.d.ts:3-3 function f(x: number): void`,
    );
  });

  it('ignores where and how a definition is written', (t) => {
    const text = diff(
      t,
      { files: { 'index.d.ts': "export type T = { a: 'x', b(\n  c: 1,\n): void };" } },
      {
        files: {
          'index.d.ts': "export * from './chunk.js';",
          'chunk.d.ts': '\n/** Doc */\nexport type T = {a: "x"; b(c: 1): void;};',
        },
      },
    );
    assert.equal(namesOf(text), '- No differences: `.`');
  });

  it('shows a value that became a type', (t) => {
    const source = (kind: string) => ({
      files: {
        'index.d.ts': `export ${kind}{ C } from './c.js';`,
        'c.d.ts': 'export declare class C {}',
      },
    });
    const text = namesOf(diff(t, source(''), source('type ')));
    assert.match(text, /- C\n  - 1\.0\.0: \S+ class C\n  - 2\.0\.0: \S+ class C \(type only\)$/);
  });

  it('shows only the overloads that differ', (t) => {
    const f = (type: string) => `export declare function f(a: ${type}): void;`;
    const text = namesOf(diff(t, ...types(f('1') + f('2'), f('2') + f('1') + f('3'))));
    assert.match(text, /1\.0\.0: \S+ \(2 definitions, all of them in both versions\)/);
    assert.match(text, /2\.0\.0: \S+ function f\(a: 3\): void \(1 of 3 definitions\)/);
    assert.equal(
      namesOf(diff(t, ...types(f('1') + f('2'), f('2') + f('1')))),
      '- No differences: `.`',
    );
  });

  it('lists the same difference once', (t) => {
    const version = (type: string): Version => ({
      manifest: { exports: { '.': './a.js', './b': './b.js', './c': './c.js' } },
      files: {
        'a.js': '',
        'b.js': '',
        'c.js': '',
        'a.d.ts': `export declare const x: ${type};\nexport * as ns from './a.js';`,
        // A copy, as bundlers make them.
        'b.d.ts': `\nexport declare const x: ${type};`,
        'c.d.ts': 'export {};',
      },
    });
    const text = namesOf(diff(t, version('1'), version('2')));
    assert.match(text, /^- Only differences that are listed under other entry points: `\.\/b`\n/);
    assert.match(text, /\n- No differences: `\.\/c`\n/);
    assert.match(text, /  - Also in: pkg\/b#x\n/);
    assert.match(text, /- Some of these are also in the namespaces: `ns`/);
    assert.equal(text.match(/const x: 1/g)?.length, 1);
  });

  it('compares the names in a namespace', (t) => {
    const source = (body: string) => `export declare namespace N { ${body} }`;
    const text = namesOf(diff(t, ...types(source('const a: 1;'), source('const b: 1;'))));
    assert.match(text, /- N\.a: .*const a: 1/);
    assert.match(text, /- N\.b: .*const b: 1/);
  });

  it('compares declared modules, and says which exist only once', (t) => {
    const module = (name: string, type: string) =>
      `declare module "${name}" { export const x: ${type}; }`;
    const text = namesOf(
      diff(t, ...types(module('fs', '1') + module('old', '1'), module('fs', '2'))),
    );
    assert.match(text, /^- Only in 1\.0\.0: `old`\n\n### fs\n/);
  });

  it('warns about lists that are not certain', (t) => {
    const star = { 'index.d.ts': "export * from 'dep';\nexport declare const x: 1;" };
    const text = diff(
      t,
      { files: star },
      { files: { 'index.js': 'export const y = 1;' }, manifest: { type: 'module' } },
    );
    assert.match(text, /- Only 1\.0\.0 has type definitions\./);
    assert.match(text, /- The list of names may be incomplete for: `\.`/);
    assert.match(text, /- Partial \(1\.0\.0\): `export \* from "dep"`/);
  });

  it('warns about names that a bundler makes up', (t) => {
    const source = (name: string) =>
      `type ${name} = 1;\nexport declare const x: ${name};\nexport {};`;
    assert.match(diff(t, ...types(source('T'), source('T$1'))), /such as `Name\$1`/);
  });
});

describe('members', () => {
  it('compares members of classes and interfaces, but no private ones', (t) => {
    const text = diff(
      t,
      ...types(
        `export declare class C { constructor(a: 1); static s: 1; m(): 1; gone: 1; private p: 1; _q: 1; #r; }
export interface I { (a: 1): void; [Symbol.iterator](): 1 }`,
        `export declare class C { constructor(a: 2); static s: 2; m(): 1; come: 1; private z: 1; }
export interface I { (a: 2): void; [Symbol.iterator](): 2 }`,
      ),
    );
    const titles = namesOf(text).match(/^(?:####|- [^N]).*$/gm)!;
    assert.deepEqual(
      titles.map((line) => line.replace(/: tree.*/, '')),
      [
        '#### Removed members (1)',
        '- C.gone',
        '#### Added members (1)',
        '- C.come',
        '#### Changed members (4)',
        '- C.constructor',
        '- C.s',
        '- I.(call)',
        '- I.[Symbol.iterator]',
      ],
    );
  });

  it('lists an inherited member once, under the class that defines it', (t) => {
    const source = (type: string) => `
export declare class A<T> extends Base<T> {}
export declare class Base<T> { m(a: T): ${type} }
export declare class Z extends Base<string> {}`;
    const text = namesOf(diff(t, ...types(source('1'), source('2'))));
    assert.match(text, /#### Changed members \(1\)\n\n- Base\.m\n.*\n.*\n  - Also in: A\.m, Z\.m$/);
  });

  it('says when a base class is out of sight', (t) => {
    const source = (body: string) =>
      `import { D } from 'dep';\nexport declare class C extends D { ${body} }`;
    const text = namesOf(diff(t, ...types(source('a: 1'), source(''))));
    assert.match(text, /base classes outside the package \(1\)\n\n- C: D\n/);
  });

  it('reads classes in JavaScript', (t) => {
    const source = (name: string): Version => ({
      files: {
        'index.js': `function C() {}\nC.prototype.${name} = function (a) {};\nexports.C = C;`,
      },
    });
    const text = namesOf(diff(t, source('a'), source('b')));
    assert.match(text, /#### Removed members \(1\)\n\n- C\.a: /);
    assert.match(text, /#### Added members \(1\)\n\n- C\.b: /);
  });
});

describe('types that are not exported', () => {
  it('lists what changed in a type behind a public name', (t) => {
    const source = (options: string, level: string) => `
interface Options { a?: 1; ${options} }
type Level = ${level};
declare const LEVELS: readonly [Level];
export declare const run: (options?: Options) => void;
export declare class C { m(level: typeof LEVELS): void }
export {};`;
    const text = namesOf(
      diff(t, ...types(source('b: 1; gone: 1', '1'), source('b: 2; come: 1', '2'))),
    );
    assert.equal(
      text,
      `### .

- Names: 2 -> 2

#### Changed types that are not exported (1)

- Level
  - 1.0.0: tree/index.d.ts:3-3 type Level = 1
  - 2.0.0: tree/index.d.ts:3-3 type Level = 2
  - Used by: C

#### Removed members of types that are not exported (1)

- Options.gone: tree/index.d.ts:2-2 gone: 1
  - Used by: run

#### Added members of types that are not exported (1)

- Options.come: tree/index.d.ts:2-2 come: 1
  - Used by: run

#### Changed members of types that are not exported (1)

- Options.b
  - 1.0.0: tree/index.d.ts:2-2 b: 1
  - 2.0.0: tree/index.d.ts:2-2 b: 2
  - Used by: run`,
    );
  });

  it('lists it once, and leaves out what another entry point exports', (t) => {
    const version = (type: string): Version => ({
      manifest: { exports: { '.': './a.js', './b': './b.js', './c': './c.js' } },
      files: {
        'a.js': '',
        'b.js': '',
        'c.js': '',
        'types.d.ts': `export interface Hidden { x: ${type} }\nexport interface Shown { y: ${type} }`,
        'a.d.ts': "import { Hidden } from './types.js';\nexport declare const a: Hidden;",
        'b.d.ts': "export declare function b(): import('./types.js').Hidden;",
        'c.d.ts':
          "import { Shown } from './types.js';\nexport { Shown };\nexport declare const c: Shown;",
      },
    });
    const text = namesOf(diff(t, version('1'), version('2')));
    assert.match(text, /^- Only differences that are listed under other entry points: `\.\/b`\n/);
    assert.match(text, /- Hidden\.x\n.*\n.*\n  - Used by: a, pkg\/b#b\n/);
    assert.match(text, /#### Changed members \(1\)\n\n- Shown\.y\n/);
    assert.equal(text.match(/^- (?:Hidden|Shown)/gm)?.length, 2);
  });

  it('keeps types with the same name apart, and lists members of a public class once', (t) => {
    const version = (type: string): Version => ({
      files: {
        'index.d.ts': `export * from './a.js';\nexport * from './b.js';`,
        'a.d.ts':
          'interface Options { a: 1 }\nexport declare function a(o: Options): void;\nexport {};',
        'b.d.ts': `interface Options { b: ${type} }
declare class Base { m(): ${type} }
export declare class B extends Base { constructor(o: Options); base: Base }
export {};`,
      },
    });
    const text = namesOf(diff(t, version('1'), version('2')));
    assert.deepEqual(text.match(/^(?:####|- [^N]).*$/gm), [
      '#### Changed members (1)',
      '- B.m',
      '#### Changed members of types that are not exported (1)',
      '- Options.b',
    ]);
  });

  it('has no difference when the type only moved or got a new name from a bundler', (t) => {
    const source = (name: string) =>
      `interface ${name} { next?: ${name}; a: 1 }\nexport declare const x: 1;\nexport declare class C { private p: ${name} }\nexport {};`;
    assert.equal(namesOf(diff(t, ...types(source('T'), source('U')))), '- No differences: `.`');
  });
});

describe('size', () => {
  const lines = (count: number, type: string) =>
    Array.from({ length: count }, (_, i) => `export declare const n${i}: ${type};`).join('\n');

  it('lists at most 200 items', (t) => {
    const text = diff(t, ...types('export {};', lines(201, '1')));
    assert.match(text, /#### Added \(201\)\n/);
    assert.match(text, /- \(truncated: showing 200 of 201\)/);
  });

  it('gives up details first, and then names', (t) => {
    const versions = types(lines(100, '1'), lines(100, '2'));
    const small = diff(t, ...versions, 6000);
    assert.ok(Buffer.byteLength(small) <= 6000);
    assert.match(small, /#### Changed \(100; details of the first \d+\)/);
    assert.match(small, /\n- n99\n/);
    assert.match(small, /- This file would be too large/);
    const smaller = diff(t, ...versions, 1100);
    assert.ok(Buffer.byteLength(smaller) <= 1100);
    assert.match(smaller, /truncated: showing \d+ of 100/);
  });

  it('cuts long signatures to where they differ', (t) => {
    const union = (last: string) =>
      `export type T = ${Array.from({ length: 100 }, (_, i) => `'v${i}'`).join(' | ')} | ${last};`;
    const text = diff(t, ...types(union("'a'"), union("'b'")));
    assert.match(text, /1\.0\.0: \S+ ….*'v99' \| 'a'\n.*2\.0\.0: \S+ ….*'v99' \| 'b'/);
  });
});

it('compares signatures by their tokens', () => {
  const same = [
    ['{ a: 1; }', '{a:1}'],
    ["type A = | 'x' | 'y'", 'type A = "x"|"y"'],
    ['f(a, b,): void', 'f(a, b): void'],
  ] as const;
  for (const [a, b] of same) assert.equal(comparisonKey(a), comparisonKey(b));
  assert.notEqual(comparisonKey("'a b'"), comparisonKey("'ab'"));
});

describe('inspect with diff', { concurrency: 4 }, () => {
  function setUp(t: TestContext) {
    const outputDir = tempDir(t);
    const registries = ['1.0.0-beta.2', '1.0.0-beta.11', '1.0.0'].map(
      (version) =>
        new FakeRegistry({ name: 'pkg', version, data: tarball({ 'index.js': `// ${version}` }) }),
    );
    const requests: string[] = [];
    const run = (spec: string, wanted: string, options: object = {}) =>
      inspect(spec, {
        outputDir,
        maxBytes: 100_000,
        diff: wanted,
        fetcher: async (url, init) => {
          requests.push(url);
          const last = registries.at(-1)!;
          const found = registries.find(({ pkg }) => {
            return url.endsWith(`/${pkg.version}`) || url.endsWith(`-${pkg.version}.tgz`);
          });
          return (found ?? last).fetch(url, init);
        },
        ...options,
      });
    return { outputDir, requests, run };
  }

  it('goes from the older version to the newer one, in any order', async (t) => {
    const { outputDir, run } = setUp(t);
    const outcome = await run('pkg@1.0.0-beta.11', '1.0.0-beta.2');
    assert.equal(outcome.exitCode, 0);
    const file = path.join(outputDir, 'pkg', 'diff', '1.0.0-beta.2..1.0.0-beta.11.md');
    assert.equal(outcome.diffPath, file);
    assert.match(readFileSync(file, 'utf8'), /^# pkg 1\.0\.0-beta\.2 -> 1\.0\.0-beta\.11\n/);
    for (const version of ['1.0.0-beta.2', '1.0.0-beta.11']) {
      assert.ok(existsSync(path.join(outputDir, 'pkg', version, 'index.md')));
    }
  });

  it('sends nothing when both are cached', async (t) => {
    const { requests, run } = setUp(t);
    await run('pkg', '1.0.0-beta.2');
    const before = requests.length;
    await run('pkg@1.0.0', '1.0.0-beta.2');
    assert.equal(requests.length, before);
  });

  it('writes nothing for the same or a missing version', async (t) => {
    const { outputDir, run } = setUp(t);
    await assert.rejects(run('pkg@1.0.0', '1.0.0+build'), UsageError);
    await assert.rejects(run('pkg', '1.0.0'), UsageError);
    await assert.rejects(run('pkg', '^1'), UsageError);
    await assert.rejects(run('pkg', '1.0.0-beta.2', { symbol: 'a' }), UsageError);
    await assert.rejects(run('pkg', '9.0.0'), NotFoundError);
    assert.deepEqual(readdirSync(outputDir), []);
  });

  it('compares the metadata when files are missing', async (t) => {
    const { run } = setUp(t);
    const outcome = await run('pkg', '1.0.0-beta.2', { maxBytes: 10 });
    assert.equal(outcome.exitCode, 4);
    assert.match(readFileSync(outcome.diffPath!, 'utf8'), /only the metadata is compared/);
  });
});
