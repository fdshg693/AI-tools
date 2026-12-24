/** The worker thread of `surface.ts`: it parses package code, and never runs it. */

import { parentPort, workerData } from 'node:worker_threads';
import { collectApi } from './api';
import { listModules } from './program';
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

export function collectSurface(input: SurfaceInput): Surface {
  const { program, modules, scripts } = listModules(input);
  return {
    modules: mergeSame(modules.map((module) => ({ ...module, sameAs: [] }))),
    scripts,
    globals: program.globalNames(),
    syntaxErrors: program.syntaxErrors(),
  };
}

if (parentPort) {
  const { query, compare, ...input } = workerData as WorkerInput;
  const read = compare ? collectApi : collectSurface;
  parentPort.postMessage(query ? searchSymbol(input, query) : read(input));
}
