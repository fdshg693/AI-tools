/** OpenRouter Models API（GET /api/v1/models）のレスポンスのうち、使う部分だけの型。 */

export type ApiPriceOverride = {
  prompt?: string;
  completion?: string;
  [key: string]: unknown;
};

export type ApiPricing = {
  prompt: string;
  completion: string;
  overrides?: ApiPriceOverride[];
  [key: string]: unknown;
};

/** `benchmarks.artificial_analysis`。値の無い指標は null（coding_index・agentic_index は全件 null）。 */
export type ApiArtificialAnalysis = Record<string, number | null>;

export type ApiModel = {
  id: string;
  name?: string;
  created?: number;
  context_length?: number | null;
  pricing: ApiPricing;
  benchmarks?: { artificial_analysis?: ApiArtificialAnalysis | null; [key: string]: unknown } | null;
  /** `~` 始まりのエイリアスだけが持つ、実体モデルへの参照。 */
  alias_target?: { name: string; slug: string } | null;
  [key: string]: unknown;
};

export type ApiModelsResponse = {
  data: ApiModel[] | null;
  total_count?: number;
  links?: { next?: string | null };
};

/** スナップショット 1 件。CLI・サイト・更新 Lambda で共通の正規化済みモデル。 */
export type SnapshotModel = {
  id: string;
  name: string;
  /** 作成組織（ID の先頭の `~` を除いた `/` より前）。 */
  author: string;
  /** OpenRouter への追加日時（Unix 秒）。不明なら 0。 */
  created: number;
  contextLength: number | null;
  /** $/M tokens。ベース値と overrides の最大値。負の値（ルーター系の `-1`）や不正値は null。 */
  promptPerM: number | null;
  completionPerM: number | null;
  intelligenceIndex: number | null;
  /**
   * intelligence 以外の Artificial Analysis の領域別指数（`engineering_index` など、API のキー名のまま）。
   * 値のあるものだけ。1 つも無ければ省く。
   */
  domainIndexes?: Record<string, number>;
  /** 人気順（`sort=most-popular` の配列の位置＋1）。 */
  popularityRank: number;
  /** `:free`・`:batch` などの variant か、`~` 始まりのエイリアス。 */
  isVariant: boolean;
  /** 価格が `-1` のルーター系（`openrouter/auto` など）。 */
  isRouter: boolean;
};

export type Snapshot = {
  schemaVersion: 1;
  fetchedAt: string;
  totalCount: number;
  models: SnapshotModel[];
};

export type PriceField = 'prompt' | 'completion';
