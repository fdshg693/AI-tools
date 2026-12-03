import type { SnapshotModel } from './types';

/** 既定で比較する 9 系統（作成組織の slug）。 */
export const DEFAULT_PROVIDERS = [
  'openai',
  'anthropic',
  'google',
  'qwen',
  'z-ai',
  'minimax',
  'x-ai',
  'moonshotai',
  'deepseek',
] as const;

export const PROVIDER_LABELS: Readonly<Record<string, string>> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  google: 'Google',
  qwen: 'Qwen',
  'z-ai': 'Z.ai',
  minimax: 'MiniMax',
  'x-ai': 'xAI',
  moonshotai: 'Moonshot AI',
  deepseek: 'DeepSeek',
};

/** CLI の比較（compare）の既定の下限（旧 model-select の既定）。 */
export const DEFAULT_MIN_INTELLIGENCE = 20;

export function providerLabel(slug: string): string {
  return PROVIDER_LABELS[slug] ?? slug;
}

export type ScopeOptions = {
  /** これ未満の intelligence は外す（境界値は含む）。省略すると下限なし。 */
  minIntelligence?: number;
  /** 作成組織で絞る。省略（undefined）なら絞らない。 */
  providers?: readonly string[];
  /** variant と `~` エイリアスも含める。既定は除外。 */
  includeVariants?: boolean;
  /** intelligence を持たないモデルも含める。既定は除外。 */
  allowMissingIntelligence?: boolean;
};

/**
 * 比較対象のスコープ判定。既定では variant・エイリアスを外し、intelligence を必須にする。
 * 価格の有無はここでは見ない（Pareto・bucket 側で null 価格を外す）。
 */
export function inScope(model: SnapshotModel, options: ScopeOptions = {}): boolean {
  if (!options.includeVariants && model.isVariant) return false;
  if (model.intelligenceIndex === null) {
    if (!options.allowMissingIntelligence) return false;
  } else if (options.minIntelligence !== undefined && model.intelligenceIndex < options.minIntelligence) {
    return false;
  }
  if (options.providers !== undefined && !options.providers.includes(model.author)) return false;
  return true;
}

export function filterInScope(models: readonly SnapshotModel[], options: ScopeOptions = {}): SnapshotModel[] {
  return models.filter((model) => inScope(model, options));
}

/** カンマ区切りのプロバイダ指定を配列にする。空なら undefined（絞らない）。 */
export function parseProviderOption(value: string | undefined | null): string[] | undefined {
  if (value === undefined || value === null) return undefined;
  const parts = value
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean);
  return parts.length ? parts : undefined;
}

/** `allowed` に無いプロバイダを、重複を除いて指定順に返す。 */
export function unknownProviders(
  providers: readonly string[],
  allowed: readonly string[] = DEFAULT_PROVIDERS,
): string[] {
  const allowedSet = new Set(allowed);
  const seen = new Set<string>();
  const unknown: string[] = [];
  for (const provider of providers) {
    if (!allowedSet.has(provider) && !seen.has(provider)) {
      seen.add(provider);
      unknown.push(provider);
    }
  }
  return unknown;
}

/** スナップショットに出てくる作成組織を、重複を除いてソートして返す。 */
export function uniqueProviders(models: readonly Pick<SnapshotModel, 'author'>[]): string[] {
  return [...new Set(models.map((m) => m.author).filter(Boolean))].sort();
}
