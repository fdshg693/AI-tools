/** The public surface of a package: reading it in a worker thread, and its lines in the index. */

import { Worker } from 'node:worker_threads';
import { TREE_DIRNAME } from './cache';
import {
  SURFACE_LINE_LIMIT,
  SURFACE_LIST_LIMIT,
  SURFACE_MEMORY_MB,
  SURFACE_MODULE_LIMIT,
  SURFACE_NAME_LIMIT,
  SURFACE_TIMEOUT_MS,
  errorText,
  oneLine,
} from './config';
import type { EntryPoint, TreeFile } from './layout';
import type { Api } from './api';
import type { NamedModule, PublicName } from './program';
import type { SymbolQuery, SymbolSearch } from './symbol';

export interface SurfaceInput {
  name: string;
  treeDir: string;
  files: TreeFile[];
  entryPoints: EntryPoint[];
}

export interface ModuleSurface extends NamedModule {
  /** Other modules with the same names and definitions. */
  sameAs: string[];
}

export interface Surface {
  modules: ModuleSurface[];
  /** Entry points whose type definitions have no imports and exports. */
  scripts: string[];
  globals: string[];
  /** `[path:line, message]` */
  syntaxErrors: [string, string][];
}

export interface SurfaceFailure {
  error: string;
}

export type TypesPackage = { state: 'none' } | { state: 'found' | 'unchecked'; name: string };

/** What the worker gets. It lists the names, unless `query` or `compare` is set. */
export interface WorkerInput extends SurfaceInput {
  query?: SymbolQuery;
  /** Read what `--diff` compares. */
  compare?: boolean;
}

export interface SurfaceLimits {
  timeoutMs: number;
  memoryMb: number;
}

const PREFIX = `${TREE_DIRNAME}/`;

const DEFAULT_LIMITS: SurfaceLimits = {
  timeoutMs: SURFACE_TIMEOUT_MS,
  memoryMb: SURFACE_MEMORY_MB,
};

/** Never rejects: an index without this section is still useful. */
export function readSurface(
  input: SurfaceInput,
  limits?: SurfaceLimits,
): Promise<Surface | SurfaceFailure> {
  return runWorker<Surface>(input, limits);
}

/** Never rejects either. */
export function findSymbol(
  input: SurfaceInput,
  query: SymbolQuery,
): Promise<SymbolSearch | SurfaceFailure> {
  return runWorker<SymbolSearch>({ ...input, query });
}

/** Never rejects either. */
export function readApi(input: SurfaceInput): Promise<Api | SurfaceFailure> {
  return runWorker<Api>({ ...input, compare: true });
}

function runWorker<Result>(
  input: WorkerInput,
  { timeoutMs, memoryMb }: SurfaceLimits = DEFAULT_LIMITS,
): Promise<Result | SurfaceFailure> {
  // The tests run the sources; the build puts both files in dist/.
  const file = import.meta.url.endsWith('.ts') ? './surface-worker.ts' : './surface-worker.js';
  return new Promise((resolve) => {
    const worker = new Worker(new URL(file, import.meta.url), {
      workerData: input,
      resourceLimits: { maxOldGenerationSizeMb: memoryMb },
    });
    const finish = (result: Result | SurfaceFailure) => {
      clearTimeout(timer);
      resolve(result);
      void worker.terminate();
    };
    const timer = setTimeout(
      () => finish({ error: `the analysis took more than ${timeoutMs / 1000} seconds` }),
      timeoutMs,
    );
    worker.once('message', finish);
    worker.once('error', (error) => finish({ error: errorText(error) }));
    worker.once('exit', (code) => finish({ error: `the analysis stopped with code ${code}` }));
  });
}

export function clip(text: string, limit: number): string {
  return text.length <= limit ? text : `${text.slice(0, Math.max(limit - 1, 0))}…`;
}

export function nameList(names: readonly string[]): string {
  const shown = names.slice(0, SURFACE_LIST_LIMIT).map((name) => `\`${oneLine(name)}\``);
  const rest = names.length - shown.length;
  return shown.join(', ') + (rest > 0 ? ` (${rest} more)` : '');
}

/** One line for a name. The location is never cut; the signature is. */
export function formatName({ name, typeOnly, target }: PublicName): string {
  const head = `- ${oneLine(name)}: `;
  const typeMark = typeOnly ? ' (type only)' : '';
  switch (target.kind) {
    case 'external':
      return `${head}external: ${oneLine(target.from)}${typeMark}`;
    case 'missing':
      return `${head}definition not found${typeMark}`;
    case 'module':
      return `${head}${oneLine(PREFIX + target.path)} module${typeMark}`;
    case 'definition': {
      const { path, line, endLine, signature, short, definitions } = target;
      const kinds = [...new Set(definitions)];
      const count =
        definitions.length > 1
          ? ` (${definitions.length} definitions${kinds.length > 1 ? `: ${kinds.join(', ')}` : ''})`
          : '';
      // An interface or a type says so itself.
      const isType = kinds.every((kind) => kind === 'interface' || kind === 'type');
      const start = `${head}${oneLine(PREFIX + path)}:${line}-${endLine} `;
      let tail = count + (isType ? '' : typeMark);
      let text = signature;
      if (start.length + text.length + tail.length > SURFACE_LINE_LIMIT && short !== undefined) {
        tail = ` (types omitted)${tail}`;
        text = short;
      }
      return start + clip(text, SURFACE_LINE_LIMIT - start.length - tail.length) + tail;
    }
  }
}

function formatModule(module: ModuleSurface): string[] {
  const { name, path, sameAs, names, exportEquals, extendsOthers, partial } = module;
  const types = names.filter((item) => item.typeOnly);
  const external = names.filter((item) => item.target.kind === 'external').length;
  const counts = `${names.length - types.length} values, ${types.length} types`;
  // Values first: they are what a caller looks for, and the list may be cut.
  const sorted = [...names.filter((item) => !item.typeOnly), ...types];
  const lines = [`### ${oneLine(name)}`, ''];
  if (path !== undefined) lines.push(`- Entry: ${oneLine(PREFIX + path)}`);
  if (sameAs.length) lines.push(`- Same as \`${oneLine(name)}\`: ${nameList(sameAs)}`);
  lines.push(`- Names: ${names.length} (${counts}${external ? `; ${external} external` : ''})`);
  lines.push(...partial.map((reason) => `- Partial: ${oneLine(reason)}`), '');
  if (exportEquals) lines.push(formatName(exportEquals));
  lines.push(...sorted.slice(0, SURFACE_NAME_LIMIT).map(formatName));
  if (names.length > SURFACE_NAME_LIMIT) {
    lines.push(`- (truncated: showing ${SURFACE_NAME_LIMIT} of ${names.length} names)`);
  }
  if (!names.length && !exportEquals) {
    lines.push(extendsOthers ? '- (none: it only extends other declarations)' : '- (none)');
  }
  return lines;
}

function typesLine(types: TypesPackage): string {
  const start = '- No type definitions; names are read from JavaScript.';
  if (types.state === 'found') return `${start} Types: \`npminspect ${types.name}\``;
  if (types.state === 'none') return start;
  return `${start} \`${types.name}\` was not checked (\`--refresh\` checks it)`;
}

/** Lines of the public surface section. Pass `types` for a package without type definitions. */
export function formatSurface(surface: Surface | SurfaceFailure, types?: TypesPackage): string[] {
  const blocks: string[][] = [];
  if (types) blocks.push([typesLine(types)]);
  if ('error' in surface) return [...(blocks[0] ?? []), `- Not available: ${surface.error}`];
  const { modules, scripts, globals, syntaxErrors } = surface;
  if (scripts.length) {
    blocks.push([
      `- Entry points that only declare modules and globals: ${nameList(scripts)}`,
      ...(modules.length ? [] : ['- Modules: (none)']),
    ]);
  }
  blocks.push(...modules.slice(0, SURFACE_MODULE_LIMIT).map(formatModule));
  const hidden = modules.slice(SURFACE_MODULE_LIMIT).map((module) => module.name);
  if (hidden.length) {
    const total = `showing ${SURFACE_MODULE_LIMIT} of ${modules.length} entry points`;
    blocks.push(['### Not shown', '', `- (truncated: ${total}): ${nameList(hidden)}`]);
  }
  if (globals.length) {
    blocks.push(['### Globals', '', `- Names: ${globals.length}`, `- ${nameList(globals)}`]);
  }
  if (syntaxErrors.length) {
    const lines = syntaxErrors
      .slice(0, SURFACE_LIST_LIMIT)
      .map(([where, message]) => `- ${oneLine(PREFIX + where)} ${oneLine(message)}`);
    blocks.push(['### Syntax errors', '', ...lines]);
  }
  if (!blocks.length) return ['- (none)'];
  return blocks.flatMap((block, index) => (index ? ['', ...block] : block));
}
