import { defineConfig } from 'tsup';

// サイトと Lambda は exports の ./core（TS ソース）を直接読む。ここでのビルドは CLI の bin 用と、
// core を JS で使いたいとき用の dist/core.js。
export default defineConfig([
  {
    entry: { core: 'src/core/index.ts' },
    format: ['esm'],
    target: 'node20',
    clean: true,
    sourcemap: true,
    bundle: true,
    skipNodeModulesBundle: true,
  },
  {
    entry: { cli: 'src/cli/bin.ts' },
    format: ['esm'],
    target: 'node20',
    sourcemap: true,
    bundle: true,
    skipNodeModulesBundle: true,
    banner: { js: '#!/usr/bin/env node' },
  },
]);
