/** `--symbol`: find a definition by name, and the code behind a type definition. */

import { readFileSync } from 'node:fs';
import { SourceMap, type SourceMapPayload } from 'node:module';
import path from 'node:path';
import ts from 'typescript';
import {
  MINIFIED_BYTES_PER_LINE,
  SYMBOL_MATCH_LIMIT,
  SYMBOL_OWNER_FILE_LIMIT,
  SYMBOL_SIGNATURE_LIMIT,
  UsageError,
  oneLine,
} from './config';
import {
  PackageProgram,
  assignedValue,
  describe,
  requiredModule,
  type Definition,
  type Resolved,
} from './program';
import { clip, type SurfaceInput } from './surface';

export interface SymbolQuery {
  /** As the user wrote it. */
  text: string;
  /** The part before `#`: an entry point such as `zod/v4`, or a declared module such as `fs`. */
  module?: string;
  /** `["ZodString", "min"]` */
  parts: string[];
  /** Goes before each path in the output. */
  prefix?: string;
}

export interface SymbolSearch {
  /** Lines for stdout. */
  lines: string[];
  /** Lines for stderr. */
  notes: string[];
}

const TYPE_DEFINITION = /\.d\.(?:[^/]+\.)?[cm]?ts$/;
const TYPESCRIPT = /\.(?:[cm]?ts|tsx)$/;
const CODE = /\.[cm]?[jt]sx?$/;
const SECONDARY_DIR = /(?:^|\/)(?:tests?|__tests__|node_modules)\//;

export function parseSymbol(text: string): SymbolQuery {
  const match = /^(?:([^#\s]+)#)?([^#\s]+)$/.exec(text);
  const parts = match?.[2]!.split('.') ?? [];
  if (
    !parts.length ||
    !parts.every((part) => /^[\p{ID_Start}$_][\p{ID_Continue}$]*$/u.test(part))
  ) {
    throw new UsageError(
      `"${oneLine(text)}" is not a symbol: use Name, Name.member, or entry/point#Name`,
    );
  }
  return {
    text,
    parts,
    ...(match![1] === undefined ? {} : { module: match![1] }),
  };
}

// --- Declarations, without the type checker ---

type Declared = [scope: string[], node: ts.Node];

function nameText(node: ts.Node): string | undefined {
  if (ts.isConstructorDeclaration(node)) return 'constructor';
  const name = ts.getNameOfDeclaration(node as ts.Declaration);
  return name && (ts.isIdentifier(name) || ts.isStringLiteralLike(name)) ? name.text : undefined;
}

/** `["A", "b"]` for `exports.A.prototype.b`; undefined for anything but plain names. */
function assignedPath(node: ts.Expression): string[] | undefined {
  if (ts.isIdentifier(node)) return [node.text];
  if (!ts.isPropertyAccessExpression(node)) return undefined;
  const left = assignedPath(node.expression);
  const name = node.name.text;
  if (!left) return undefined;
  if (left.length === 1 && left[0] === 'exports') return [name];
  if (left.length === 1 && left[0] === 'module' && name === 'exports') return ['exports'];
  return name === 'prototype' ? left : [...left, name];
}

const isReference = (node: ts.Expression): boolean =>
  ts.isIdentifier(node) || ts.isVoidExpression(node) || requiredModule(node) !== undefined;

function* membersIn(node: ts.Node | undefined, scope: string[]): Generator<Declared> {
  if (!node) return;
  const members =
    ts.isClassLike(node) ||
    ts.isInterfaceDeclaration(node) ||
    ts.isTypeLiteralNode(node) ||
    ts.isEnumDeclaration(node)
      ? node.members
      : ts.isObjectLiteralExpression(node)
        ? node.properties
        : [];
  for (const member of members as readonly ts.Node[]) {
    // `{ a }`, `{ a: b }`, and `{ a: require("b") }` only name what is defined elsewhere.
    if (ts.isShorthandPropertyAssignment(member)) continue;
    if (ts.isPropertyAssignment(member) && isReference(member.initializer)) continue;
    const name = nameText(member);
    if (name !== undefined) yield [[...scope, name], member];
  }
}

/** Declarations outside of functions, with the names of the classes and namespaces around them. */
function* declarationsIn(nodes: readonly ts.Node[], scope: string[] = []): Generator<Declared> {
  for (const node of nodes) {
    if (ts.isModuleDeclaration(node)) {
      // `declare module "x"` and `declare global` are not part of a name.
      const isNamespace =
        ts.isIdentifier(node.name) && !(node.flags & ts.NodeFlags.GlobalAugmentation);
      const inner = isNamespace ? [...scope, node.name.text] : scope;
      if (isNamespace) yield [inner, node];
      const { body } = node;
      if (body && ts.isModuleBlock(body)) yield* declarationsIn(body.statements, inner);
      else if (body) yield* declarationsIn([body], inner);
    } else if (ts.isVariableStatement(node)) {
      for (const declaration of node.declarationList.declarations) {
        const name = nameText(declaration);
        if (name === undefined) continue;
        yield [[...scope, name], declaration];
        yield* membersIn(declaration.type, [...scope, name]);
        yield* membersIn(declaration.initializer, [...scope, name]);
      }
    } else if (ts.isExpressionStatement(node)) {
      const { expression } = node;
      if (!ts.isBinaryExpression(expression)) continue;
      if (expression.operatorToken.kind !== ts.SyntaxKind.EqualsToken) continue;
      const names = assignedPath(expression.left);
      const value = assignedValue(expression)!;
      // `exports.a = void 0` and `exports.a = a` only name what is defined elsewhere.
      if (!names || isReference(value)) continue;
      yield [names, expression];
      yield* membersIn(value, names);
    } else if (
      ts.isFunctionDeclaration(node) ||
      ts.isClassDeclaration(node) ||
      ts.isInterfaceDeclaration(node) ||
      ts.isTypeAliasDeclaration(node) ||
      ts.isEnumDeclaration(node)
    ) {
      const inner = [...scope, node.name?.text ?? 'default'];
      yield [inner, node];
      yield* membersIn(ts.isTypeAliasDeclaration(node) ? node.type : node, inner);
    }
  }
}

function endsWith(names: readonly string[], parts: readonly string[]): boolean {
  const start = names.length - parts.length;
  return start >= 0 && parts.every((part, index) => names[start + index] === part);
}

/** The class, interface, or namespace around a declaration. */
function ownerOf(node: ts.Node): string | undefined {
  const isOwner = (parent: ts.Node) =>
    ts.isClassLike(parent) ||
    ts.isInterfaceDeclaration(parent) ||
    ts.isTypeAliasDeclaration(parent) ||
    ts.isEnumDeclaration(parent) ||
    ts.isVariableDeclaration(parent) ||
    (ts.isModuleDeclaration(parent) &&
      ts.isIdentifier(parent.name) &&
      !(parent.flags & ts.NodeFlags.GlobalAugmentation));
  const owner = ts.isSourceFile(node) ? undefined : ts.findAncestor(node.parent, isOwner);
  if (!owner) return undefined;
  // `const A = class {}`
  const named = nameText(owner) === undefined ? owner.parent : owner;
  return nameText(named);
}

// --- Implementations ---

const isMinified = (file: ts.SourceFile): boolean =>
  file.text.length / file.getLineStarts().length > MINIFIED_BYTES_PER_LINE;

function isFunctionOrClass(node: ts.Expression | undefined): boolean {
  return (
    node !== undefined &&
    (ts.isFunctionExpression(node) || ts.isArrowFunction(node) || ts.isClassExpression(node))
  );
}

/** Whether `node` holds code, and does not only name or declare what is defined elsewhere. */
function isImplementation(node: ts.Node): boolean {
  const file = node.getSourceFile();
  if (file.isDeclarationFile || isMinified(file)) return false;
  if (ts.isFunctionLike(node)) return 'body' in node && node.body !== undefined;
  if (ts.isClassLike(node) || ts.isEnumDeclaration(node)) return true;
  if (ts.isPropertyDeclaration(node)) return node.initializer !== undefined;
  if (ts.isVariableDeclaration(node)) {
    const { initializer } = node;
    return initializer !== undefined && !isReference(initializer);
  }
  const value = assignedValue(node);
  if (isFunctionOrClass(value)) return true;
  // `this.a = 1` in a constructor
  return (
    ts.isBinaryExpression(node) &&
    ts.isPropertyAccessExpression(node.left) &&
    node.left.expression.kind === ts.SyntaxKind.ThisKeyword
  );
}

/** Reads the source maps of type definitions (`.d.ts.map`). */
class DeclarationMaps {
  private readonly names: Set<string>;
  private readonly maps = new Map<string, SourceMap | undefined>();

  constructor(private readonly input: SurfaceInput) {
    this.names = new Set(input.files.map((file) => file.name));
  }

  private mapOf(file: string): SourceMap | undefined {
    if (!this.maps.has(file)) this.maps.set(file, this.load(file));
    return this.maps.get(file);
  }

  private load(file: string): SourceMap | undefined {
    if (!this.names.has(`${file}.map`)) return undefined;
    try {
      const text = readFileSync(path.join(this.input.treeDir, `${file}.map`), 'utf8');
      const { sourceRoot = '', ...payload } = JSON.parse(text) as SourceMapPayload;
      const sources = payload.sources.map((source: string | null) =>
        path.posix.join(path.posix.dirname(file), sourceRoot, source ?? ''),
      );
      return new SourceMap({ ...payload, sources, sourceRoot: '' });
    } catch {
      return undefined; // A broken map is the same as none.
    }
  }

  /** The code for a declaration at `file`, if the map leads to the same name. */
  implementationOf(node: ts.Node, file: string): Definition | undefined {
    const name = ts.getNameOfDeclaration(node as ts.Declaration);
    const map = name && this.mapOf(file);
    if (!map) return undefined;
    const start = name.getSourceFile().getLineAndCharacterOfPosition(name.getStart());
    const entry = map.findEntry(start.line, start.character);
    if (!('originalSource' in entry) || entry.generatedLine !== start.line) return undefined;
    const target = entry.originalSource;
    if (!this.names.has(target) || !CODE.test(target) || TYPE_DEFINITION.test(target)) {
      return undefined;
    }
    const text = ts.sys.readFile(path.join(this.input.treeDir, target)) ?? '';
    const source = ts.createSourceFile(target, text, ts.ScriptTarget.ESNext, true);
    if (entry.originalLine >= source.getLineStarts().length) return undefined;
    const position = source.getLineStarts()[entry.originalLine]! + entry.originalColumn;
    // Bundlers rename: `ToolSet$1`.
    const wanted = name.getText().replace(/\$\d+$/, '');
    let found: ts.Node | undefined;
    const visit = (child: ts.Node): void => {
      if (position < child.pos || position >= child.end) return;
      if (ts.isIdentifier(child)) return; // It would count as its own name.
      const own = ts.getNameOfDeclaration(child as ts.Declaration);
      if (own?.getStart() === position && own.getText() === wanted) found = child;
      ts.forEachChild(child, visit);
    };
    visit(source);
    if (!found) return undefined;
    // An overload leads to its own line; the body is in a later one.
    const siblings: ts.Node[] = [found];
    if (ts.isFunctionLike(found)) {
      ts.forEachChild(found.parent, (child) => {
        const own = ts.getNameOfDeclaration(child as ts.Declaration);
        if (ts.isFunctionLike(child) && own?.getText() === wanted) siblings.push(child);
      });
    }
    const code = siblings.find(isImplementation);
    return code && describe(code, target);
  }
}

// --- The search ---

interface Module {
  name: string;
  symbol: ts.Symbol;
  implementation?: string;
}

interface Lookup {
  /** Where the names lead to; empty when one of them does not exist. */
  found: Resolved[];
  /** The last symbols on the way, when `found` is empty. */
  owners: ts.Symbol[];
  /** How many of the names lead to `owners`. */
  depth: number;
  /** The dependency that holds the rest. */
  external?: string;
  /** Whether each step can be used as a value. */
  isValue: boolean;
  /** The owners of a member. */
  parents: ts.Symbol[];
}

/** TypeScript does not count a constructor as a value. */
const HAS_CODE = ts.SymbolFlags.Value | ts.SymbolFlags.Constructor;

function lookUp(program: PackageProgram, start: ts.Symbol[], parts: readonly string[]): Lookup {
  let current = start.map((symbol) => program.follow(symbol));
  let parents: ts.Symbol[] = [];
  let isValue = true;
  for (let depth = 1; ; depth++) {
    const kept = current.filter((item) => !item.lost);
    const lost = current.find((item) => item.lost?.kind === 'external')?.lost;
    const symbols = kept.map((item) => item.symbol);
    isValue &&= symbols.some((symbol) => (symbol.flags & HAS_CODE) !== 0);
    const external = !kept.length && lost?.kind === 'external' ? { external: lost.from } : {};
    if (!kept.length || depth >= parts.length) {
      const owners = kept.length ? [] : parents;
      return {
        found: kept,
        owners,
        depth: depth - 1,
        isValue,
        parents,
        ...external,
      };
    }
    const members = symbols.flatMap((symbol) => program.membersOf(symbol, parts[depth]!));
    if (!members.length) {
      return { found: [], owners: symbols, depth, isValue, parents: symbols };
    }
    parents = symbols;
    current = [...new Set(members)].map((member) => program.follow(member));
  }
}

class Search {
  private readonly lines: string[] = [];
  private readonly notes: string[] = [];
  private readonly seen = new Set<string>();
  private readonly maps: DeclarationMaps;
  private readonly prefix: string;
  private hidden = 0;

  constructor(
    private readonly input: SurfaceInput,
    private readonly query: SymbolQuery,
  ) {
    this.maps = new DeclarationMaps(input);
    this.prefix = query.prefix ?? '';
  }

  run(): SymbolSearch {
    const { text, module: wanted, parts } = this.query;
    const { name, treeDir, files, entryPoints } = this.input;
    const roots = entryPoints.map((entry) => entry.types ?? entry.implementation);
    const program = new PackageProgram(name, treeDir, files, [
      ...new Set(roots.filter((file) => file !== undefined && CODE.test(file))),
    ] as string[]);
    const all = this.modulesOf(program);
    const subpath = wanted === undefined ? undefined : this.subpathOf(wanted);
    const modules = all.filter((module) => subpath === undefined || module.name === subpath);
    if (subpath !== undefined && !modules.length) {
      this.notes.push(`no exports found for the entry point "${wanted}"`);
    }

    const missed: Lookup[] = [];
    const pending: Module[] = [];
    let external = false;
    for (const module of modules) {
      const start = program.exportOf(module.symbol, parts[0]!);
      if (!start) continue;
      const lookup = lookUp(program, [start], parts);
      if (lookup.external !== undefined) {
        external = true;
        this.note(`${parts.slice(0, lookup.depth + 1).join('.')} comes from "${lookup.external}"`);
      } else if (!lookup.found.length) missed.push(lookup);
      else if (this.addPublic(program, lookup)) pending.push(module);
    }
    if (pending.length) this.addFromJavaScript(pending);
    if (!this.lines.length && !external && subpath === undefined) this.searchFiles();

    if (!this.lines.length) {
      this.notes.unshift(`symbol not found: ${text}`);
      for (const { owners, depth } of missed) {
        for (const owner of owners) this.noteOwner(program, owner, depth);
      }
    }
    if (this.hidden) this.notes.push(`${this.hidden} more matches not shown`);
    return { lines: this.lines.filter(Boolean), notes: this.notes };
  }

  private subpathOf(module: string): string {
    const { name } = this.input;
    if (module === name) return '.';
    return module.startsWith(`${name}/`) ? `.${module.slice(name.length)}` : module;
  }

  private modulesOf(program: PackageProgram): Module[] {
    const modules: Module[] = [];
    let hasScript = false;
    for (const { subpath, types, implementation } of this.input.entryPoints) {
      const file = types ?? implementation;
      const symbol = file === undefined ? undefined : program.moduleOf(file);
      if (symbol) {
        // Without type definitions, what is found is the implementation.
        const code = types !== undefined && implementation !== undefined ? { implementation } : {};
        modules.push({ name: subpath, symbol, ...code });
      } else hasScript ||= types !== undefined;
    }
    if (hasScript) {
      for (const [name, symbol] of program.ambientModules()) modules.push({ name, symbol });
    }
    return modules;
  }

  private note(text: string): void {
    const line = oneLine(text);
    if (!this.notes.includes(line)) this.notes.push(line);
  }

  private placeOf({ path: file, line, endLine }: Definition): string {
    return oneLine(`${this.prefix}${file}:${line}-${endLine}`);
  }

  /** Add the line of a definition. Returns false if it is already there or over the limit. */
  private add(node: ts.Node, definition: Definition): boolean {
    const key = `${definition.path}:${node.pos}:${node.end}`;
    if (this.seen.has(key)) return false;
    this.seen.add(key);
    if (this.seen.size > SYMBOL_MATCH_LIMIT) {
      this.hidden++;
      return false;
    }
    const owner = ownerOf(node);
    let tail = owner === undefined ? '' : ` (in ${owner})`;
    let { signature } = definition;
    if (signature.length > SYMBOL_SIGNATURE_LIMIT && definition.short !== undefined) {
      signature = definition.short;
      tail = ` (types omitted)${tail}`;
    }
    this.lines.push(
      `${this.placeOf(definition)}: ${clip(signature, SYMBOL_SIGNATURE_LIMIT)}${tail}`,
    );
    return true;
  }

  private addImplementation(definition: Definition): void {
    const line = `${this.placeOf(definition)}: implementation of ${this.query.parts.join('.')}`;
    if (!this.lines.includes(line)) this.lines.push(line);
  }

  /** The slots in `lines` where an implementation from JavaScript belongs, one for each module. */
  private readonly slots: { line: number; definedIn: string }[] = [];

  /** Add a public definition. Returns true if its implementation is still to be found. */
  private addPublic(program: PackageProgram, lookup: Lookup): boolean {
    const nodes = lookup.found.flatMap((item) => program.nodesOf(item.symbol));
    const added = nodes.filter((node) => this.add(node, program.definitionOf(node)));
    if (!added.length) return false;
    this.noteInheritance(program, lookup, added);
    const isCode = added.some((node) => !node.getSourceFile().isDeclarationFile);
    if (!lookup.isValue || isCode) return false;
    const mapped = added
      .map((node) => this.maps.implementationOf(node, program.definitionOf(node).path))
      .filter((item) => item !== undefined);
    mapped.forEach((item) => this.addImplementation(item));
    if (mapped.length) return false;
    const definedIn = program.definitionOf(added[0]!).path;
    this.slots.push({ line: this.lines.push('') - 1, definedIn });
    return true;
  }

  private noteInheritance(program: PackageProgram, { parents }: Lookup, nodes: ts.Node[]): void {
    const name = this.query.parts.at(-1)!;
    for (const parent of parents) {
      const own = parent.declarations ?? [];
      if (!own.some((node) => ts.isClassLike(node) || ts.isInterfaceDeclaration(node))) continue;
      const isOwn = (node: ts.Node) =>
        ts.findAncestor(node, (outer) => own.includes(outer as never));
      if (nodes.some(isOwn)) continue;
      for (const node of nodes) {
        const base = ownerOf(node);
        // Both classes may have the same name.
        const file = this.prefix + program.definitionOf(node).path;
        if (base) this.note(`${parent.name} inherits ${name} from ${base} in ${file}`);
      }
      this.noteUnknownBases(program, parent, name);
    }
  }

  private noteUnknownBases(program: PackageProgram, owner: ts.Symbol, name: string): void {
    const bases = program.unknownBases(owner);
    if (!bases.length) return;
    this.note(
      `${owner.name} may get ${name} from a base that is not in this package: ${bases.join(', ')}`,
    );
  }

  private noteOwner(program: PackageProgram, owner: ts.Symbol, depth: number): void {
    const [node] = program.nodesOf(owner);
    const { parts } = this.query;
    if (node) {
      this.note(`${parts.slice(0, depth).join('.')}: ${this.placeOf(program.definitionOf(node))}`);
    }
    this.noteUnknownBases(program, owner, parts[depth]!);
  }

  /** Follow the same names in the JavaScript that the entry points load. */
  private addFromJavaScript(modules: readonly Module[]): void {
    const { name, treeDir, files } = this.input;
    const { parts } = this.query;
    const entries = modules
      .map((module) => module.implementation)
      .filter((file) => file !== undefined && CODE.test(file)) as string[];
    // With the type definitions in sight, an import would lead to them.
    const visible = files.filter((file) => !TYPESCRIPT.test(file.name));
    const program = entries.length
      ? new PackageProgram(name, treeDir, visible, [...new Set(entries)])
      : undefined;
    const nodesOf = (module: ts.Symbol | undefined, names: readonly string[]) => {
      const start = module && program!.exportOf(module, names[0]!);
      if (!start) return [];
      const { found } = lookUp(program!, [start], names);
      return found.flatMap((item) => program!.nodesOf(item.symbol));
    };
    const label = parts.join('.');
    modules.forEach(({ implementation }, index) => {
      // A package of type definitions only.
      if (implementation === undefined || !entries.includes(implementation)) return;
      const module = program!.moduleOf(implementation);
      const nodes = nodesOf(module, parts);
      const code = nodes.filter(isImplementation).map((node) => program!.definitionOf(node));
      if (code.length) {
        const lines = code.map((item) => `${this.placeOf(item)}: implementation of ${label}`);
        this.lines[this.slots[index]!.line] = [...new Set(lines)].join('\n');
        return;
      }
      let where: string | undefined;
      if (parts.length > 1 && nodes[0]) {
        // A field without a value: something else in the file sets it.
        where = this.prefix + program!.definitionOf(nodes[0]).path;
      } else {
        for (let depth = parts.length - 1; depth > 0; depth--) {
          const names = parts.slice(0, depth);
          const owner = nodesOf(module, names).find(isImplementation);
          if (!owner) continue;
          where = `${this.placeOf(program!.definitionOf(owner))} (${names.join('.')})`;
          break;
        }
      }
      // The entry point does not lead there: a class that is only exported as a type.
      const { definedIn } = this.slots[index]!;
      where ??= this.prefix + (this.counterpartOf(definedIn, implementation) ?? implementation);
      this.note(`the implementation of ${label} was not found: Grep ${where}`);
    });
  }

  /**
   * The JavaScript next to a type definition, or in a parallel directory, if it has the names:
   * `dist/a.js` or `dist/esm/a.js` for `dist/types/a.d.ts`. Only a hint: the names may be others.
   */
  private counterpartOf(definition: string, entry: string): string | undefined {
    const wanted = definition.replace(TYPE_DEFINITION, '').split('/');
    const rank = (file: string): number => {
      const own = file.replace(CODE, '').split('/');
      if (own.at(-1) !== wanted.at(-1)) return 0;
      const isWithout = (long: string[], short: string[]) =>
        long.length === short.length + 1 &&
        long.some((_, index) => long.filter((_, i) => i !== index).join('/') === short.join('/'));
      if (own.join('/') === wanted.join('/')) return 4;
      if (isWithout(wanted, own)) return 3;
      if (isWithout(own, wanted)) return 2;
      const changed = own.filter((part, index) => part !== wanted[index]).length;
      return own.length === wanted.length && changed === 1 ? 1 : 0;
    };
    const common = (file: string): number => {
      let length = 0;
      while (length < file.length && file[length] === entry[length]) length++;
      return length;
    };
    return this.input.files
      .map(({ name }) => ({
        name,
        rank: TYPESCRIPT.test(name) || !CODE.test(name) ? 0 : rank(name),
      }))
      .filter((file) => file.rank)
      .sort((a, b) => b.rank - a.rank || common(b.name) - common(a.name))
      .find(({ name }) => {
        const text = ts.sys.readFile(path.join(this.input.treeDir, name)) ?? '';
        const isLong = text.length / text.split('\n').length > MINIFIED_BYTES_PER_LINE;
        return !isLong && this.query.parts.every((part) => text.includes(part));
      })?.name;
  }

  /** Search the declarations of all files: for names that are not public. */
  private searchFiles(): void {
    const { treeDir, files } = this.input;
    const { parts } = this.query;
    const owner = parts.slice(0, -1);
    const rank = (file: string) =>
      SECONDARY_DIR.test(file) ? 2 : TYPE_DEFINITION.test(file) ? 0 : 1;
    const ordered = files
      .map((file) => file.name)
      .filter((file) => CODE.test(file))
      .sort((a, b) => rank(a) - rank(b));
    const ownerFiles: string[] = [];
    let minified = 0;
    for (const file of ordered) {
      const text = ts.sys.readFile(path.join(treeDir, file)) ?? '';
      if (!(owner.length ? owner : parts).every((part) => text.includes(part))) continue;
      const source = ts.createSourceFile(file, text, ts.ScriptTarget.ESNext, true);
      if (isMinified(source)) {
        minified++;
        continue;
      }
      for (const [names, node] of declarationsIn(source.statements)) {
        if (owner.length && endsWith(names, owner)) ownerFiles.push(file);
        if (!endsWith(names, parts) || !this.add(node, describe(node, file))) continue;
        const code = this.maps.implementationOf(node, file);
        if (code) this.addImplementation(code);
      }
    }
    if (!this.lines.length && ownerFiles.length) this.searchMembers([...new Set(ownerFiles)]);
    if (minified && !this.lines.length) {
      this.note(`${minified} minified files contain the text and were not searched`);
    }
  }

  /** Members that only the type checker finds, such as inherited ones, of a class in `files`. */
  private searchMembers(files: readonly string[]): void {
    const { name, treeDir, files: all } = this.input;
    const { parts } = this.query;
    const owner = parts.slice(0, -1);
    const roots = files.slice(0, SYMBOL_OWNER_FILE_LIMIT);
    const program = new PackageProgram(name, treeDir, all, roots);
    for (const file of roots) {
      const owners = new Set<ts.Symbol>();
      for (const [names, node] of declarationsIn(program.sourceFile(file)?.statements ?? [])) {
        const symbol = endsWith(names, owner) ? program.symbolOf(node) : undefined;
        if (symbol) owners.add(symbol);
      }
      for (const symbol of owners) {
        const lookup = lookUp(program, [symbol], [owner.at(-1)!, parts.at(-1)!]);
        if (lookup.found.length) this.addPublic(program, lookup);
        else this.noteOwner(program, symbol, owner.length);
      }
    }
  }
}

export function searchSymbol(input: SurfaceInput, query: SymbolQuery): SymbolSearch {
  const { lines, notes } = new Search(input, query).run();
  return { lines: lines.flatMap((line) => line.split('\n')), notes };
}
