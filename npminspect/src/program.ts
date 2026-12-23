/** The TypeScript program over an unpacked package, and the public names of its modules. */

import path from 'node:path';
import ts from 'typescript';
import {
  PackageHost,
  RESOLUTION_OPTIONS,
  TS_LIB_DIR,
  type EntryPoint,
  type TreeFile,
} from './layout';
import { shortSignature, signatureOf } from './signature';

/** A declaration. The path is relative to the tree, with `/`. */
export interface Definition {
  path: string;
  line: number;
  endLine: number;
  signature: string;
  /** The signature of a function without its types, for when the full one is too long. */
  short?: string;
}

/** Where a public name leads to. */
export type Target =
  | (Definition & {
      kind: 'definition';
      /** The kind of each definition: overloads, or merged declarations such as an interface. */
      definitions: string[];
    })
  /** A whole file. */
  | { kind: 'module'; path: string }
  /** From a dependency, which is not downloaded. */
  | { kind: 'external'; from: string }
  | { kind: 'missing' };

export interface PublicName {
  name: string;
  /** It cannot be used as a value: an interface, a type, or a class behind `export type`. */
  typeOnly: boolean;
  target: Target;
}

export interface ModuleNames {
  /** The value itself of `export =` or `module.exports =`. */
  exportEquals?: PublicName;
  names: PublicName[];
  /** It has no names, but adds to other modules or to the globals. */
  extendsOthers: boolean;
  /** Why `names` may be incomplete. */
  partial: string[];
}

/** An entry point, or the name in `declare module "fs"`, with its public names. */
export interface NamedModule extends ModuleNames {
  /** A subpath such as `./v4`, or the name in `declare module`. */
  name: string;
  path?: string;
}

/** The end of a chain of re-exports. */
export interface Resolved {
  symbol: ts.Symbol;
  typeOnly: boolean;
  /** Set when the chain leaves the package or breaks. */
  lost?: Target;
}

/** Parts of the TypeScript API that are not in its type definitions. */
interface Checker extends ts.TypeChecker {
  getExportsAndPropertiesOfModule(module: ts.Symbol): ts.Symbol[];
  getMergedSymbol(symbol: ts.Symbol): ts.Symbol;
}

const EXPORT_EQUALS = 'export=' as ts.__String;
const EXPORT_STAR = '__export' as ts.__String;
const OPTIONS: ts.CompilerOptions = {
  ...RESOLUTION_OPTIONS,
  allowJs: true,
  // Files of the package count as dependencies here, and their imports would not be followed.
  maxNodeModuleJsDepth: Number.MAX_SAFE_INTEGER,
  noEmit: true,
  skipLibCheck: true,
};

function createHost(files: PackageHost): ts.CompilerHost {
  return {
    fileExists: files.fileExists,
    readFile: files.readFile,
    directoryExists: files.directoryExists,
    getCurrentDirectory: files.getCurrentDirectory,
    realpath: files.realpath,
    getSourceFile: (name, options) => {
      const text = files.readFile(name);
      return text === undefined ? undefined : ts.createSourceFile(name, text, options, true);
    },
    getDefaultLibFileName: (options) => `${TS_LIB_DIR}/${ts.getDefaultLibFileName(options)}`,
    getDefaultLibLocation: () => TS_LIB_DIR,
    getCanonicalFileName: (name) => name,
    useCaseSensitiveFileNames: () => true,
    getNewLine: () => '\n',
    writeFile: () => undefined,
  };
}

/** The argument of `require("...")`. */
export function requiredModule(node: ts.Node): ts.StringLiteralLike | undefined {
  if (!ts.isCallExpression(node) || !ts.isIdentifier(node.expression)) return undefined;
  const [argument] = node.arguments;
  return node.expression.text === 'require' && argument && ts.isStringLiteralLike(argument)
    ? argument
    : undefined;
}

/** `a` in `a.b.c`. */
function leftmost(node: ts.Node): ts.Node {
  if (ts.isPropertyAccessExpression(node)) return leftmost(node.expression);
  if (ts.isQualifiedName(node)) return leftmost(node.left);
  if (ts.isParenthesizedExpression(node)) return leftmost(node.expression);
  return node;
}

/** The statements at the top of a file, or of a `declare module "..."` block. */
function moduleStatements(declaration: ts.Node): readonly ts.Statement[] {
  if (ts.isSourceFile(declaration)) return declaration.statements;
  const body = ts.isModuleDeclaration(declaration) ? declaration.body : undefined;
  return body && ts.isModuleBlock(body) ? body.statements : [];
}

/** The right side of `exports.a = b`, `{ a: b }`, and so on. */
export function assignedValue(declaration: ts.Node): ts.Expression | undefined {
  if (ts.isBinaryExpression(declaration)) {
    // `module.exports = exports = value`
    let { right } = declaration;
    while (ts.isBinaryExpression(right) && right.operatorToken.kind === ts.SyntaxKind.EqualsToken) {
      right = right.right;
    }
    return right;
  }
  return ts.isPropertyAssignment(declaration) ? declaration.initializer : undefined;
}

/** `exports.a = b` for a name in JavaScript; the binder keeps only its left side. */
function wholeAssignment(node: ts.Node): ts.Node {
  const { parent } = node;
  return (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) &&
    ts.isBinaryExpression(parent) &&
    parent.left === node
    ? parent
    : node;
}

const isJavaScript = (node: ts.Node): boolean => (node.flags & ts.NodeFlags.JavaScriptFile) !== 0;

const isModuleName = (node: ts.Node): boolean =>
  ts.isModuleDeclaration(node) && ts.isStringLiteral(node.name);

const isGlobalBlock = (node: ts.Node): boolean =>
  ts.isModuleDeclaration(node) && (node.flags & ts.NodeFlags.GlobalAugmentation) !== 0;

const quoted = (text: string): string => `"${text}"`;

export class PackageProgram {
  private readonly files: PackageHost;
  private readonly program: ts.Program;
  private readonly checker: Checker;

  /** `entries` are the paths of the entry points in the tree. */
  constructor(
    name: string,
    treeDir: string,
    files: readonly TreeFile[],
    private readonly entries: readonly string[],
  ) {
    this.files = new PackageHost(name, treeDir, files);
    this.program = ts.createProgram({
      rootNames: entries.map((entry) => `${this.files.root}/${entry}`),
      options: OPTIONS,
      host: createHost(this.files),
    });
    this.checker = this.program.getTypeChecker() as Checker;
  }

  private treePath(node: ts.Node): string | undefined {
    return this.files.toTreePath(node.getSourceFile().fileName);
  }

  private treeFiles(): ts.SourceFile[] {
    return this.program.getSourceFiles().filter((file) => this.treePath(file) !== undefined);
  }

  /** The symbol of a file with imports or exports; undefined for a script. */
  moduleOf(entry: string): ts.Symbol | undefined {
    const file = this.sourceFile(entry);
    return file && this.symbolOf(file);
  }

  /** The `declare module "..."` blocks of the package, by name. `fs` comes before `node:fs`. */
  ambientModules(): Map<string, ts.Symbol> {
    const modules = this.checker
      .getAmbientModules()
      .filter((symbol) => symbol.declarations?.some((node) => this.treePath(node) !== undefined))
      .map((symbol): [string, ts.Symbol] => [symbol.name.replace(/^"|"$/g, ''), symbol]);
    const rank = ([name]: [string, ts.Symbol]) => Number(name.startsWith('node:'));
    return new Map(modules.sort((a, b) => rank(a) - rank(b) || (a[0] < b[0] ? -1 : 1)));
  }

  /** The first file of the package that declares `module`. */
  pathOf(module: ts.Symbol): string | undefined {
    return module.declarations
      ?.map((node) => this.treePath(node))
      .find((file) => file !== undefined);
  }

  /** Names that the type definitions of the package declare for every file. */
  globalNames(): string[] {
    const names = new Set<string>();
    for (const file of this.treeFiles()) {
      if (!/\.[cm]?tsx?$/.test(file.fileName)) continue;
      const blocks = file.statements.filter(isGlobalBlock).flatMap(moduleStatements);
      const ambient = file.statements.filter(isModuleName).flatMap(moduleStatements);
      const nested = ambient.filter(isGlobalBlock).flatMap(moduleStatements);
      const own = ts.isExternalModule(file) ? [] : file.statements;
      for (const statement of [...own, ...blocks, ...nested]) {
        const declared = ts.isVariableStatement(statement)
          ? statement.declarationList.declarations
          : [statement as ts.Node as ts.NamedDeclaration];
        for (const { name } of declared) {
          if (name && ts.isIdentifier(name) && !isGlobalBlock(name.parent)) names.add(name.text);
        }
      }
    }
    return [...names].sort();
  }

  /** Syntax errors as `[path:line, message]`, the first one of each file. */
  syntaxErrors(): [string, string][] {
    return this.treeFiles().flatMap((file) => {
      const [first] = this.program.getSyntacticDiagnostics(file);
      if (first === undefined) return [];
      const line = file.getLineAndCharacterOfPosition(first.start).line + 1;
      const message = ts.flattenDiagnosticMessageText(first.messageText, ' ');
      return [[`${this.treePath(file)}:${line}`, message] as [string, string]];
    });
  }

  namesOf(module: ts.Symbol): ModuleNames {
    const result: ModuleNames = {
      names: [],
      extendsOthers: false,
      partial: [],
    };
    const isJs = module.declarations?.some((node) => ts.isSourceFile(node) && isJavaScript(node));
    const typeStars = this.expandStars(module, result.partial);

    const exportEquals = module.exports?.get(EXPORT_EQUALS);
    if (exportEquals) {
      result.exportEquals = this.publicName('export =', exportEquals);
      const { target } = result.exportEquals;
      if (target.kind === 'external') {
        result.partial.push(`the whole export comes from ${quoted(target.from)}`);
      } else if (this.checker.getTypeOfSymbol(exportEquals).flags & ts.TypeFlags.Any) {
        result.partial.push('the exported value is not known without running the code');
      }
    }

    const seen = new Set<string>();
    for (const symbol of this.checker.getExportsAndPropertiesOfModule(module)) {
      const { name } = symbol;
      // `__@iterator@12` is a property with a symbol as its key.
      if (seen.has(name) || /^(?:export=|prototype|__esModule|__@.*)$/.test(name)) continue;
      seen.add(name);
      if (this.isFromElsewhere(module, symbol)) continue;
      const item = this.publicName(name, symbol);
      if (typeStars.has(name)) item.typeOnly = true;
      result.names.push(item);
    }
    result.extendsOthers =
      !result.names.length &&
      (module.declarations ?? [])
        .flatMap(moduleStatements)
        .some((node) => isModuleName(node) || isGlobalBlock(node));
    if (isJs && !result.names.length && !exportEquals && !result.partial.length) {
      result.partial.push('no exports found without running the code');
    }
    return result;
  }

  /**
   * Whether `symbol` is no export of `module` itself: a property that the standard library gives
   * to the exported value, or a name that another entry point adds with `declare module`.
   */
  private isFromElsewhere(module: ts.Symbol, symbol: ts.Symbol): boolean {
    const { declarations = [] } = symbol;
    if (!declarations.length || symbol.flags & ts.SymbolFlags.Alias) return false;
    if (declarations.every((node) => this.treePath(node) === undefined)) return true;
    const augmenting = declarations.map((node) => {
      const file = node.getSourceFile();
      const block = ts.findAncestor(node, isModuleName);
      return block && ts.isExternalModule(file) ? file : undefined;
    });
    if (augmenting.includes(undefined)) return false;
    const reachable = this.reachableFrom(module);
    return augmenting.every((file) => !reachable.has(file!));
  }

  private readonly reachable = new Map<ts.Symbol, Set<ts.SourceFile>>();

  /** The files that an import of `module` loads. */
  private reachableFrom(module: ts.Symbol): Set<ts.SourceFile> {
    const known = this.reachable.get(module);
    if (known) return known;
    const found = new Set(module.declarations?.filter(ts.isSourceFile));
    for (const file of found) {
      const { imports = [] } = file as unknown as {
        imports?: ts.StringLiteralLike[];
      };
      const targets = imports.flatMap(
        (specifier) => this.checker.getSymbolAtLocation(specifier)?.declarations ?? [],
      );
      targets.filter(ts.isSourceFile).forEach((target) => found.add(target));
      for (const { fileName } of file.referencedFiles) {
        const name = path.posix.join(path.posix.dirname(file.fileName), fileName);
        const target = this.program.getSourceFile(name);
        if (target) found.add(target);
      }
    }
    this.reachable.set(module, found);
    return found;
  }

  /**
   * Follow the `export * from` statements of `module`, and add those that lead out of the package
   * to `partial`: the checker says nothing about them. Returns the names that only an
   * `export type * from` gives.
   */
  private expandStars(module: ts.Symbol, partial: string[]): Set<string> {
    const names = { value: new Set<string>(), type: new Set<string>() };
    const visited = { value: new Set<ts.Symbol>(), type: new Set<ts.Symbol>() };
    const visit = (symbol: ts.Symbol, meaning: 'value' | 'type'): void => {
      if (visited[meaning].has(symbol)) return;
      visited[meaning].add(symbol);
      symbol.exports?.forEach((_, name) => {
        if (name !== EXPORT_STAR) names[meaning].add(ts.unescapeLeadingUnderscores(name));
      });
      for (const statement of (symbol.declarations ?? []).flatMap(moduleStatements)) {
        const star = this.starOf(statement);
        if (star === undefined) continue;
        const { specifier, typeOnly, text } = star;
        const target = this.checker.getSymbolAtLocation(specifier);
        if (target === undefined || !ts.isExportDeclaration(statement)) partial.push(text);
        else visit(target, typeOnly ? 'type' : meaning);
      }
    };
    visit(module, 'value');
    partial.splice(0, partial.length, ...new Set(partial));
    return new Set([...names.type].filter((name) => !names.value.has(name)));
  }

  private starOf(statement: ts.Statement) {
    const where = () => {
      const file = statement.getSourceFile();
      return `${this.treePath(file)}:${file.getLineAndCharacterOfPosition(statement.getStart()).line + 1}`;
    };
    if (ts.isExportDeclaration(statement)) {
      const { exportClause, moduleSpecifier: specifier, isTypeOnly: typeOnly } = statement;
      if (exportClause || !specifier || !ts.isStringLiteral(specifier)) return undefined;
      const text = `\`export * from ${quoted(specifier.text)}\` cannot be expanded (${where()})`;
      return { specifier, typeOnly, text };
    }
    // What the TypeScript compiler writes for the same statement in CommonJS.
    if (!ts.isExpressionStatement(statement) || !ts.isCallExpression(statement.expression)) return;
    const { expression: callee, arguments: args } = statement.expression;
    const name = ts.isPropertyAccessExpression(callee) ? callee.name : callee;
    const specifier = args[0] && requiredModule(args[0]);
    if (!specifier || !ts.isIdentifier(name) || !/^__export(?:Star)?$/.test(name.text)) return;
    const text = `the names from ${quoted(specifier.text)} are not expanded (${where()})`;
    return { specifier, typeOnly: false, text };
  }

  private publicName(name: string, start: ts.Symbol): PublicName {
    const { symbol, typeOnly, lost } = this.follow(start);
    const item: PublicName = {
      name,
      typeOnly,
      target: lost ?? this.locate(symbol),
    };
    if (!lost) this.symbols.set(item, symbol);
    return item;
  }

  private readonly symbols = new WeakMap<PublicName, ts.Symbol>();

  /** The symbol with the definition of a name from `namesOf`, unless it is not in the package. */
  definedSymbol(item: PublicName): ts.Symbol | undefined {
    return this.symbols.get(item);
  }

  /** Follow re-exports, and assignments in JavaScript, to the symbol with the definition. */
  follow(start: ts.Symbol): Resolved {
    let symbol = start;
    let typeOnly = false;
    const seen = new Set<ts.Symbol>();
    while (!seen.has(symbol)) {
      seen.add(symbol);
      const { declarations = [] } = symbol;
      const isAlias = (symbol.flags & ts.SymbolFlags.Alias) !== 0;
      typeOnly ||= declarations.some(
        (node) => ts.isTypeOnlyExportDeclaration(node) || ts.isTypeOnlyImportDeclaration(node),
      );
      const next = isAlias ? this.aliased(symbol) : this.assigned(symbol);
      if (next) {
        symbol = this.checker.getMergedSymbol(next);
        continue;
      }
      const from = this.unresolvedSource(declarations);
      if (from !== undefined) {
        // A relative path that is not there is a mistake in the package, not a dependency.
        const lost: Target = /^\.{0,2}\//.test(from)
          ? { kind: 'missing' }
          : { kind: 'external', from };
        return { symbol, typeOnly, lost };
      }
      if (isAlias) return { symbol, typeOnly, lost: { kind: 'missing' } };
      break;
    }
    typeOnly ||= !(symbol.flags & ts.SymbolFlags.Value);
    return { symbol, typeOnly };
  }

  /** The export `name` of `module`. The value of `export =` also goes by its own name. */
  exportOf(module: ts.Symbol, name: string): ts.Symbol | undefined {
    const found = this.checker
      .getExportsAndPropertiesOfModule(module)
      .find((symbol) => symbol.name === name && !this.isFromElsewhere(module, symbol));
    if (found) return found;
    const whole = module.exports?.get(EXPORT_EQUALS);
    if (!whole) return undefined;
    return name === 'default' || this.follow(whole).symbol.name === name ? whole : undefined;
  }

  /** The types that hold the members of `symbol`: of its instances, and of the value itself. */
  private memberTypes(symbol: ts.Symbol): ts.Type[] {
    const { Class, Interface, TypeAlias, Enum, Value } = ts.SymbolFlags;
    const types: ts.Type[] = [];
    if (symbol.flags & (Class | Interface | TypeAlias | Enum)) {
      types.push(this.checker.getDeclaredTypeOfSymbol(symbol));
    }
    if (symbol.flags & Value) {
      const type = this.checker.getTypeOfSymbol(symbol);
      types.push(type);
      // `const A = class {}`, and a constant with a constructor type.
      const [construct] = symbol.flags & Class ? [] : type.getConstructSignatures();
      if (construct) types.push(construct.getReturnType());
    }
    return types;
  }

  /** Members called `name`, own or inherited, that are declared in the package. */
  membersOf(symbol: ts.Symbol, name: string): ts.Symbol[] {
    const inTree = this.isMemberInTree;
    if (symbol.flags & ts.SymbolFlags.Module) {
      const found = this.checker.getExportsOfModule(symbol).filter((item) => item.name === name);
      if (found.some(inTree)) return found.filter(inTree);
    }
    const types = this.memberTypes(symbol);
    if (name === 'constructor') {
      const found = this.unnamedMember(symbol, ts.InternalSymbolName.Constructor);
      return found ? [found] : [];
    }
    // The first one is for the functions that JavaScript uses as classes.
    const found = [
      symbol.members?.get(ts.escapeLeadingUnderscores(name)),
      ...types.map((type) => this.checker.getPropertyOfType(type, name)),
    ];
    return [...new Set(found.filter(inTree))];
  }

  private readonly isMemberInTree = (member: ts.Symbol | undefined): member is ts.Symbol =>
    member !== undefined &&
    !(member.flags & ts.SymbolFlags.TypeParameter) &&
    (member.declarations ?? []).some((node) => this.treePath(node) !== undefined);

  /** A constructor, or a call, construct, or index signature: the nearest one, own or inherited. */
  private unnamedMember(symbol: ts.Symbol, key: ts.InternalSymbolName): ts.Symbol | undefined {
    const seen = new Set<ts.Symbol>();
    const visit = (owner: ts.Symbol | undefined): ts.Symbol | undefined => {
      if (!owner || seen.has(owner)) return undefined;
      seen.add(owner);
      const own = owner.members?.get(key as ts.__String);
      if (this.isMemberInTree(own)) return own;
      for (const { type } of this.basesOf(owner)) {
        const found = visit(type.symbol);
        if (found) return found;
      }
      return undefined;
    };
    return [symbol, ...this.memberTypes(symbol).map((type) => type.symbol)]
      .map(visit)
      .find((found) => found !== undefined);
  }

  /**
   * The members of a class or an interface, own and inherited, that are declared in the package.
   * Private ones, and those whose names start with `_`, are left out. Undefined for anything else.
   */
  allMembers(symbol: ts.Symbol): Map<string, ts.Symbol> | undefined {
    const { Class, Interface, Function: Fn, Module } = ts.SymbolFlags;
    // Before classes, JavaScript used functions with a prototype.
    const isOldClass = symbol.flags & Fn && symbol.members?.size;
    if (!(symbol.flags & (Class | Interface)) && !isOldClass) return undefined;
    const members = new Map<string, ts.Symbol>();
    const add = (name: string, member: ts.Symbol | undefined): void => {
      if (this.isMemberInTree(member) && !members.has(name)) members.set(name, member);
    };
    const addAll = (found: Iterable<ts.Symbol>, isStatic: boolean): void => {
      for (const member of found) {
        const { declarations = [], name } = member;
        const [node] = declarations;
        if (!node || name === 'prototype') continue;
        // The exports of `namespace A` are also properties of `class A`.
        if (isStatic && symbol.flags & Module && !ts.isClassElement(node)) continue;
        if (
          declarations.some(
            (item) =>
              ts.getCombinedModifierFlags(item as ts.Declaration) & ts.ModifierFlags.Private,
          )
        )
          continue;
        const symbolKey = /^__@/.test(name)
          ? ts.getNameOfDeclaration(node as ts.Declaration)?.getText()
          : undefined;
        if (symbolKey === undefined && /^[_#]/.test(name)) continue;
        add((isStatic ? 'static ' : '') + (symbolKey ?? name), member);
      }
    };
    const { Constructor, Call, New, Index } = ts.InternalSymbolName;
    add('constructor', this.unnamedMember(symbol, Constructor));
    add('(call)', this.unnamedMember(symbol, Call));
    add('(new)', this.unnamedMember(symbol, New));
    add('(index)', this.unnamedMember(symbol, Index));
    if (isOldClass) addAll(symbol.members!.values(), false);
    if (symbol.flags & (Class | Interface)) {
      addAll(this.checker.getPropertiesOfType(this.checker.getDeclaredTypeOfSymbol(symbol)), false);
    }
    if (symbol.flags & Class) {
      addAll(this.checker.getPropertiesOfType(this.checker.getTypeOfSymbol(symbol)), true);
    }
    return members;
  }

  /** The class or the like around a member. */
  parentOf(member: ts.Symbol): ts.Symbol | undefined {
    const { parent } = member as unknown as { parent?: ts.Symbol };
    return parent && this.checker.getMergedSymbol(parent);
  }

  private basesOf(symbol: ts.Symbol): { text: string; type: ts.Type }[] {
    return (symbol.declarations ?? []).flatMap((node) => {
      if (!ts.isClassLike(node) && !ts.isInterfaceDeclaration(node)) return [];
      return (node.heritageClauses ?? [])
        .filter((clause) => clause.token === ts.SyntaxKind.ExtendsKeyword)
        .flatMap((clause) => [...clause.types])
        .map((base) => ({
          text: base.expression.getText(),
          type: this.checker.getTypeAtLocation(base),
        }));
    });
  }

  /** Base classes of `symbol`, at any level, whose definition is not in the package. */
  unknownBases(symbol: ts.Symbol): string[] {
    const unknown = new Set<string>();
    const seen = new Set<ts.Symbol>();
    const visit = (owner: ts.Symbol | undefined): void => {
      if (!owner || seen.has(owner)) return;
      seen.add(owner);
      for (const { text, type } of this.basesOf(owner)) {
        if (type.flags & ts.TypeFlags.Any) unknown.add(text);
        else visit(type.symbol);
      }
    };
    [symbol, ...this.memberTypes(symbol).map((type) => type.symbol)].forEach(visit);
    return [...unknown];
  }

  /** The symbol that a declaration in `file` creates. */
  symbolOf(node: ts.Node): ts.Symbol | undefined {
    const { symbol } = node as unknown as { symbol?: ts.Symbol };
    return symbol && this.checker.getMergedSymbol(symbol);
  }

  /**
   * The definitions in the package that the types in `node` name. Bodies, values, and JavaScript
   * are left out, and so is a base class: its members are already those of the class.
   */
  typesUsedIn(node: ts.Node): Set<ts.Symbol> {
    const found = new Set<ts.Symbol>();
    const add = (name: ts.Node): void => {
      const start = this.checker.getSymbolAtLocation(name);
      if (!start) return;
      const { symbol, lost } = this.follow(start);
      const { TypeParameter, Module, EnumMember } = ts.SymbolFlags;
      if (lost || symbol.flags & TypeParameter) return;
      const whole = symbol.flags & EnumMember ? this.parentOf(symbol) : symbol;
      if (!whole || (whole.flags & Module && !(whole.flags & ~Module))) return;
      if (this.nodesOf(whole).length) found.add(whole);
    };
    const visit = (child: ts.Node): void => {
      if (ts.isTypeReferenceNode(child)) add(child.typeName);
      else if (ts.isTypeQueryNode(child)) add(child.exprName);
      else if (ts.isImportTypeNode(child) && child.qualifier) add(child.qualifier);
      if (ts.isBlock(child) || ts.isExpressionStatement(child)) return;
      ts.forEachChild(child, (next) => {
        const { initializer, body } = child as {
          initializer?: ts.Node;
          body?: ts.Node;
        };
        if (next !== initializer && next !== body) visit(next);
      });
    };
    if (isJavaScript(node) || ts.isSourceFile(node) || ts.isModuleDeclaration(node)) return found;
    if (ts.isClassLike(node) || ts.isInterfaceDeclaration(node)) {
      const bases = (node.heritageClauses ?? []).flatMap((clause) => [...clause.types]);
      for (const part of [
        ...(node.typeParameters ?? []),
        ...bases.flatMap((base) => [...(base.typeArguments ?? [])]),
      ]) {
        visit(part);
      }
    } else visit(node);
    return found;
  }

  sourceFile(file: string): ts.SourceFile | undefined {
    return this.program.getSourceFile(`${this.files.root}/${file}`);
  }

  private aliased(symbol: ts.Symbol): ts.Symbol | undefined {
    const candidates = [
      () => this.checker.getImmediateAliasedSymbol(symbol),
      () => this.checker.getAliasedSymbol(symbol),
    ];
    for (const candidate of candidates) {
      const target = candidate();
      if (target?.declarations?.length) return target;
    }
    return undefined;
  }

  /** What `exports.a = b` or `{ a }` in JavaScript, or a file with `export =`, stands for. */
  private assigned(symbol: ts.Symbol): ts.Symbol | undefined {
    const exportEquals = symbol.exports?.get(EXPORT_EQUALS);
    if (exportEquals) return exportEquals;
    const written = symbol.valueDeclaration ?? symbol.declarations?.[0];
    if (!written || !isJavaScript(written)) return undefined;
    const declaration = wholeAssignment(written);
    let target: ts.Symbol | undefined;
    if (ts.isShorthandPropertyAssignment(declaration)) {
      target = this.checker.getShorthandAssignmentValueSymbol(declaration);
    } else {
      const value = assignedValue(declaration);
      if (!value) return undefined;
      const specifier = requiredModule(value);
      if (specifier) target = this.checker.getSymbolAtLocation(specifier);
      else if (ts.isIdentifier(value) || ts.isPropertyAccessExpression(value)) {
        target = this.checker.getSymbolAtLocation(value);
      }
    }
    // `undefined` and globals such as `Promise` say less than the line of the export.
    return target?.declarations?.some((node) => this.treePath(node) !== undefined)
      ? target
      : undefined;
  }

  /** The module that `declarations` import from, if it could not be found. */
  private unresolvedSource(declarations: readonly ts.Node[], depth = 0): string | undefined {
    for (const declaration of declarations.map(wholeAssignment)) {
      let specifier: ts.Node | undefined;
      let reference: ts.Node | undefined;
      const owner = ts.findAncestor(
        declaration,
        (node) =>
          ts.isStatement(node) || ts.isVariableDeclaration(node) || ts.isBinaryExpression(node),
      );
      if (owner && (ts.isImportDeclaration(owner) || ts.isExportDeclaration(owner))) {
        specifier = owner.moduleSpecifier;
      } else if (owner && ts.isImportEqualsDeclaration(owner)) {
        const { moduleReference } = owner;
        if (ts.isExternalModuleReference(moduleReference)) specifier = moduleReference.expression;
        else reference = moduleReference;
      } else if (owner && ts.isExportAssignment(owner)) {
        reference = owner.expression;
      } else if (isJavaScript(declaration)) {
        reference = ts.isShorthandPropertyAssignment(declaration)
          ? declaration.name
          : (assignedValue(declaration) ??
            (owner && ts.isVariableDeclaration(owner) ? owner.initializer : undefined));
      }
      const start = reference && leftmost(reference);
      if (start) {
        specifier = requiredModule(start);
        if (!specifier && ts.isIdentifier(start) && depth < 10) {
          const symbol = ts.isShorthandPropertyAssignment(start.parent)
            ? this.checker.getShorthandAssignmentValueSymbol(start.parent)
            : this.checker.getSymbolAtLocation(start);
          const nested = (symbol?.declarations ?? []).filter((node) => node !== declaration);
          const found = this.unresolvedSource(nested, depth + 1);
          if (found !== undefined) return found;
        }
      }
      if (specifier && ts.isStringLiteralLike(specifier)) {
        if (!this.checker.getSymbolAtLocation(specifier)) return specifier.text;
      }
    }
    return undefined;
  }

  /** The declarations of `symbol` in the package. The value comes first. */
  nodesOf(symbol: ts.Symbol): ts.Node[] {
    const all = (symbol.declarations ?? [])
      .map(wholeAssignment)
      .filter((node) => this.treePath(node) !== undefined);
    // In JavaScript, `A.b = 1` also counts as a declaration of `A`: a bare name.
    const named = all.filter((node) => !ts.isIdentifier(node));
    const own = named.length ? named : all;
    // `interface A` alone would look as if A could not be used as a value.
    const value = symbol.valueDeclaration && wholeAssignment(symbol.valueDeclaration);
    const first = value && own.includes(value) ? value : own[0];
    return first ? [first, ...own.filter((other) => other !== first)] : [];
  }

  locate(symbol: ts.Symbol): Target {
    const nodes = this.nodesOf(symbol);
    const [node] = nodes;
    if (!node) {
      return symbol.declarations?.length
        ? { kind: 'external', from: 'global' }
        : { kind: 'missing' };
    }
    const path = this.treePath(node)!;
    if (ts.isSourceFile(node)) return { kind: 'module', path };
    return {
      kind: 'definition',
      ...describe(node, path),
      definitions: nodes.map(definitionKind),
    };
  }

  /** The path in the tree of a node from `nodesOf`. */
  definitionPath(node: ts.Node): string {
    return this.treePath(node)!;
  }

  definitionOf(node: ts.Node): Definition {
    return describe(node, this.treePath(node)!);
  }
}

/** The public modules of a package, and the entry points that are not modules. */
export function listModules({
  name,
  treeDir,
  files,
  entryPoints,
}: {
  name: string;
  treeDir: string;
  files: readonly TreeFile[];
  entryPoints: readonly EntryPoint[];
}): { program: PackageProgram; modules: NamedModule[]; scripts: string[] } {
  const pathOf = (entry: EntryPoint) => entry.types ?? entry.implementation;
  const roots = new Set(entryPoints.map(pathOf).filter((file) => file !== undefined));
  const program = new PackageProgram(name, treeDir, files, [...roots]);
  const modules: NamedModule[] = [];
  const scripts: string[] = [];
  for (const entry of entryPoints) {
    const path = pathOf(entry);
    const isCode = path !== undefined && /\.[cm]?[jt]sx?$/.test(path);
    const symbol = isCode ? program.moduleOf(path) : undefined;
    let found: ModuleNames = { names: [], extendsOthers: false, partial: [] };
    if (symbol) found = program.namesOf(symbol);
    else if (entry.types !== undefined) {
      scripts.push(entry.subpath);
      continue;
    } else if (path === undefined) found.partial.push('no file found for this entry point');
    else {
      found.partial.push(
        isCode ? 'no exports found without running the code' : 'the entry point is not JavaScript',
      );
    }
    modules.push({
      name: entry.subpath,
      ...(path === undefined ? {} : { path }),
      ...found,
    });
  }
  if (scripts.length) {
    for (const [ambient, symbol] of program.ambientModules()) {
      const path = program.pathOf(symbol);
      modules.push({
        name: ambient,
        ...(path === undefined ? {} : { path }),
        ...program.namesOf(symbol),
      });
    }
  }
  return { program, modules, scripts };
}

/** Where a declaration is in its file, and its signature. */
export function describe(node: ts.Node, path: string): Definition {
  const file = node.getSourceFile();
  const whole = wholeStatement(node);
  const lineOf = (position: number) => file.getLineAndCharacterOfPosition(position).line + 1;
  const short = shortSignature(node);
  return {
    path,
    line: ts.isSourceFile(node) ? 1 : lineOf(whole.getStart(file)),
    endLine: lineOf(whole.getEnd()),
    signature: ts.isSourceFile(node) ? 'module' : signatureOf(node),
    ...(short === undefined ? {} : { short }),
  };
}

/** The statement of a variable, when it declares only that one. */
function wholeStatement(node: ts.Node): ts.Node {
  if (!ts.isVariableDeclaration(node) || !ts.isVariableDeclarationList(node.parent)) return node;
  const { declarations, parent } = node.parent;
  return declarations.length === 1 && ts.isVariableStatement(parent) ? parent : node;
}

function definitionKind(node: ts.Node): string {
  if (ts.isFunctionLike(node)) return 'function';
  if (ts.isClassLike(node)) return 'class';
  if (ts.isInterfaceDeclaration(node)) return 'interface';
  if (ts.isTypeAliasDeclaration(node)) return 'type';
  if (ts.isEnumDeclaration(node)) return 'enum';
  if (ts.isModuleDeclaration(node)) return 'namespace';
  return 'value';
}
