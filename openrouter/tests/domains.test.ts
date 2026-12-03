import assert from 'node:assert/strict';
import { test } from 'node:test';
import { availableDomains, domainLabel } from '../src/core';

test('domainLabel shortens API keys for headings', () => {
  assert.equal(domainLabel('engineering_index'), 'engineering');
  assert.equal(domainLabel('finance_and_accounting_index'), 'finance');
});

test('availableDomains dedupes and sorts keys across models', () => {
  assert.deepEqual(
    availableDomains([{ domainIndexes: { legal_index: 1, cyber_index: 2 } }, {}, { domainIndexes: { cyber_index: 3 } }]),
    ['cyber_index', 'legal_index'],
  );
});
