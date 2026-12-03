import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyIdSearch, authorFromModelId, filterById, filterByText, sortByNewest, uniqueAuthors } from '../src/core';
import { ids } from './helpers';

test('authorFromModelId strips ~', () => {
  assert.equal(authorFromModelId('~openai/gpt-latest'), 'openai');
  assert.equal(authorFromModelId('google/gemini-2.5-pro'), 'google');
});

test('uniqueAuthors dedupes, sorts and strips ~', () => {
  const models = [
    { id: 'qwen/qwen3-coder' },
    { id: '~openai/gpt-latest' },
    { id: 'openai/gpt-5' },
    { id: 'google/gemini-2.5-pro' },
    { id: '' },
    {} as { id: string },
  ];
  assert.deepEqual(uniqueAuthors(models), ['google', 'openai', 'qwen']);
});

test('filterById is case-insensitive substring on id only', () => {
  const models = [
    { id: 'openai/gpt-5', name: 'GPT-5' },
    { id: 'google/gemini-2.5-pro', name: 'Gemini 2.5 Pro' },
    { id: 'anthropic/claude-sonnet-4.6', name: 'mentions gpt in name only' },
    { id: '~openai/gpt-latest' },
  ];
  assert.deepEqual(ids(filterById(models, 'GPT-5')), ['openai/gpt-5']);
  assert.deepEqual(ids(filterById(models, 'gpt')), ['openai/gpt-5', '~openai/gpt-latest']);
  assert.deepEqual(ids(filterById(models, 'openai/')), ['openai/gpt-5', '~openai/gpt-latest']);
});

test('filterById blank query keeps all', () => {
  const models = [{ id: 'openai/gpt-5' }, { id: 'google/gemini-2.5-pro' }];
  assert.deepEqual(filterById(models, '  '), models);
});

test('sortByNewest puts missing created last', () => {
  const models = [
    { id: 'old', created: 100 },
    { id: 'no-created' },
    { id: 'new', created: 300 },
    { id: 'mid', created: 200 },
  ];
  assert.deepEqual(ids(sortByNewest(models)), ['new', 'mid', 'old', 'no-created']);
});

test('applyIdSearch: newest first, then limit', () => {
  const models = [
    { id: 'openai/gpt-4o', created: 100 },
    { id: 'openai/gpt-5', created: 300 },
    { id: 'google/gemini-2.5-pro', created: 400 },
    { id: 'openai/gpt-5.6-luna', created: 200 },
  ];
  assert.deepEqual(ids(applyIdSearch(models, 'gpt-', 2)), ['openai/gpt-5', 'openai/gpt-5.6-luna']);
});

test('filterByText matches id or name, case-insensitive', () => {
  const models = [
    { id: 'openai/gpt-x', name: 'OpenAI: GPT X' },
    { id: 'z-ai/glm-5', name: 'Z.ai: GLM 5' },
  ];
  assert.deepEqual(ids(filterByText(models, 'glm')), ['z-ai/glm-5']);
  assert.deepEqual(ids(filterByText(models, 'openai: gpt')), ['openai/gpt-x']);
  assert.equal(filterByText(models, '  ').length, 2);
});
