import assert from 'node:assert/strict';
import { test } from 'node:test';
import { filterParetoFrontier, priceOf, selectPareto } from '../src/core';
import { ids, snap } from './helpers';

const byPrompt = (m: ReturnType<typeof snap>) => m.promptPerM as number;
const byIndex = (m: ReturnType<typeof snap>) => m.intelligenceIndex as number;

test('drops dominated models', () => {
  const frontier = filterParetoFrontier(
    [snap('openai/a', 50, 1.0), snap('openai/b', 60, 1.5), snap('openai/c', 55, 3.0), snap('openai/d', 70, 3.0)],
    byPrompt,
    byIndex,
  );
  assert.deepEqual(new Set(ids(frontier)), new Set(['openai/a', 'openai/b', 'openai/d']));
});

test('equal price and index both remain', () => {
  const frontier = filterParetoFrontier([snap('openai/a', 50, 1.0), snap('anthropic/b', 50, 1.0)], byPrompt, byIndex);
  assert.deepEqual(new Set(ids(frontier)), new Set(['openai/a', 'anthropic/b']));
});

test('selectPareto filters, frontiers and sorts by price', () => {
  const models = [
    snap('openai/cheap', 50, 1.0),
    snap('openai/mid', 60, 2.0),
    snap('google/other', 80, 0.5),
    snap('openai/dominated', 55, 3.0),
    snap('openai/low', 40, 0.1),
  ];
  const rows = selectPareto(models, {
    providers: ['openai'],
    minIntelligence: 50,
    priceField: 'prompt',
  });
  assert.deepEqual(ids(rows), ['openai/cheap', 'openai/mid']);
  const prices = rows.map((m) => priceOf(m, 'prompt') as number);
  assert.deepEqual(prices, [...prices].sort((a, b) => a - b));
});

test('selectPareto on the completion axis', () => {
  const models = [snap('openai/a', 50, 9.0, 1.0), snap('openai/b', 70, 1.0, 2.0), snap('openai/c', 55, 2.0, 3.0)];
  assert.deepEqual(ids(selectPareto(models, { minIntelligence: 50, priceField: 'completion' })), ['openai/a', 'openai/b']);
});

test('selectPareto ignores null prices (routers) and variants', () => {
  const models = [
    snap('openrouter/auto', 99, null, null, { isRouter: true }),
    snap('openai/x:free', 90, 0),
    snap('openai/real', 60, 2.0),
  ];
  assert.deepEqual(ids(selectPareto(models, { priceField: 'prompt' })), ['openai/real']);
});

test('ties on price are ordered by id', () => {
  const rows = selectPareto([snap('b/x', 50, 1), snap('a/x', 50, 1)], { priceField: 'prompt' });
  assert.deepEqual(ids(rows), ['a/x', 'b/x']);
});
