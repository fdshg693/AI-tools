import { priceOf } from './pricing';
import { filterInScope, type ScopeOptions } from './scope';
import type { PriceField, SnapshotModel } from './types';

/**
 * 2 軸 Pareto 最適（価格は安いほど、指標は高いほど良い）。
 * 他の要素が「両方で劣らず、少なくとも一方で厳密に優れる」なら支配される。
 * 価格も指標も完全に同じ要素同士は互いに支配しないので両方残る（旧 `_rank.js`・`pareto.py` と同じ）。
 */
export function filterParetoFrontier<T>(
  items: readonly T[],
  priceOfItem: (item: T) => number,
  metricOf: (item: T) => number,
): T[] {
  return items.filter((candidate) => {
    const candidatePrice = priceOfItem(candidate);
    const candidateMetric = metricOf(candidate);
    return !items.some((other) => {
      if (other === candidate) return false;
      const otherPrice = priceOfItem(other);
      const otherMetric = metricOf(other);
      const notWorse = otherPrice <= candidatePrice && otherMetric >= candidateMetric;
      const strictlyBetter = otherPrice < candidatePrice || otherMetric > candidateMetric;
      return notWorse && strictlyBetter;
    });
  });
}

/** 価格と intelligence がどちらもあるモデルだけを残す（ルーター系・指標なしを外す）。 */
export function comparable(models: readonly SnapshotModel[], field: PriceField): SnapshotModel[] {
  return models.filter((m) => priceOf(m, field) !== null && m.intelligenceIndex !== null);
}

/** 価格の安い順、同値は ID 順。 */
export function sortByPrice(models: readonly SnapshotModel[], field: PriceField): SnapshotModel[] {
  return [...models].sort((a, b) => {
    const diff = (priceOf(a, field) ?? Infinity) - (priceOf(b, field) ?? Infinity);
    if (diff !== 0) return diff;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
}

/** スコープで絞り、比較できるモデルの Pareto フロンティアを価格の安い順で返す。 */
export function selectPareto(
  models: readonly SnapshotModel[],
  options: ScopeOptions & { priceField: PriceField },
): SnapshotModel[] {
  const { priceField, ...scope } = options;
  const candidates = comparable(filterInScope(models, scope), priceField);
  const frontier = filterParetoFrontier(
    candidates,
    (m) => priceOf(m, priceField) as number,
    (m) => m.intelligenceIndex as number,
  );
  return sortByPrice(frontier, priceField);
}
