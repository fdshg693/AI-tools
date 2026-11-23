import { applyIdSearch, fetchModels, MAX_LIMIT, NEWEST_SORT, type ApiModel } from '../../core';
import { alignTable, toJson } from '../format';
import type { CliIO } from '../io';

export const DEFAULT_LIST_LIMIT = 100;
export const MIN_LIST_LIMIT = 1;

export type ListOptions = {
  provider?: string;
  id?: string;
  limit: number;
  json: boolean;
};

function record(model: ApiModel) {
  return {
    id: model.id,
    name: typeof model.name === 'string' && model.name ? model.name : model.id,
    context_length: model.context_length ?? null,
  };
}

/**
 * 人気順の一覧。`--id` があるときはカタログ全件（新しい順）から ID の部分一致で探し、先頭 `limit` 件を出す。
 * 未知の `--provider` は API が空配列を返すので、空表で正常終了する。
 */
export async function runList(options: ListOptions, io: CliIO): Promise<void> {
  const provider = options.provider?.trim() || undefined;
  const query = options.id?.trim() ?? '';
  let models: ApiModel[];
  if (query) {
    const result = await fetchModels({ fetch: io.fetch, sort: NEWEST_SORT, limit: MAX_LIMIT, modelAuthors: provider });
    models = applyIdSearch(result.models, query, options.limit);
  } else {
    // 一覧は先頭 limit 件だけが要るので、続きのページは取らない。
    const result = await fetchModels({ fetch: io.fetch, limit: options.limit, modelAuthors: provider, maxPages: 1 });
    models = result.models.slice(0, options.limit);
  }
  const records = models.map(record);
  if (options.json) {
    io.stdout(toJson(records));
    return;
  }
  io.stdout(
    alignTable(
      ['id', 'name', 'context_length'],
      records.map((r) => [r.id, r.name, r.context_length === null ? '' : String(r.context_length)]),
    ),
  );
}
