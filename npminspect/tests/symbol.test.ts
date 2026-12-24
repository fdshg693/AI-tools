import assert from 'node:assert/strict';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { SYMBOL_MATCH_LIMIT, UsageError } from '../src/config';
import { findLayout, listTree } from '../src/layout';
import { findSymbol } from '../src/surface';
import { parseSymbol, searchSymbol } from '../src/symbol';
import { tempDir, writeFiles } from './helpers';

type Files = Record<string, string>;

function inputOf(t: TestContext, files: Files, manifest: object = {}) {
  const treeDir = path.join(tempDir(t), 'tree');
  writeFiles(treeDir, { 'package.json': JSON.stringify(manifest), ...files });
  const list = listTree(treeDir);
  const { entryPoints } = findLayout('pkg', treeDir, list);
  return { name: 'pkg', treeDir, files: list, entryPoints };
}

const search = (t: TestContext, files: Files, symbol: string, manifest?: object) =>
  searchSymbol(inputOf(t, files, manifest), parseSymbol(symbol));

const ESM = { type: 'module' };

describe('parseSymbol', () => {
  it('splits the entry point and the names', () => {
    assert.deepEqual(parseSymbol('@s/p/v4#A.b'), {
      text: '@s/p/v4#A.b',
      module: '@s/p/v4',
      parts: ['A', 'b'],
    });
    assert.deepEqual(parseSymbol('$a_1').parts, ['$a_1']);
  });

  it('rejects anything else', () => {
    for (const text of ['', 'a..b', 'a b', 'a.', '1a', '#a', 'a#', 'a#b#c', 'a/b']) {
      assert.throws(() => parseSymbol(text), UsageError, text);
    }
  });
});

describe('definitions', () => {
  it('finds public names in all entry points, or only in the given one', (t) => {
    const manifest = {
      exports: { '.': './a.d.ts', './b': './b.d.ts', './c': './c.d.ts' },
    };
    const files = {
      'a.d.ts': 'export interface A { x: 1 }',
      'b.d.ts': "export { A } from './a.js';",
      'c.d.ts': '\nexport interface A { y: 2 }',
    };
    const [a, c] = ['a.d.ts:1-1: interface A', 'c.d.ts:2-2: interface A'];
    assert.deepEqual(search(t, files, 'A', manifest), {
      lines: [a, c],
      notes: [],
    });
    assert.deepEqual(search(t, files, 'pkg/c#A', manifest).lines, [c]);
    assert.deepEqual(search(t, files, 'pkg#A', manifest).lines, [a]);
    assert.deepEqual(search(t, files, 'pkg/x#A', manifest), {
      lines: [],
      notes: ['symbol not found: pkg/x#A', 'no exports found for the entry point "pkg/x"'],
    });
  });

  it('reports overloads and merged declarations', (t) => {
    const source =
      'export interface Z { min(a: 1): void; min(a: 2): void }\nexport declare const Z: 1;';
    const files = { 'index.d.ts': source };
    assert.deepEqual(search(t, files, 'Z').lines, [
      'index.d.ts:2-2: const Z: 1',
      'index.d.ts:1-1: interface Z',
    ]);
    assert.deepEqual(search(t, files, 'Z.min').lines, [
      'index.d.ts:1-1: min(a: 1): void (in Z)',
      'index.d.ts:1-1: min(a: 2): void (in Z)',
    ]);
  });

  it('names the class of an inherited member, and a base that is missing', (t) => {
    const files = {
      'index.d.ts':
        "import { Base } from './base.js';\nexport declare class Child extends Base<1> { own: 1 }",
      'base.d.ts':
        "import { Dep } from 'dep';\nexport declare class Base<T> extends Dep {\n" +
        '  constructor(a: T);\n  static make(): void;\n  get(): T;\n}',
    };
    const missing = (name: string) =>
      `Child may get ${name} from a base that is not in this package: Dep`;
    assert.deepEqual(search(t, files, 'Child.get'), {
      lines: ['base.d.ts:5-5: get(): T (in Base)'],
      notes: ['Child inherits get from Base in base.d.ts', missing('get')],
    });
    assert.deepEqual(search(t, files, 'Child.make').lines, [
      'base.d.ts:4-4: static make(): void (in Base)',
    ]);
    assert.deepEqual(search(t, files, 'Child.constructor').lines, [
      'base.d.ts:3-3: constructor(a: T) (in Base)',
    ]);
    assert.deepEqual(search(t, files, 'Child.own').notes, []);
    assert.deepEqual(search(t, files, 'Child.nope'), {
      lines: [],
      notes: ['symbol not found: Child.nope', 'Child: index.d.ts:2-2', missing('nope')],
    });
  });

  it('goes through namespaces and values', (t) => {
    const files = {
      'index.d.ts': "export * as ns from './a.js';\nexport declare const o: { p: { q: 1 } };",
      'a.d.ts': 'export declare namespace N { function f(): void }',
    };
    assert.deepEqual(search(t, files, 'ns.N.f').lines, ['a.d.ts:1-1: function f(): void (in N)']);
    assert.deepEqual(search(t, files, 'o.p.q').lines, ['index.d.ts:2-2: q: 1 (in o)']);
    assert.deepEqual(search(t, files, 'ns').lines, ['a.d.ts:1-1: module']);
  });

  it('takes the value of export = by its own name', (t) => {
    const files = {
      'index.d.ts': 'declare function mini(): void;\nexport = mini;',
    };
    for (const name of ['mini', 'default']) {
      assert.deepEqual(search(t, files, name).lines, ['index.d.ts:1-1: function mini(): void']);
    }
  });

  it('names the dependency of a re-export', (t) => {
    const files = {
      'index.d.ts': "export { a } from 'dep';",
      'x.js': 'function a() {}',
    };
    assert.deepEqual(search(t, files, 'a'), {
      lines: [],
      notes: ['symbol not found: a', 'a comes from "dep"'],
    });
  });

  it('finds the names of declared modules', (t) => {
    const files = {
      'index.d.ts': 'declare module "fs" { export function read(): void; }',
    };
    const lines = ['index.d.ts:1-1: function read(): void'];
    assert.deepEqual(search(t, files, 'fs#read'), { lines, notes: [] });
    assert.deepEqual(search(t, files, 'read').lines, lines);
  });
});

describe('names that are not public', () => {
  const FILES = {
    'index.d.ts': 'export {};',
    'a.d.ts': 'declare class Hidden extends Root { m(): void }\ndeclare class Root { r: 1 }',
    'lib/a.js':
      'exports.Tool = void 0;\nexports.Tool = Tool;\nfunction Tool() { function inner() {} }\n' +
      "Tool.prototype.run = function () {};\nmodule.exports = { Tool, x: require('./x') };",
    'test/a.js': 'class Hidden { m() {} }',
    'a.min.js': `class Hidden{};${'x;'.repeat(400)}`,
  };

  it('searches every file, type definitions first and tests last', (t) => {
    const lines = ['a.d.ts:1-1: m(): void (in Hidden)', 'test/a.js:1-1: m() (in Hidden)'];
    assert.deepEqual(search(t, FILES, 'Hidden.m').lines, lines);
    assert.deepEqual(search(t, FILES, 'm').lines, lines);
    assert.deepEqual(search(t, FILES, 'pkg#Hidden').lines, []);
  });

  it('reads assignments, and skips those that only name something', (t) => {
    assert.deepEqual(search(t, FILES, 'Tool').lines, ['lib/a.js:3-3: function Tool()']);
    assert.deepEqual(search(t, FILES, 'Tool.run').lines, [
      'lib/a.js:4-4: Tool.prototype.run = function ()',
    ]);
    for (const name of ['inner', 'x', 'tool']) {
      const { lines, notes } = search(t, FILES, name);
      assert.deepEqual([lines, notes[0]], [[], `symbol not found: ${name}`]);
    }
    assert.deepEqual(search(t, FILES, 'x').notes.slice(1), [
      '1 minified files contain the text and were not searched',
    ]);
  });

  it('finds inherited members', (t) => {
    const { lines, notes } = search(t, FILES, 'Hidden.r');
    assert.deepEqual(lines, ['a.d.ts:2-2: r: 1 (in Root)']);
    assert.ok(notes.includes('Hidden inherits r from Root in a.d.ts'));
  });

  it('stops at the limit', (t) => {
    const source = 'declare function f(): void;\n'.repeat(SYMBOL_MATCH_LIMIT + 3);
    const { lines, notes } = search(t, { 'a.d.ts': source }, 'f');
    assert.equal(lines.length, SYMBOL_MATCH_LIMIT);
    assert.deepEqual(notes, ['3 more matches not shown']);
  });
});

describe('implementations', () => {
  it('follows the JavaScript of the entry point', (t) => {
    const files = {
      'index.d.ts':
        'export declare function utc(): void;\nexport declare class A { constructor(); m(): void; f: 1; g: 1 }\n' +
        'export interface I { m(): void }',
      'index.js': "export { create as utc } from './b.js';\nexport { A } from './b.js';",
      'b.js':
        'export function create() {}\nclass Base { m() {} g; }\n' +
        'export var A = class extends Base {\n  constructor() { super(); this.f = 1; }\n};',
    };
    const of = (symbol: string) => search(t, files, symbol, ESM);
    assert.deepEqual(of('utc'), {
      lines: ['index.d.ts:1-1: function utc(): void', 'b.js:1-1: implementation of utc'],
      notes: [],
    });
    assert.equal(of('A').lines[1], 'b.js:3-5: implementation of A');
    assert.equal(of('A.m').lines[1], 'b.js:2-2: implementation of A.m');
    assert.equal(of('A.constructor').lines[1], 'b.js:4-4: implementation of A.constructor');
    assert.equal(of('A.f').lines[1], 'b.js:4-4: implementation of A.f');
    assert.deepEqual(of('A.g'), {
      lines: ['index.d.ts:2-2: g: 1 (in A)'],
      notes: ['the implementation of A.g was not found: Grep b.js'],
    });
    assert.deepEqual(of('I.m'), {
      lines: ['index.d.ts:3-3: m(): void (in I)'],
      notes: [],
    });
  });

  it('does not use a line that only passes a name on, or a minified file', (t) => {
    const types = 'export declare const a: 1;';
    for (const code of [
      'Object.defineProperty(exports, "a", { get: function () { return 1; } });',
      'exports.a = make();',
      `exports.a = function () {};${'x;'.repeat(400)}`,
    ]) {
      const { lines, notes } = search(t, { 'index.d.ts': types, 'index.js': code }, 'a');
      assert.equal(lines.length, 1, code);
      assert.deepEqual(notes, ['the implementation of a was not found: Grep index.js'], code);
    }
  });

  it('says where the class is when the member is not there', (t) => {
    const files = {
      'index.d.ts': 'export declare class A { m(): void }',
      'index.js': '\nexport class A {}',
    };
    assert.deepEqual(search(t, files, 'A.m', ESM).notes, [
      'the implementation of A.m was not found: Grep index.js:2-2 (A)',
    ]);
  });

  it('points at the file next to the type definition when the entry point does not lead there', (t) => {
    const manifest = {
      ...ESM,
      exports: { types: './dist/types/index.d.ts', default: './dist/index.js' },
    };
    const files = {
      'dist/types/index.d.ts': "export type { A } from './a.js';",
      'dist/types/a.d.ts': 'export declare class A { m(): void }',
      'dist/index.js': 'export {};',
      'dist/cjs/a.js': 'class A { m() {} }',
      'dist/a.js': 'class A { m() {} }',
      'dist/b/a.js': 'class A { m() {} }',
    };
    const notes = (symbol: string, other: Files = {}) =>
      search(t, { ...files, ...other }, symbol, manifest).notes;
    const grep = (symbol: string, file: string) => [
      `the implementation of ${symbol} was not found: Grep ${file}`,
    ];
    assert.deepEqual(notes('A'), grep('A', 'dist/a.js'));
    assert.deepEqual(notes('A.m'), grep('A.m', 'dist/a.js'));
    // Without the name in it, or minified, it is of no use.
    const useless = {
      'dist/a.js': '',
      'dist/cjs/a.js': '',
      'dist/b/a.js': `class A {}${'x;'.repeat(400)}`,
    };
    assert.deepEqual(notes('A', useless), grep('A', 'dist/index.js'));
  });

  // Name at 1:24 -> src/a.ts 2:16, the overload.
  const map = (mappings: string) =>
    JSON.stringify({
      version: 3,
      sources: ['a.ts'],
      sourceRoot: '../src/',
      names: [],
      mappings,
    });
  const mapped = {
    'dist/a.d.ts': 'export declare function f(): void;',
    'src/a.ts': '\nexport function f(): void;\nexport function f() {}',
    'dist/a.js': 'export function f() {}',
  };
  const manifest = { ...ESM, exports: './dist/a.js' };

  it('prefers the source map of the type definitions', (t) => {
    const files = { ...mapped, 'dist/a.d.ts.map': map('wBACgB') };
    assert.deepEqual(search(t, files, 'f', manifest).lines, [
      'dist/a.d.ts:1-1: function f(): void',
      'src/a.ts:3-3: implementation of f',
    ]);
  });

  it('ignores a map that is broken or leads to another name', (t) => {
    for (const text of ['{', map('wBACA')]) {
      const files = { ...mapped, 'dist/a.d.ts.map': text };
      assert.equal(
        search(t, files, 'f', manifest).lines[1],
        'dist/a.js:1-1: implementation of f',
        text,
      );
    }
  });

  it('has none for a package without type definitions', (t) => {
    const files = {
      'index.js': 'exports.a = function () {};\nexports.a.b = 1;',
    };
    assert.deepEqual(search(t, files, 'a'), {
      lines: ['index.js:1-1: exports.a = function ()'],
      notes: [],
    });
  });
});

it('gives the same result from the worker, with the prefix', async (t) => {
  const input = inputOf(t, { 'index.d.ts': 'export declare const a: 1;' });
  assert.deepEqual(await findSymbol(input, { ...parseSymbol('a'), prefix: 'out/tree/' }), {
    lines: ['out/tree/index.d.ts:1-1: const a: 1'],
    notes: [],
  });
});
