import { defineConfig } from 'tsup';

// サイトと Lambda は exports の ./core（TS ソース）を直接読むので、ここでのビルドは
// CLI の bin 用。CLI のエントリは Step3 で足す。
export default defineConfig({
  entry: { core: 'src/core/index.ts' },
  format: ['esm'],
  target: 'node20',
  clean: true,
  sourcemap: true,
  bundle: true,
  skipNodeModulesBundle: true,
});
