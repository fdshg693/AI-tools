/** What `--diff` compares: public names and members with their full signatures. */

import ts from 'typescript';
import { listModules, type NamedModule, type PackageProgram, type PublicName } from './program';
import { signatureOf } from './signature';
import type { SurfaceInput } from './surface';

interface Compared extends PublicName {
  /** One for each definition, without repeats. */
  signatures: string[];
  /** `signatures` without differences in spaces, quotes, and separators, for comparing. */
  keys: string[];
}

export interface ApiMember extends Compared {
  /** Where the definition is; the same for every class that inherits it. */
  id: string;
  /** The `id` of the class that defines it. */
  definedIn?: string;
}

export interface ApiClass {
  id: string;
  members: ApiMember[];
  /** Base classes that are not in the package. */
  unknownBases: string[];
}

export interface ApiName extends Compared {
  /** The members of a class or an interface. */
  class?: ApiClass;
  /** The names in a namespace; one level only. */
  children?: ApiName[];
}

export interface ApiModule {
  name: string;
  /** Names are read from type definitions, not from JavaScript. */
  typed: boolean;
  names: ApiName[];
  partial: string[];
}

/** A type that public names use, but that no entry point exports. */
export interface HiddenType extends ApiName {
  /** The public names that lead to it, the nearest ones first. */
  usedBy: { module: string; name: string }[];
}

export interface Api {
  modules: ApiModule[];
  hidden: HiddenType[];
  /** `[path:line, message]` */
  syntaxErrors: [string, string][];
}

const OPENERS = new Set([
  ts.SyntaxKind.OpenBraceToken,
  ts.SyntaxKind.OpenParenToken,
  ts.SyntaxKind.OpenBracketToken,
  ts.SyntaxKind.LessThanToken,
]);
const CLOSERS = new Set([
  ts.SyntaxKind.CloseBraceToken,
  ts.SyntaxKind.CloseParenToken,
  ts.SyntaxKind.CloseBracketToken,
  ts.SyntaxKind.GreaterThanToken,
  ts.SyntaxKind.EndOfFileToken,
]);

/** The tokens of a signature: equal for texts that differ only in how they are written. */
export function comparisonKey(signature: string): string {
  const scanner = ts.createScanner(ts.ScriptTarget.ESNext, true);
  scanner.setText(signature);
  const tokens: string[] = [];
  const open: ts.SyntaxKind[] = [];
  for (;;) {
    const kind = scanner.scan();
    if (CLOSERS.has(kind) && /^[;,]$/.test(tokens.at(-1) ?? '')) tokens.pop();
    if (kind === ts.SyntaxKind.EndOfFileToken) return tokens.join(' ');
    if (OPENERS.has(kind)) open.push(kind);
    else if (CLOSERS.has(kind)) open.pop();
    if (kind === ts.SyntaxKind.CommaToken && open.at(-1) === ts.SyntaxKind.OpenBraceToken) {
      // Both can stand between the members of a type.
      tokens.push(';');
      continue;
    }
    const isLeadingBar =
      (kind === ts.SyntaxKind.BarToken || kind === ts.SyntaxKind.AmpersandToken) &&
      /^[=:(<,]$/.test(tokens.at(-1) ?? '');
    if (isLeadingBar) continue;
    tokens.push(
      kind === ts.SyntaxKind.StringLiteral
        ? JSON.stringify(scanner.getTokenValue())
        : scanner.getTokenText(),
    );
  }
}

class Reader {
  private readonly classes = new Map<ts.Symbol, ApiClass>();
  /** By `id`: inherited members of a generic class have a symbol for each use. */
  private readonly members = new Map<string, ApiMember>();
  private readonly namespaces = new Map<ts.Symbol, ApiName[]>();
  private readonly used = new Map<ts.Symbol, Set<ts.Symbol>>();

  constructor(private readonly program: PackageProgram) {}

  names(items: readonly PublicName[], expand = true): ApiName[] {
    return items.map((item) => {
      const symbol = this.program.definedSymbol(item);
      if (!symbol) return { ...item, signatures: [], keys: [] };
      const found = this.classOf(symbol);
      const isNamespace = expand && (symbol.flags & ts.SymbolFlags.Module) !== 0;
      return {
        ...item,
        ...this.textsOf(symbol),
        ...(found ? { class: found } : {}),
        ...(isNamespace ? { children: this.childrenOf(symbol) } : {}),
      };
    });
  }

  private textsOf(symbol: ts.Symbol) {
    const nodes = this.program.nodesOf(symbol).filter((node) => !ts.isSourceFile(node));
    const texts = new Map<string, string>();
    for (const node of nodes) {
      const signature = signatureOf(node);
      const key = comparisonKey(signature);
      if (!texts.has(key)) texts.set(key, signature);
    }
    return { signatures: [...texts.values()], keys: [...texts.keys()] };
  }

  private childrenOf(symbol: ts.Symbol): ApiName[] {
    let found = this.namespaces.get(symbol);
    if (!found) {
      found = this.names(this.program.namesOf(symbol).names, false);
      this.namespaces.set(symbol, found);
    }
    return found;
  }

  /** The types in the signatures of `symbol` and of its members. */
  private usedBy(symbol: ts.Symbol): Set<ts.Symbol> {
    let found = this.used.get(symbol);
    if (!found) {
      const members = this.program.allMembers(symbol)?.values() ?? [];
      const nodes = [symbol, ...members].flatMap((item) => this.program.nodesOf(item));
      found = new Set(nodes.flatMap((node) => [...this.program.typesUsedIn(node)]));
      this.used.set(symbol, found);
    }
    return found;
  }

  /** The types behind the public names of all modules that are not public themselves. */
  hiddenTypes(modules: readonly NamedModule[]): HiddenType[] {
    const roots: { module: string; name: string; symbol: ts.Symbol }[] = [];
    for (const { name: module, names, exportEquals } of modules) {
      for (const item of [...(exportEquals ? [exportEquals] : []), ...names]) {
        const symbol = this.program.definedSymbol(item);
        if (!symbol) continue;
        roots.push({ module, name: item.name, symbol });
        if (item === exportEquals || !(symbol.flags & ts.SymbolFlags.Module)) continue;
        for (const child of this.program.namesOf(symbol).names) {
          const inner = this.program.definedSymbol(child);
          if (inner)
            roots.push({
              module,
              name: `${item.name}.${child.name}`,
              symbol: inner,
            });
        }
      }
    }
    const isPublic = new Set(roots.map((root) => root.symbol));
    const users = new Map<ts.Symbol, { depth: number; module: string; name: string }[]>();
    for (const { module, name, symbol } of roots) {
      const seen = new Set<ts.Symbol>();
      let level = [symbol];
      for (let depth = 0; level.length; depth++) {
        const next: ts.Symbol[] = [];
        for (const type of level.flatMap((item) => [...this.usedBy(item)])) {
          if (isPublic.has(type) || seen.has(type)) continue;
          seen.add(type);
          next.push(type);
          const known = users.get(type);
          if (known) known.push({ depth, module, name });
          else users.set(type, [{ depth, module, name }]);
        }
        level = next;
      }
    }
    return [...users].map(([symbol, places]) => {
      const found = this.classOf(symbol);
      return {
        name: symbol.name,
        typeOnly: false,
        target: this.program.locate(symbol),
        ...this.textsOf(symbol),
        ...(found ? { class: found } : {}),
        usedBy: places
          .sort((a, b) => a.depth - b.depth)
          .map(({ module, name }) => ({ module, name })),
      };
    });
  }

  private idOf(symbol: ts.Symbol): string | undefined {
    const [node] = this.program.nodesOf(symbol);
    return node && `${this.program.definitionPath(node)}:${node.pos}`;
  }

  private classOf(symbol: ts.Symbol): ApiClass | undefined {
    const known = this.classes.get(symbol);
    if (known) return known;
    const id = this.idOf(symbol);
    const members = this.program.allMembers(symbol);
    if (id === undefined || !members) return undefined;
    const found: ApiClass = {
      id,
      members: [...members].map(([name, member]) => this.memberOf(name, member)),
      unknownBases: this.program.unknownBases(symbol),
    };
    this.classes.set(symbol, found);
    return found;
  }

  private memberOf(name: string, symbol: ts.Symbol): ApiMember {
    const id = `${this.idOf(symbol)} ${name}`;
    let found = this.members.get(id);
    if (!found) {
      const parent = this.program.parentOf(symbol);
      const definedIn = parent && this.idOf(parent);
      found = {
        name,
        id,
        typeOnly: false,
        target: this.program.locate(symbol),
        ...this.textsOf(symbol),
        ...(definedIn === undefined ? {} : { definedIn }),
      };
      this.members.set(id, found);
    }
    return found;
  }
}

export function collectApi(input: SurfaceInput): Api {
  const { program, modules } = listModules(input);
  const reader = new Reader(program);
  return {
    modules: modules.map(({ name, path, names, exportEquals, partial }) => ({
      name,
      typed: path !== undefined && /\.[cm]?tsx?$/.test(path),
      // What is in the namespace of `export =` is already in `names`.
      names: [...reader.names(exportEquals ? [exportEquals] : [], false), ...reader.names(names)],
      partial,
    })),
    hidden: reader.hiddenTypes(modules),
    syntaxErrors: program.syntaxErrors(),
  };
}
