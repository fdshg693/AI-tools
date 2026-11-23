import type { ApiModel, PriceField, SnapshotModel } from './types';

export const TOKENS_PER_MILLION = 1_000_000;

function toFiniteNumber(value: unknown): number | null {
  if (typeof value !== 'string' && typeof value !== 'number') return null;
  if (typeof value === 'string' && value.trim() === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/**
 * `pricing` のベース値と `pricing.overrides[]` の同フィールドの最大値（$/token、安全側=最悪ケース）。
 *
 * overrides の閾値条件（`min_prompt_tokens`・`utc_days` など）は判定せず、フィールドがある要素は常に比べる。
 * ベース値が取れない、またはどれかが負（ルーター系の `-1`）なら null。
 */
export function worstCasePricePerToken(model: Pick<ApiModel, 'pricing'>, field: PriceField): number | null {
  const pricing = model.pricing;
  const base = toFiniteNumber(pricing?.[field]);
  if (base === null) return null;
  const values = [base];
  for (const override of pricing.overrides ?? []) {
    if (override && field in override) {
      const value = toFiniteNumber(override[field]);
      if (value !== null) values.push(value);
    }
  }
  if (values.some((v) => v < 0)) return null;
  return Math.max(...values);
}

/** $/token を $/M tokens に変換する。 */
export function perMillionTokens(pricePerToken: number): number {
  return pricePerToken * TOKENS_PER_MILLION;
}

export function worstCasePricePerMillion(model: Pick<ApiModel, 'pricing'>, field: PriceField): number | null {
  const perToken = worstCasePricePerToken(model, field);
  return perToken === null ? null : perMillionTokens(perToken);
}

/** 価格のベース値が負（`-1`）のルーター系か。 */
export function isRouterPricing(model: Pick<ApiModel, 'pricing'>): boolean {
  const prompt = toFiniteNumber(model.pricing?.prompt);
  const completion = toFiniteNumber(model.pricing?.completion);
  return (prompt !== null && prompt < 0) || (completion !== null && completion < 0);
}

/** スナップショット 1 件から指定した軸の価格（$/M）を取り出す。 */
export function priceOf(model: Pick<SnapshotModel, 'promptPerM' | 'completionPerM'>, field: PriceField): number | null {
  return field === 'prompt' ? model.promptPerM : model.completionPerM;
}
