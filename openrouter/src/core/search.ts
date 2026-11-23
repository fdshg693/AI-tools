/** 作成組織の抽出と、ID の部分一致検索。API の生モデルにもスナップショットにも使える。 */

/** モデル ID の先頭（`/` より前）。先頭の `~`（エイリアス）は除く。 */
export function authorFromModelId(modelId: string): string {
  return modelId.replace(/^~+/, '').split('/', 1)[0] ?? '';
}

/** 作成組織をユニークにしてソートして返す。 */
export function uniqueAuthors(models: readonly { id: string }[]): string[] {
  const authors = new Set<string>();
  for (const model of models) {
    if (model.id) authors.add(authorFromModelId(model.id));
  }
  return [...authors].sort();
}

/** ID の部分一致（大文字小文字を区別しない）。空の検索語なら全件。 */
export function filterById<T extends { id: string }>(models: readonly T[], query: string): T[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...models];
  return models.filter((model) => String(model.id ?? '').toLowerCase().includes(needle));
}

/** ID か名前の部分一致（大文字小文字を区別しない）。空の検索語なら全件。サイトの検索欄で使う。 */
export function filterByText<T extends { id: string; name?: string }>(models: readonly T[], query: string): T[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...models];
  return models.filter(
    (model) =>
      String(model.id ?? '').toLowerCase().includes(needle) || String(model.name ?? '').toLowerCase().includes(needle),
  );
}

function createdOf(model: { created?: unknown }): number {
  const n = typeof model.created === 'number' ? model.created : Number(model.created);
  return Number.isFinite(n) && model.created !== null && model.created !== undefined && model.created !== ''
    ? n
    : Number.NEGATIVE_INFINITY;
}

/** `created`（OpenRouter への追加日時）が新しい順。無いものは末尾。安定ソート。 */
export function sortByNewest<T extends { created?: unknown }>(models: readonly T[]): T[] {
  return [...models].sort((a, b) => {
    const ca = createdOf(a);
    const cb = createdOf(b);
    if (ca === cb) return 0;
    return ca < cb ? 1 : -1;
  });
}

/** ID が部分一致したモデルを新しい順に並べ、先頭 `limit` 件を返す。 */
export function applyIdSearch<T extends { id: string; created?: unknown }>(
  models: readonly T[],
  query: string,
  limit: number,
): T[] {
  return sortByNewest(filterById(models, query)).slice(0, limit);
}
