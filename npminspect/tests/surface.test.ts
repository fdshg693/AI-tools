import assert from 'node:assert/strict';
import path from 'node:path';
import { describe, it, type TestContext } from 'node:test';
import { findLayout, listTree } from '../src/layout';
import type { PublicName } from '../src/program';
import { formatName, formatSurface, readSurface, type SurfaceInput } from '../src/surface';
import { collectSurface } from '../src/surface-worker';
import { tempDir, writeFiles } from './helpers';

type Files = Record<string, string>;

function inputOf(t: TestContext, files: Files, manifest: object = {}): SurfaceInput {
  const treeDir = path.join(tempDir(t), 'tree');
  writeFiles(treeDir, { 'package.json': JSON.stringify(manifest), ...files });
  const list = listTree(treeDir);
  const { entryPoints } = findLayout('pkg', treeDir, list);
  return { name: 'pkg', treeDir, files: list, entryPoints };
}

const analyze = (t: TestContext, files: Files, manifest?: object) =>
  collectSurface(inputOf(t, files, manifest));

/** The lines of the names of the first module. */
function linesOf(t: TestContext, files: Files, manifest?: object): string[] {
  const [module] = analyze(t, files, manifest).modules;
  return [...(module!.exportEquals ? [module!.exportEquals] : []), ...module!.names].map(
    formatName,
  );
}

const partialOf = (t: TestContext, files: Files, manifest?: object) =>
  analyze(t, files, manifest).modules[0]!.partial;

describe('type definitions', () => {
  it('writes one line of source for each kind of declaration', (t) => {
    const source = `
/** Doc */
export declare function f<T>(
  a: T, // the first
  b?: string,
): void;
export declare abstract class C<T> extends Array<T> { m(): void }
export interface I extends Object { a: 1 }
export type U = 'a' | /* no */ 'b';
export declare const enum E { A = 1 }
export declare namespace N { const x: 1 }
export declare let v: {
  a: string;
};
export default class {}
`;
    assert.deepEqual(linesOf(t, { 'index.d.ts': source }), [
      '- f: tree/index.d.ts:3-6 function f<T>(a: T, b?: string): void',
      '- C: tree/index.d.ts:7-7 abstract class C<T> extends Array<T>',
      '- I: tree/index.d.ts:8-8 interface I extends Object',
      "- U: tree/index.d.ts:9-9 type U = 'a' | 'b'",
      '- E: tree/index.d.ts:10-10 const enum E { A = 1 }',
      '- N: tree/index.d.ts:11-11 namespace N',
      '- v: tree/index.d.ts:12-14 let v: { a: string; }',
      '- default: tree/index.d.ts:15-15 class',
    ]);
  });

  it('follows re-exports to the definition', (t) => {
    const lines = linesOf(t, {
      'index.d.ts':
        "export * from './a.js';\nexport { x as y } from './b.js';\nexport * as ns from './b.js';",
      'a.d.ts': "import { x } from './b.js';\nexport { x };",
      'b.d.ts': '\nexport declare const x: number;',
    });
    assert.deepEqual(lines.sort(), [
      '- ns: tree/b.d.ts module',
      '- x: tree/b.d.ts:2-2 const x: number',
      '- y: tree/b.d.ts:2-2 const x: number',
    ]);
  });

  it('marks values that are exported as types, at any step', (t) => {
    const { names } = analyze(t, {
      'index.d.ts': [
        "export type { A } from './a.js';",
        "export { type B } from './a.js';",
        "export { C } from './b.js';",
        "export type * from './c.js';",
        "export { D } from './a.js';",
      ].join('\n'),
      'a.d.ts': ['A', 'B', 'C', 'D'].map((name) => `export declare class ${name} {}`).join('\n'),
      'b.d.ts': "import type { C } from './a.js';\nexport { C };",
      'c.d.ts': 'export declare class S {}',
    }).modules[0]!;
    const typeOnly = names.filter((item) => item.typeOnly).map((item) => item.name);
    assert.deepEqual(typeOnly.sort(), ['A', 'B', 'C', 'S']);
    assert.match(formatName(names.find((item) => item.name === 'A')!), /class A \(type only\)$/);
  });

  it('counts overloads, and shows the value of a merged declaration', (t) => {
    const source =
      'export function f(): 1;\nexport function f(a: 1): 2;\n' +
      'export interface Z { a: 1 }\nexport declare const Z: 1;';
    assert.deepEqual(linesOf(t, { 'index.d.ts': source }), [
      '- f: tree/index.d.ts:1-1 function f(): 1 (2 definitions)',
      '- Z: tree/index.d.ts:4-4 const Z: 1 (2 definitions: value, interface)',
    ]);
  });

  it('names the dependency of a re-export, and does not expand its star', (t) => {
    const files = {
      'index.d.ts':
        "import { a } from 'dep';\nexport { a };\nexport type { B } from '@s/dep/sub';\n" +
        "export { gone } from './gone.js';\nexport * from './more.js';",
      'more.d.ts': "\nexport * from 'other';",
    };
    assert.deepEqual(linesOf(t, files), [
      '- a: external: dep',
      '- B: external: @s/dep/sub (type only)',
      '- gone: definition not found',
    ]);
    assert.deepEqual(partialOf(t, files), [
      '`export * from "other"` cannot be expanded (more.d.ts:2)',
    ]);
  });

  it('lists the value of export = and its properties', (t) => {
    const lines = linesOf(t, {
      'index.d.ts':
        'declare const _: _.Static;\ndeclare namespace _ {\n' +
        '  interface Static { map(a: string): void; (): 1 }\n}\nexport = _;',
    });
    assert.deepEqual(lines, [
      '- export =: tree/index.d.ts:1-1 const _: _.Static (2 definitions: value, namespace)',
      '- Static: tree/index.d.ts:3-3 interface Static',
      '- map: tree/index.d.ts:3-3 map(a: string): void',
    ]);
  });

  it('does not list the properties that the standard library gives', (t) => {
    const lines = linesOf(t, { 'index.d.ts': 'declare const p: Promise<1>;\nexport = p;' });
    assert.deepEqual(lines, ['- export =: tree/index.d.ts:1-1 const p: Promise<1>']);
  });

  it('lists declared modules and globals when the entry point is a script', (t) => {
    const surface = analyze(t, {
      'index.d.ts': '/// <reference path="fs.d.ts" />\ninterface G {}\ndeclare var h: 1, i: 2;',
      'fs.d.ts':
        'declare module "node:fs" { export * from "fs"; }\n' +
        'declare module "fs" { global { var g: 1 } export function read(): void; }',
    });
    assert.deepEqual(surface.scripts, ['.']);
    assert.deepEqual(
      surface.modules.map(({ name, sameAs, names }) => [name, sameAs, names.map(formatName)]),
      [['fs', ['node:fs'], ['- read: tree/fs.d.ts:2-2 function read(): void']]],
    );
    assert.deepEqual(surface.globals, ['G', 'g', 'h', 'i']);
  });

  it('keeps what another entry point adds out of the first one', (t) => {
    const exports = { '.': './index.d.ts', './next': './next.d.ts' };
    const files = {
      'index.d.ts': 'export declare const a: 1;',
      'next.d.ts': 'export {};\ndeclare module "." { export const b: 1 }',
    };
    const { modules } = analyze(t, files, { exports });
    assert.deepEqual(
      modules.map(({ names }) => names.map(({ name }) => name)),
      [['a'], []],
    );
    assert.equal(modules[1]!.extendsOthers, true);
    assert.deepEqual(modules[1]!.partial, []);
  });

  it('merges entry points with the same names', (t) => {
    const exports = { '.': './a.d.ts', './b': './b.d.ts', './c': './c.d.ts' };
    const files = {
      'a.d.ts': 'export declare const x: 1, y: 2;',
      'b.d.ts': "export { y, x } from './a.js';",
      'c.d.ts': "export { x } from './a.js';",
    };
    const { modules } = analyze(t, files, { exports });
    assert.deepEqual(
      modules.map(({ name, sameAs }) => [name, sameAs]),
      [
        ['.', ['./b']],
        ['./c', []],
      ],
    );
  });

  it('reports syntax errors and still reads the rest', (t) => {
    const surface = analyze(t, { 'index.d.ts': 'export declare const a: 1;\nexport const = ;' });
    assert.equal(surface.modules[0]!.names[0]!.name, 'a');
    assert.equal(surface.syntaxErrors[0]![0], 'index.d.ts:2');
  });
});

describe('JavaScript', () => {
  it('reads ES modules', (t) => {
    const source =
      'export const f = (a, b = 1) => { return a; };\nexport function g(x) { return x; }\n' +
      'const o = { m(a) { return a; }, n: function () {} };\nexport default o;';
    assert.deepEqual(linesOf(t, { 'index.js': source }, { type: 'module' }), [
      // The binder takes functions first.
      '- g: tree/index.js:2-2 function g(x)',
      '- f: tree/index.js:1-1 const f = (a, b = 1) => …',
      '- default: tree/index.js:3-3 const o = { m(a), n: function () }',
    ]);
  });

  it('follows CommonJS assignments and require', (t) => {
    const files = {
      'index.js':
        "const a = require('./a');\nconst dep = require('dep');\nmodule.exports = { a, b: a, " +
        "c: require('./a'), d: dep.x, e: 1 };",
      'a.js': 'function impl(x) {}\nmodule.exports = impl;',
    };
    const impl = 'tree/a.js:1-1 function impl(x)';
    assert.deepEqual(linesOf(t, files).slice(1), [
      `- a: ${impl}`,
      `- b: ${impl}`,
      `- c: ${impl}`,
      '- d: external: dep',
      '- e: tree/index.js:3-3 e: 1',
    ]);
  });

  it('reads exports.name, and names from a dependency', (t) => {
    const source =
      "var dep = require('dep');\nexports.a = function (x) { return x; };\nexports.b = dep.b.c;";
    assert.deepEqual(linesOf(t, { 'index.js': source }), [
      '- a: tree/index.js:2-2 exports.a = function (x)',
      '- b: external: dep',
    ]);
  });

  it('accepts a function as the only export', (t) => {
    const surface = analyze(t, { 'index.js': 'module.exports = function (a) { return a; };' });
    assert.deepEqual(surface.modules[0]!.partial, []);
    assert.equal(
      formatName(surface.modules[0]!.exportEquals!),
      '- export =: tree/index.js:1-1 module.exports = function (a)',
    );
  });

  it('is partial when the exports are decided at run time', (t) => {
    const reason = ['no exports found without running the code'];
    assert.deepEqual(
      partialOf(t, { 'index.js': '(function () { this.a = 1; }).call(this);' }),
      reason,
    );
    assert.deepEqual(partialOf(t, { 'index.js': "module.exports = require('dep');" }), [
      'the whole export comes from "dep"',
    ]);
    assert.deepEqual(partialOf(t, { 'index.js': 'module.exports = make();' }), [
      'the exported value is not known without running the code',
    ]);
    assert.deepEqual(
      partialOf(t, {
        'index.js': "exports.a = 1;\n__exportStar(require('./b'), exports);",
        'b.js': '',
      }),
      ['the names from "./b" are not expanded (index.js:2)'],
    );
  });

  it('is partial without a file that can be read', (t) => {
    assert.deepEqual(partialOf(t, {}), ['no file found for this entry point']);
    assert.deepEqual(partialOf(t, { 'a.json': '{}' }, { main: 'a.json' }), [
      'the entry point is not JavaScript',
    ]);
  });
});

describe('formatName', () => {
  const item = (signature: string, short?: string): PublicName => ({
    name: 'f',
    typeOnly: false,
    target: {
      kind: 'definition',
      path: 'a.d.ts',
      line: 1,
      endLine: 2,
      signature,
      ...(short === undefined ? {} : { short }),
      definitions: ['function', 'function'],
    },
  });

  it('leaves out the types of a long function, then cuts', () => {
    const long = 'x'.repeat(200);
    assert.equal(
      formatName(item(long, 'function f(a)')),
      '- f: tree/a.d.ts:1-2 function f(a) (types omitted) (2 definitions)',
    );
    for (const line of [formatName(item(long)), formatName(item(long, long))]) {
      assert.equal(line.length, 160);
      assert.match(line, /x… (?:\(types omitted\) )?\(2 definitions\)$/);
    }
  });

  it('keeps a strange name on one line', () => {
    const line = formatName({ name: 'a\n## b', typeOnly: false, target: { kind: 'missing' } });
    assert.equal(line, '- a ## b: definition not found');
  });
});

describe('formatSurface', () => {
  const name = (text: string, typeOnly = false): PublicName => ({
    name: text,
    typeOnly,
    target: { kind: 'external', from: 'dep' },
  });
  const module = (text: string, names: PublicName[]) => ({
    name: text,
    path: 'a.d.ts',
    sameAs: [],
    names,
    extendsOthers: false,
    partial: [],
  });
  const rest = { scripts: [], globals: [], syntaxErrors: [] };

  it('puts values first and cuts at 200 names', () => {
    const names = [name('T', true), ...Array.from({ length: 200 }, (_, i) => name(`v${i}`))];
    const lines = formatSurface({ ...rest, modules: [module('.', names)] });
    assert.equal(lines[3], '- Names: 201 (200 values, 1 types; 201 external)');
    assert.equal(lines[5], '- v0: external: dep');
    assert.equal(lines.at(-1), '- (truncated: showing 200 of 201 names)');
  });

  it('shows 8 entry points and names the others', () => {
    const modules = Array.from({ length: 10 }, (_, i) => module(`./${i}`, [name('a')]));
    const lines = formatSurface({ ...rest, modules });
    assert.equal(lines.filter((line) => line.startsWith('### ./')).length, 8);
    assert.equal(lines.at(-1), '- (truncated: showing 8 of 10 entry points): `./8`, `./9`');
  });

  it('gives the reason when there is no result', () => {
    assert.deepEqual(formatSurface({ error: 'too slow' }), ['- Not available: too slow']);
  });
});

describe('readSurface', () => {
  const files = { 'index.d.ts': 'export declare const a: 1;' };

  it('gives the same result from the worker', async (t) => {
    const input = inputOf(t, files);
    assert.deepEqual(await readSurface(input), collectSurface(input));
  });

  it('survives a time limit and a memory limit', async (t) => {
    const input = inputOf(t, files);
    assert.deepEqual(await readSurface(input, { timeoutMs: 1, memoryMb: 2048 }), {
      error: 'the analysis took more than 0.001 seconds',
    });
    const result = await readSurface(input, { timeoutMs: 60_000, memoryMb: 16 });
    assert.match('error' in result ? result.error : '', /memory/);
  });
});
