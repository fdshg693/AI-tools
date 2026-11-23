import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  buildModelsUrl,
  buildSnapshot,
  fetchModels,
  filterInScope,
  OpenRouterFetchError,
  type ApiModelsResponse,
  type FetchLike,
} from '../src/core';

// Step1（2026-11-23）の実レスポンスから抜き出した 7 件（人気順のまま）。
const fixture = JSON.parse(
  readFileSync(new URL('./fixtures/models-sample.json', import.meta.url), 'utf8'),
) as Required<ApiModelsResponse>;
const apiModels = fixture.data ?? [];

test('buildModelsUrl', () => {
  assert.equal(
    buildModelsUrl({ sort: 'most-popular', limit: 1000 }),
    'https://openrouter.ai/api/v1/models?sort=most-popular&limit=1000',
  );
  assert.equal(
    buildModelsUrl({ modelAuthors: ['openai', 'z-ai'], minIntelligenceIndex: 50 }),
    'https://openrouter.ai/api/v1/models?model_authors=openai%2Cz-ai&min_intelligence_index=50',
  );
  assert.equal(buildModelsUrl({ modelAuthors: '', offset: 0 }), 'https://openrouter.ai/api/v1/models');
});

test('normalize: fixture covers plain, overrides, :free, :batch, ~alias, router, no-index', () => {
  const snapshot = buildSnapshot(apiModels, { fetchedAt: new Date('2026-11-23T00:00:00Z'), totalCount: 477 });
  assert.equal(snapshot.schemaVersion, 1);
  assert.equal(snapshot.fetchedAt, '2026-11-23T00:00:00.000Z');
  assert.equal(snapshot.totalCount, 477);
  const byId = new Map(snapshot.models.map((m) => [m.id, m]));

  const noIndex = byId.get('tencent/hy4-flash');
  assert.equal(noIndex?.popularityRank, 1);
  assert.equal(noIndex?.intelligenceIndex, null);
  assert.equal(noIndex?.domainIndexes, undefined);

  const withOverrides = byId.get('deepseek/deepseek-v4.1-flash-1017');
  assert.equal(withOverrides?.author, 'deepseek');
  assert.equal(withOverrides?.intelligenceIndex, 32.6);
  // ベース 0.15 $/M、時間帯 overrides の最大 0.3 $/M
  assert.ok(Math.abs((withOverrides?.promptPerM ?? 0) - 0.3) < 1e-9);
  assert.ok(Math.abs((withOverrides?.completionPerM ?? 0) - 1.2) < 1e-9);
  assert.equal(withOverrides?.domainIndexes?.engineering_index, 37.6);
  assert.equal('coding_index' in (withOverrides?.domainIndexes ?? {}), false);
  assert.equal('intelligence_index' in (withOverrides?.domainIndexes ?? {}), false);
  assert.equal(withOverrides?.isVariant, false);

  const free = byId.get('nvidia/nemotron-3-ultra-550b-a55b:free');
  assert.equal(free?.isVariant, true);
  assert.equal(free?.promptPerM, 0);

  assert.equal(byId.get('openai/gpt-6-luna:batch')?.isVariant, true);

  const alias = byId.get('~anthropic/claude-fable-latest');
  assert.equal(alias?.isVariant, true);
  assert.equal(alias?.author, 'anthropic');

  const router = byId.get('nvidia/switchyard');
  assert.equal(router?.isRouter, true);
  assert.equal(router?.promptPerM, null);
  assert.equal(router?.completionPerM, null);

  for (const m of snapshot.models) assert.equal(typeof m.contextLength, 'number');
});

test('default scope on the fixture keeps only non-variant models with intelligence', () => {
  const snapshot = buildSnapshot(apiModels, { fetchedAt: '2026-11-23T00:00:00Z' });
  assert.deepEqual(
    filterInScope(snapshot.models).map((m) => m.id),
    ['deepseek/deepseek-v4.1-flash-1017', 'z-ai/glm-5.3-flash'],
  );
});

function fakeFetch(pages: ApiModelsResponse[], calls: string[]): FetchLike {
  return async (url) => {
    calls.push(url);
    const body = pages.shift();
    return { ok: true, status: 200, statusText: 'OK', json: async () => body };
  };
}

test('fetchModels: one request when links.next is null', async () => {
  const calls: string[] = [];
  const result = await fetchModels({ fetch: fakeFetch([fixture], calls) });
  assert.deepEqual(calls, ['https://openrouter.ai/api/v1/models?sort=most-popular&limit=1000']);
  assert.equal(result.models.length, apiModels.length);
  assert.equal(result.totalCount, apiModels.length);
});

test('fetchModels: follows offset while total_count exceeds what we have', async () => {
  const calls: string[] = [];
  const [a, b, c] = apiModels;
  const pages: ApiModelsResponse[] = [
    { data: [a!, b!], total_count: 3, links: { next: 'https://openrouter.ai/api/v1/models?offset=2' } },
    { data: [c!], total_count: 3, links: { next: null } },
  ];
  const result = await fetchModels({ fetch: fakeFetch(pages, calls), limit: 2 });
  assert.deepEqual(calls, [
    'https://openrouter.ai/api/v1/models?sort=most-popular&limit=2',
    'https://openrouter.ai/api/v1/models?sort=most-popular&limit=2&offset=2',
  ]);
  assert.deepEqual(
    result.models.map((m) => m.id),
    [a!.id, b!.id, c!.id],
  );
  assert.equal(result.totalCount, 3);
});

test('fetchModels: non-2xx and data:null throw', async () => {
  const notOk: FetchLike = async () => ({ ok: false, status: 503, statusText: 'Unavailable', json: async () => ({}) });
  await assert.rejects(fetchModels({ fetch: notOk }), (e: unknown) => e instanceof OpenRouterFetchError && e.status === 503);
  await assert.rejects(fetchModels({ fetch: fakeFetch([{ data: null }], []) }), OpenRouterFetchError);
});
