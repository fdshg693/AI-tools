import { isRouterPricing, worstCasePricePerMillion } from './pricing';
import { authorFromModelId } from './search';
import type { ApiModel, Snapshot, SnapshotModel } from './types';

export const SCHEMA_VERSION = 1 as const;

/** `:free`・`:batch` などの variant、または `~` 始まりの「最新版を指すエイリアス」か。 */
export function isVariantId(modelId: string): boolean {
  return modelId.includes(':') || modelId.startsWith('~');
}

function finiteOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/**
 * API の 1 件をスナップショット 1 件に変換する。API 仕様の変化はここ 1 か所で吸収する。
 * @param index API の配列での位置（0 始まり）。人気順で取ったときの順位になる。
 */
export function normalizeModel(model: ApiModel, index: number): SnapshotModel {
  const aa = model.benchmarks?.artificial_analysis ?? null;
  const domainIndexes: Record<string, number> = {};
  if (aa) {
    for (const [key, value] of Object.entries(aa)) {
      if (key === 'intelligence_index') continue;
      const n = finiteOrNull(value);
      if (n !== null) domainIndexes[key] = n;
    }
  }
  const normalized: SnapshotModel = {
    id: model.id,
    name: typeof model.name === 'string' && model.name ? model.name : model.id,
    author: authorFromModelId(model.id),
    created: finiteOrNull(model.created) ?? 0,
    contextLength: finiteOrNull(model.context_length),
    promptPerM: worstCasePricePerMillion(model, 'prompt'),
    completionPerM: worstCasePricePerMillion(model, 'completion'),
    intelligenceIndex: finiteOrNull(aa?.intelligence_index),
    popularityRank: index + 1,
    isVariant: isVariantId(model.id),
    isRouter: isRouterPricing(model),
  };
  if (Object.keys(domainIndexes).length > 0) normalized.domainIndexes = domainIndexes;
  return normalized;
}

export function normalizeModels(models: readonly ApiModel[]): SnapshotModel[] {
  return models.map((model, index) => normalizeModel(model, index));
}

/** 人気順で取った API の配列からスナップショットを作る。 */
export function buildSnapshot(
  models: readonly ApiModel[],
  options: { fetchedAt: Date | string; totalCount?: number },
): Snapshot {
  const fetchedAt = typeof options.fetchedAt === 'string' ? options.fetchedAt : options.fetchedAt.toISOString();
  return {
    schemaVersion: SCHEMA_VERSION,
    fetchedAt,
    totalCount: options.totalCount ?? models.length,
    models: normalizeModels(models),
  };
}
