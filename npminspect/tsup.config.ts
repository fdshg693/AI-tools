import { defineConfig } from 'tsup';

export default defineConfig({
  entry: { cli: 'src/bin.ts' },
  format: ['esm'],
  target: 'node22',
  clean: true,
  sourcemap: true,
  bundle: true,
  skipNodeModulesBundle: true,
  banner: { js: '#!/usr/bin/env node' },
});
