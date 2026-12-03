import type { SnapshotModel } from './types';

/** intelligence と領域別指数の出典表示（CLI の表とサイトのフッタで共有する）。 */
export const ATTRIBUTION = '指数（intelligence と領域別）は Artificial Analysis 由来（OpenRouter Models API 経由）。';
export const ATTRIBUTION_URL = 'https://artificialanalysis.ai/';

/** `engineering_index` → `engineering`、`finance_and_accounting_index` → `finance`（表の見出し用）。 */
export function domainLabel(key: string): string {
  const base = key.replace(/_index$/, '');
  return base.split('_and_')[0] ?? base;
}

/** モデル群に出てくる領域別指数のキー（API のキー名）を、重複を除いてソートして返す。 */
export function availableDomains(models: readonly Pick<SnapshotModel, 'domainIndexes'>[]): string[] {
  const keys = new Set<string>();
  for (const m of models) for (const key of Object.keys(m.domainIndexes ?? {})) keys.add(key);
  return [...keys].sort();
}
