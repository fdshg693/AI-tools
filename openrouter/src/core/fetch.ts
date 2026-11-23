import type { ApiModel, ApiModelsResponse } from './types';

export const MODELS_URL = 'https://openrouter.ai/api/v1/models';
export const DEFAULT_SORT = 'most-popular';
export const NEWEST_SORT = 'newest';
export const MAX_LIMIT = 1000;

/** core は Node の型も DOM の型も使わないので、使う範囲だけの fetch の型を持つ。 */
export type FetchResponseLike = {
  ok: boolean;
  status: number;
  statusText: string;
  json(): Promise<unknown>;
};
export type FetchLike = (
  url: string,
  init?: { signal?: unknown; headers?: Record<string, string> },
) => Promise<FetchResponseLike>;

export type ModelsQuery = {
  sort?: string;
  limit?: number;
  offset?: number;
  /** 作成組織で絞る（`model_authors`）。配列ならカンマで連結する。 */
  modelAuthors?: string | readonly string[];
  minIntelligenceIndex?: number;
};

export function buildModelsUrl(query: ModelsQuery = {}, baseUrl: string = MODELS_URL): string {
  const params: string[] = [];
  const add = (key: string, value: string | number) =>
    params.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  if (query.sort) add('sort', query.sort);
  if (query.limit !== undefined) add('limit', query.limit);
  if (query.offset) add('offset', query.offset);
  const authors = typeof query.modelAuthors === 'string' ? query.modelAuthors : query.modelAuthors?.join(',');
  if (authors) add('model_authors', authors);
  if (query.minIntelligenceIndex !== undefined) add('min_intelligence_index', query.minIntelligenceIndex);
  return params.length ? `${baseUrl}?${params.join('&')}` : baseUrl;
}

export class OpenRouterFetchError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = 'OpenRouterFetchError';
  }
}

export type FetchModelsOptions = ModelsQuery & {
  /** 差し替え用。省略するとグローバルの fetch。 */
  fetch?: FetchLike;
  signal?: unknown;
  baseUrl?: string;
  /** ページ送りの上限（無限ループ防止）。 */
  maxPages?: number;
};

export type FetchModelsResult = {
  models: ApiModel[];
  /** API の `total_count`。無ければ取れた件数。 */
  totalCount: number;
};

function defaultFetch(): FetchLike {
  const f = (globalThis as { fetch?: FetchLike }).fetch;
  if (!f) throw new OpenRouterFetchError('global fetch is not available; pass options.fetch');
  return f;
}

/**
 * モデル一覧を取得する。既定は `sort=most-popular&limit=1000` の 1 回で、
 * `links.next` があるか `total_count` が取れた件数より多いときだけ `offset` を進めて続きを取る。
 * 返す配列の順序は API の順序のまま（人気順位は配列の位置＋1）。非 2xx・`data: null` は例外。
 */
export async function fetchModels(options: FetchModelsOptions = {}): Promise<FetchModelsResult> {
  const doFetch = options.fetch ?? defaultFetch();
  const limit = options.limit ?? MAX_LIMIT;
  const sort = options.sort ?? DEFAULT_SORT;
  const maxPages = options.maxPages ?? 10;
  const models: ApiModel[] = [];
  let offset = options.offset ?? 0;
  let totalCount: number | undefined;

  for (let page = 0; page < maxPages; page++) {
    const url = buildModelsUrl({ ...options, sort, limit, offset }, options.baseUrl);
    const response = await doFetch(url, { signal: options.signal, headers: { accept: 'application/json' } });
    if (!response.ok) {
      throw new OpenRouterFetchError(
        `OpenRouter models request failed: ${response.status} ${response.statusText}`,
        response.status,
      );
    }
    const body = (await response.json()) as ApiModelsResponse;
    if (!body || !Array.isArray(body.data)) {
      throw new OpenRouterFetchError('OpenRouter models response has no data array (invalid sort?)');
    }
    models.push(...body.data);
    if (typeof body.total_count === 'number') totalCount = body.total_count;

    const hasNextLink = Boolean(body.links?.next);
    const moreByCount = totalCount !== undefined && models.length < totalCount;
    if (body.data.length === 0 || (!hasNextLink && !moreByCount)) break;
    offset += body.data.length;
  }

  return { models, totalCount: totalCount ?? models.length };
}
