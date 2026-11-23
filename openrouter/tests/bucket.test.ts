import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bucketBounds, buildAxisView, groupByBucket } from '../src/core';
import { snap } from './helpers';

// 旧 _boot.js.jinja に残っていた Python テスト（test_rank_dominance.py）の代表例。
test('bucket bounds: upper edge belongs to the next bucket', () => {
  assert.deepEqual(bucketBounds(65, 65, 3), [65, 68]);
  assert.deepEqual(bucketBounds(68, 65, 3), [68, 71]);
  assert.deepEqual(bucketBounds(67.9, 65, 3), [65, 68]);
});

test('values below minimum are excluded', () => {
  const buckets = groupByBucket([64.9, 65, 70], (v) => v, 65, 3);
  assert.deepEqual(
    [...buckets.values()].map((b) => [b.low, b.high, b.items]),
    [
      [65, 68, [65]],
      [68, 71, [70]],
    ],
  );
});

test('rejects non-positive step', () => {
  assert.throws(() => groupByBucket([1], (v) => v, 0, 0), RangeError);
});

const models = [
  snap('openai/a', 66, 1.0, 10),
  snap('openai/b', 67, 2.0, 5),
  snap('openai/c', 66, 3.0, 20), // prompt 軸では a に支配される
  snap('openai/d', 72, 0.5, 1),
  snap('openai/low', 60, 0.1, 0.1),
  snap('openrouter/auto', 80, null, null),
];

test('axis view: buckets sorted by low, rows by price, nulls and below-minimum dropped', () => {
  const view = buildAxisView(models, { priceField: 'prompt', minimum: 65, step: 3 });
  assert.deepEqual(
    view.map((b) => [b.low, b.high, b.rows.map((r) => r.id)]),
    [
      [65, 68, ['openai/a', 'openai/b', 'openai/c']],
      [71, 74, ['openai/d']],
    ],
  );
  assert.equal(view[0]?.rows[1]?.pricePerM, 2.0);
});

test('axis view pareto-only keeps the frontier inside each bucket', () => {
  const prompt = buildAxisView(models, { priceField: 'prompt', minimum: 65, step: 3, paretoOnly: true });
  assert.deepEqual(prompt[0]?.rows.map((r) => r.id), ['openai/a', 'openai/b']);
  const completion = buildAxisView(models, { priceField: 'completion', minimum: 65, step: 3, paretoOnly: true });
  assert.deepEqual(completion[0]?.rows.map((r) => r.id), ['openai/b']);
});
