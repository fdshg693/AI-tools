/** The worker thread of `readSurface` and `findSymbol`: it parses package code, and never runs it. */

import { parentPort, workerData } from 'node:worker_threads';
import { PackageProgram, type ModuleNames } from './program';
import type { ModuleSurface, Surface, SurfaceInput, WorkerInput } from './surface';
import { searchSymbol } from './symbol';

/** Merge modules with the same names and definitions into the first one. */
function mergeSame(modules: readonly ModuleSurface[]): ModuleSurface[] {
  const kept = new Map<string, ModuleSurface>();
  for (const module of modules) {
    const { names, exportEquals, partial } = module;
    const isEmpty = !names.length && !exportEquals;
    const sorted = [...names].sort((a, b) => (a.name < b.name ? -1 : 1));
    const key = isEmpty ? module.name : JSON.stringify([sorted, exportEquals, partial]);
    const first = kept.get(key);
    if (first) first.sameAs.push(module.name);
    else kept.set(key, module);
  }
  return [...kept.values()];
}

export function collectSurface({ name, treeDir, files, entryPoints }: SurfaceInput): Surface {
  const pathOf = (entry: SurfaceInput['entryPoints'][number]) =>
    entry.types ?? entry.implementation;
  const roots = new Set(entryPoints.map(pathOf).filter((file) => file !== undefined));
  const program = new PackageProgram(name, treeDir, files, [...roots]);
  const modules: ModuleSurface[] = [];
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
      sameAs: [],
      ...found,
    });
  }
  if (scripts.length) {
    for (const [ambient, symbol] of program.ambientModules()) {
      const path = program.pathOf(symbol);
      modules.push({
        name: ambient,
        ...(path === undefined ? {} : { path }),
        sameAs: [],
        ...program.namesOf(symbol),
      });
    }
  }
  return {
    modules: mergeSame(modules),
    scripts,
    globals: program.globalNames(),
    syntaxErrors: program.syntaxErrors(),
  };
}

if (parentPort) {
  const { query, ...input } = workerData as WorkerInput;
  parentPort.postMessage(query ? searchSymbol(input, query) : collectSurface(input));
}
