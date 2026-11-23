import {
  DEFAULT_PROVIDERS,
  fetchModels,
  normalizeModels,
  priceOf,
  selectPareto,
  unknownProviders,
  type PriceField,
  type SnapshotModel,
} from '../../core';
import { alignTable, formatIndex, formatPrice, toJson } from '../format';
import { UsageError, type CliIO } from '../io';

export const ATTRIBUTION = '指数（intelligence と領域別）は Artificial Analysis 由来（OpenRouter Models API 経由）。';

export type CompareOptions = {
  priceField: PriceField;
  /** 省略すると既定の 9 系統。 */
  providers?: string[];
  minIndex: number;
  /** undefined: 領域別指数を出さない。'all': 値のある全領域。配列: 指定した領域だけ。 */
  domains?: 'all' | string[];
  json: boolean;
};

/** `engineering_index` → `engineering`、`finance_and_accounting_index` → `finance`（表の見出し用）。 */
export function domainLabel(key: string): string {
  const base = key.replace(/_index$/, '');
  return base.split('_and_')[0] ?? base;
}

/** 指定（キー・`_index` 抜き・見出しのどれでも可）を API のキー名に解決する。 */
export function resolveDomains(requested: 'all' | string[], available: readonly string[]): string[] {
  if (requested === 'all') return [...available];
  const resolved: string[] = [];
  const unknown: string[] = [];
  for (const name of requested) {
    const key = available.find((k) => k === name || k.replace(/_index$/, '') === name || domainLabel(k) === name);
    if (key === undefined) unknown.push(name);
    else if (!resolved.includes(key)) resolved.push(key);
  }
  if (unknown.length > 0) {
    const allowed = available.map(domainLabel).join(', ') || '（なし）';
    throw new UsageError(`不明な領域です: ${unknown.join(', ')}（使える値: ${allowed}）`);
  }
  return resolved;
}

function availableDomains(models: readonly SnapshotModel[]): string[] {
  const keys = new Set<string>();
  for (const m of models) for (const key of Object.keys(m.domainIndexes ?? {})) keys.add(key);
  return [...keys].sort();
}

/**
 * intelligence と価格の Pareto 最適モデルを価格の安い順に出す（bucket 分けはしない）。
 * variant・エイリアスと intelligence の無いモデルは外す。未知のプロバイダは使い方の誤り。
 */
export async function runCompare(options: CompareOptions, io: CliIO): Promise<void> {
  const providers = options.providers ?? [...DEFAULT_PROVIDERS];
  const unknown = unknownProviders(providers);
  if (unknown.length > 0) {
    throw new UsageError(`不明なプロバイダです: ${unknown.join(', ')}（使える値: ${DEFAULT_PROVIDERS.join(', ')}）`);
  }

  // 転送量を減らすために API 側でも絞り、手元のスコープ判定（selectPareto）を安全網にする。
  const { models } = await fetchModels({
    fetch: io.fetch,
    modelAuthors: providers,
    minIntelligenceIndex: options.minIndex,
  });
  const rows = selectPareto(normalizeModels(models), {
    priceField: options.priceField,
    providers,
    minIntelligence: options.minIndex,
  });
  const domains = options.domains === undefined ? [] : resolveDomains(options.domains, availableDomains(rows));

  if (options.json) {
    io.stdout(
      toJson(
        rows.map((m) => ({
          id: m.id,
          name: m.name,
          index: m.intelligenceIndex,
          price: priceOf(m, options.priceField),
          ...(options.domains === undefined
            ? {}
            : { domains: Object.fromEntries(domains.map((k) => [k, m.domainIndexes?.[k] ?? null])) }),
        })),
      ),
    );
    return;
  }

  const header = ['id', 'name', 'index', 'price', ...domains.map(domainLabel)];
  const body = rows.map((m) => [
    m.id,
    m.name,
    formatIndex(m.intelligenceIndex as number),
    formatPrice(priceOf(m, options.priceField) as number),
    ...domains.map((k) => {
      const v = m.domainIndexes?.[k];
      return v === undefined ? '' : formatIndex(v);
    }),
  ]);
  io.stdout(`${alignTable(header, body)}\n\n${ATTRIBUTION}`);
}
