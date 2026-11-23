import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  DEFAULT_PROVIDERS,
  filterInScope,
  parseProviderOption,
  providerLabel,
  uniqueProviders,
  unknownProviders,
} from '../src/core';
import { ids, snap } from './helpers';

test('excludes variant ids (:batch) and ~ aliases', () => {
  const models = [snap('anthropic/claude-sonnet-4.5:batch', 71.5), snap('~anthropic/claude-fable-latest', 80)];
  assert.deepEqual(filterInScope(models, { minIntelligence: 50 }), []);
  assert.equal(filterInScope(models, { minIntelligence: 50, includeVariants: true }).length, 2);
});

test('excludes models missing intelligence unless allowed', () => {
  const models = [snap('openai/gpt-5.5', null)];
  assert.deepEqual(filterInScope(models, { minIntelligence: 50 }), []);
  assert.deepEqual(ids(filterInScope(models, { minIntelligence: 50, allowMissingIntelligence: true })), [
    'openai/gpt-5.5',
  ]);
});

test('keeps model at or above the floor, drops below', () => {
  const models = [snap('openai/at-floor', 50), snap('deepseek/deepseek-v4-pro', 49.9), snap('x/high', 71.5)];
  assert.deepEqual(ids(filterInScope(models, { minIntelligence: 50 })), ['openai/at-floor', 'x/high']);
});

test('no minimum means no floor', () => {
  assert.equal(filterInScope([snap('a/b', 1)]).length, 1);
});

test('providers filter by author', () => {
  const models = [snap('openai/a', 60), snap('google/b', 60), snap('~openai/latest', 60)];
  assert.deepEqual(ids(filterInScope(models, { providers: ['openai'] })), ['openai/a']);
  assert.deepEqual(filterInScope(models, { providers: [] }), []);
});

test('parseProviderOption splits and strips', () => {
  assert.deepEqual(parseProviderOption('openai, anthropic'), ['openai', 'anthropic']);
  assert.equal(parseProviderOption('  '), undefined);
  assert.equal(parseProviderOption(undefined), undefined);
});

test('unknownProviders preserves order and dedupes', () => {
  assert.deepEqual(unknownProviders(['openai', 'alibaba', 'openai', 'mistral', 'mistral']), ['alibaba', 'mistral']);
});

test('qwen is a default provider; 9 providers in total', () => {
  assert.ok(DEFAULT_PROVIDERS.includes('qwen'));
  assert.deepEqual(unknownProviders(['qwen']), []);
  assert.equal(DEFAULT_PROVIDERS.length, 9);
});

test('provider labels and unique providers', () => {
  assert.equal(providerLabel('x-ai'), 'xAI');
  assert.equal(providerLabel('mistralai'), 'mistralai');
  assert.deepEqual(uniqueProviders([snap('z/a', 1), snap('a/b', 1), snap('z/c', 1)]), ['a', 'z']);
});
