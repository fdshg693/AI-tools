import { filterParetoFrontier } from './pareto';
import { priceOf } from './pricing';
import type { PriceField, SnapshotModel } from './types';

/** サイトの bucket 幅の既定値。 */
export const DEFAULT_BUCKET_STEP = 3;

/** `value` が入る bucket の [下端, 上端)。上端ちょうどの値は次の bucket に入る。 */
export function bucketBounds(value: number, minimum: number, step: number): [number, number] {
  const stepsAboveMinimum = Math.floor((value - minimum) / step);
  const low = minimum + stepsAboveMinimum * step;
  return [low, low + step];
}

export type Bucket<T> = { low: number; high: number; items: T[] };

/** 指標で bucket 分けする。`minimum` 未満は捨てる。Map の順序は最初に現れた順。 */
export function groupByBucket<T>(
  items: readonly T[],
  metricOf: (item: T) => number,
  minimum: number,
  step: number,
): Map<string, Bucket<T>> {
  if (!(step > 0)) throw new RangeError('bucket step must be > 0');
  const buckets = new Map<string, Bucket<T>>();
  for (const item of items) {
    const metric = metricOf(item);
    if (metric < minimum) continue;
    const [low, high] = bucketBounds(metric, minimum, step);
    const key = `${low},${high}`;
    let bucket = buckets.get(key);
    if (!bucket) {
      bucket = { low, high, items: [] };
      buckets.set(key, bucket);
    }
    bucket.items.push(item);
  }
  return buckets;
}

export type AxisRow = {
  id: string;
  name: string;
  author: string;
  intelligenceIndex: number;
  pricePerM: number;
};

export type AxisBucket = { low: number; high: number; rows: AxisRow[] };

export type AxisViewOptions = {
  priceField: PriceField;
  minimum: number;
  step?: number;
  /** true なら bucket 内で Pareto フロンティアだけを残す。 */
  paretoOnly?: boolean;
};

/**
 * 1 つの価格軸の表示用データ（旧 `_rank.js` の `buildAxisView`）。
 * 価格か intelligence が無いモデルは外し、bucket 内は価格の安い順、bucket は下端の昇順。空の bucket は出さない。
 * プロバイダ・variant の絞り込みは呼び出し側で先に済ませる。
 */
export function buildAxisView(models: readonly SnapshotModel[], options: AxisViewOptions): AxisBucket[] {
  const { priceField, minimum, step = DEFAULT_BUCKET_STEP, paretoOnly = false } = options;
  const rows: AxisRow[] = [];
  for (const m of models) {
    const price = priceOf(m, priceField);
    if (price === null || m.intelligenceIndex === null) continue;
    rows.push({ id: m.id, name: m.name, author: m.author, intelligenceIndex: m.intelligenceIndex, pricePerM: price });
  }
  const buckets = groupByBucket(rows, (r) => r.intelligenceIndex, minimum, step);
  const view: AxisBucket[] = [];
  for (const bucket of buckets.values()) {
    const items = paretoOnly
      ? filterParetoFrontier(bucket.items, (r) => r.pricePerM, (r) => r.intelligenceIndex)
      : [...bucket.items];
    items.sort((a, b) => a.pricePerM - b.pricePerM);
    if (items.length > 0) view.push({ low: bucket.low, high: bucket.high, rows: items });
  }
  view.sort((a, b) => a.low - b.low);
  return view;
}
