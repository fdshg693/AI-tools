import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isRouterPricing, perMillionTokens, worstCasePricePerMillion, worstCasePricePerToken } from '../src/core';

test('no overrides returns base value', () => {
  const model = { pricing: { prompt: '0.000002', completion: '0.00001' } };
  assert.equal(worstCasePricePerToken(model, 'prompt'), 0.000002);
  assert.equal(worstCasePricePerToken(model, 'completion'), 0.00001);
});

test('overrides present returns max of base and overrides', () => {
  const model = {
    pricing: {
      prompt: '0.000002',
      completion: '0.00001',
      overrides: [{ min_prompt_tokens: 272000, prompt: '0.000004', completion: '0.000015' }],
    },
  };
  assert.equal(worstCasePricePerToken(model, 'prompt'), 0.000004);
  assert.equal(worstCasePricePerToken(model, 'completion'), 0.000015);
});

test('override element missing the field is skipped', () => {
  const model = {
    pricing: {
      prompt: '0.00000125',
      completion: '0.00001',
      overrides: [{ min_prompt_tokens: 200000, prompt: '0.0000025', input_cache_read: '0.00000025' }],
    },
  };
  assert.equal(worstCasePricePerToken(model, 'completion'), 0.00001);
  assert.equal(worstCasePricePerToken(model, 'prompt'), 0.0000025);
});

test('base value wins when higher than overrides', () => {
  const model = { pricing: { prompt: '0.00001', completion: '0.00001', overrides: [{ prompt: '0.000004' }] } };
  assert.equal(worstCasePricePerToken(model, 'prompt'), 0.00001);
});

test('per million conversion', () => {
  assert.equal(perMillionTokens(0.000002), 2);
});

// 旧実装は float("-1") をそのまま負の価格として通していた。
test('router -1 price becomes null and is detected as router', () => {
  const model = { pricing: { prompt: '-1', completion: '-1' } };
  assert.equal(worstCasePricePerToken(model, 'prompt'), null);
  assert.equal(worstCasePricePerMillion(model, 'completion'), null);
  assert.equal(isRouterPricing(model), true);
  assert.equal(isRouterPricing({ pricing: { prompt: '0', completion: '0' } }), false);
});

test('unparseable base price becomes null; free (0) stays 0', () => {
  assert.equal(worstCasePricePerToken({ pricing: { prompt: '', completion: 'abc' } }, 'prompt'), null);
  assert.equal(worstCasePricePerToken({ pricing: { prompt: '', completion: 'abc' } }, 'completion'), null);
  assert.equal(worstCasePricePerMillion({ pricing: { prompt: '0', completion: '0' } }, 'prompt'), 0);
});
