import type { SnapshotModel } from '../src/core';

/** テスト用のスナップショット 1 件。価格は $/M で渡す。 */
export function snap(
  id: string,
  intelligenceIndex: number | null,
  prompt: number | null = 1,
  completion: number | null = prompt,
  extra: Partial<SnapshotModel> = {},
): SnapshotModel {
  return {
    id,
    name: id,
    author: id.replace(/^~/, '').split('/')[0] ?? '',
    created: 0,
    contextLength: null,
    promptPerM: prompt,
    completionPerM: completion,
    intelligenceIndex,
    popularityRank: 1,
    isVariant: id.includes(':') || id.startsWith('~'),
    isRouter: false,
    ...extra,
  };
}

export const ids = (models: readonly { id: string }[]) => models.map((m) => m.id);
