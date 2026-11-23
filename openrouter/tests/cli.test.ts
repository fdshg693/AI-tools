import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import type { ApiModelsResponse, FetchLike } from '../src/core';
import { ATTRIBUTION, domainLabel, resolveDomains } from '../src/cli/commands/compare';
import { COMMAND, normalizeDomainsFlag, run, VERSION } from '../src/cli/index';

const fixture = JSON.parse(
  readFileSync(new URL('./fixtures/models-sample.json', import.meta.url), 'utf8'),
) as ApiModelsResponse;
const pkgVersion = (JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')) as { version: string })
  .version;

/** HTTP を呼ばずに fixture を返す fetch。API 側の絞り込みはせず、呼ばれた URL を記録する。 */
function fakeFetch(body: unknown = fixture, status = 200) {
  const urls: string[] = [];
  const fetch: FetchLike = async (url) => {
    urls.push(url);
    return { ok: status < 400, status, statusText: status < 400 ? 'OK' : 'Error', json: async () => body };
  };
  return { fetch, urls };
}

async function cli(argv: string[], body?: unknown, status?: number) {
  const { fetch, urls } = fakeFetch(body, status);
  const out: string[] = [];
  const err: string[] = [];
  const code = await run(argv, { fetch, stdout: (t) => out.push(t), stderr: (t) => err.push(t) });
  return { code, stdout: out.join('\n'), stderr: err.join('\n'), urls };
}

test('--version prints "<command> <version>" without fetching', async () => {
  const r = await cli(['--version']);
  assert.equal(r.code, 0);
  assert.equal(r.stdout, `${COMMAND} ${pkgVersion}`);
  assert.equal(VERSION, pkgVersion);
  assert.deepEqual(r.urls, []);
});

test('--help exits 0; no subcommand prints help and exits 2', async () => {
  assert.equal((await cli(['--help'])).code, 0);
  const r = await cli([]);
  assert.equal(r.code, 2);
  assert.match(r.stdout, /compare/);
});

test('usage errors exit 2', async () => {
  for (const argv of [
    ['nope'],
    ['list', '--limit', '0'],
    ['list', '--limit', '1001'],
    ['list', '--limit', '1.5'],
    ['list', '--price', 'prompt'],
    ['providers', '--provider', 'openai'],
    ['compare', '--id', 'gpt'],
    ['compare', '--price', 'cache'],
    ['compare', '--min-index', 'x'],
    ['compare', '--min-index', '-1'],
    ['compare', '--unknown'],
    ['list', 'extra'],
  ]) {
    const r = await cli(argv);
    assert.equal(r.code, 2, argv.join(' '));
    assert.deepEqual(r.urls, [], argv.join(' '));
  }
});

test('list: popular order, one page with the given limit, table columns', async () => {
  const r = await cli(['list', '--limit', '3', '--provider', 'deepseek']);
  assert.equal(r.code, 0);
  assert.deepEqual(r.urls, [
    'https://openrouter.ai/api/v1/models?sort=most-popular&limit=3&model_authors=deepseek',
  ]);
  const lines = r.stdout.split('\n');
  assert.match(lines[0] ?? '', /^id\s+name\s+context_length$/);
  assert.match(lines[1] ?? '', /^-+ {2}-+ {2}-+$/);
  assert.equal(lines.length, 2 + 3);
  assert.match(lines[2] ?? '', /^tencent\/hy4-flash\s+Tencent: Hy4 flash\s+1048576$/);
});

test('list --json keeps id / name / context_length', async () => {
  const r = await cli(['list', '--limit', '2', '--json']);
  assert.deepEqual(JSON.parse(r.stdout), [
    { id: 'tencent/hy4-flash', name: 'Tencent: Hy4 flash', context_length: 1048576 },
    { id: 'deepseek/deepseek-v4.1-flash-1017', name: 'DeepSeek: DeepSeek V4.1 Flash 1017', context_length: 1048576 },
  ]);
});

test('list --id searches the whole catalog by newest, partial and case-insensitive', async () => {
  const r = await cli(['list', '--id', 'DEEPSEEK', '--limit', '1', '--json']);
  assert.equal(r.code, 0);
  assert.equal(r.urls[0], 'https://openrouter.ai/api/v1/models?sort=newest&limit=1000');
  const rows = JSON.parse(r.stdout) as { id: string }[];
  assert.equal(rows.length, 1);
  assert.match(rows[0]?.id ?? '', /deepseek/);
});

test('list: no hit is an empty table with exit 0', async () => {
  const r = await cli(['list', '--id', 'zzz']);
  assert.equal(r.code, 0);
  assert.equal(r.stdout.split('\n').length, 2);
});

test('providers: unique sorted authors (alias "~" stripped)', async () => {
  const r = await cli(['providers', '--json']);
  assert.deepEqual(JSON.parse(r.stdout), ['anthropic', 'deepseek', 'nvidia', 'openai', 'tencent', 'z-ai']);
  assert.equal((await cli(['providers'])).stdout, 'anthropic\ndeepseek\nnvidia\nopenai\ntencent\nz-ai');
});

test('compare: default 9 providers / min 20 / prompt price, Pareto sorted by price', async () => {
  const r = await cli(['compare', '--json']);
  assert.equal(r.code, 0);
  assert.match(r.urls[0] ?? '', /model_authors=openai%2Canthropic%2Cgoogle/);
  assert.match(r.urls[0] ?? '', /min_intelligence_index=20/);
  const rows = JSON.parse(r.stdout) as { id: string; index: number; price: number; domains?: unknown }[];
  // variant（:batch・:free）・エイリアス・指標なし・ルーターは入らない
  assert.deepEqual(
    rows.map((x) => x.id),
    ['z-ai/glm-5.3-flash', 'deepseek/deepseek-v4.1-flash-1017'],
  );
  assert.equal(rows[1]?.index, 32.6);
  assert.ok(Math.abs((rows[1]?.price ?? 0) - 0.3) < 1e-9);
  assert.equal('domains' in (rows[0] ?? {}), false);
});

test('compare: --min-index and --provider narrow, --price completion switches axis', async () => {
  const high = await cli(['compare', '--min-index', '30', '--json']);
  assert.deepEqual(
    (JSON.parse(high.stdout) as { id: string }[]).map((x) => x.id),
    ['deepseek/deepseek-v4.1-flash-1017'],
  );
  const zai = await cli(['compare', '--provider', 'z-ai', '--price', 'completion', '--json']);
  const rows = JSON.parse(zai.stdout) as { id: string; price: number }[];
  assert.deepEqual(
    rows.map((x) => x.id),
    ['z-ai/glm-5.3-flash'],
  );
  assert.ok(Math.abs((rows[0]?.price ?? 0) - 0.3) > 1e-9);
});

test('compare: unknown provider is a usage error before fetching', async () => {
  const r = await cli(['compare', '--provider', 'openai,foo']);
  assert.equal(r.code, 2);
  assert.match(r.stderr, /foo/);
  assert.deepEqual(r.urls, []);
});

test('compare table without --domains: 4 columns and the attribution line', async () => {
  const r = await cli(['compare']);
  const lines = r.stdout.split('\n');
  assert.match(lines[0] ?? '', /^id\s+name\s+index\s+price$/);
  assert.match(lines[2] ?? '', /^z-ai\/glm-5\.3-flash\s+Z\.ai: GLM 5\.3 Flash\s+27\.8\s+0\.04$/);
  assert.equal(lines.at(-1), ATTRIBUTION);
});

test('compare --domains (bare) adds every domain column; a list picks columns', async () => {
  const all = await cli(['compare', '--domains']);
  assert.match(all.stdout.split('\n')[0] ?? '', /price\s+cyber\s+economics\s+engineering\s+finance\s+healthcare\s+legal\s+openness\s+strategy$/);

  const picked = await cli(['compare', '--domains', 'engineering,cyber_index', '--json']);
  const rows = JSON.parse(picked.stdout) as { id: string; domains: Record<string, number | null> }[];
  assert.deepEqual(rows[1]?.domains, { engineering_index: 37.6, cyber_index: 56.8 });

  const table = await cli(['compare', '--domains', 'finance']);
  assert.match(table.stdout.split('\n')[0] ?? '', /price\s+finance$/);
  assert.match(table.stdout, /32\.6\s+0\.30\s+42\.2/);
});

test('compare --domains with an unknown domain exits 2', async () => {
  const r = await cli(['compare', '--domains', 'astrology']);
  assert.equal(r.code, 2);
  assert.match(r.stderr, /astrology/);
});

test('fetch failures exit 1 with a message', async () => {
  const r = await cli(['list'], {}, 503);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /503/);
  const bad = await cli(['providers'], { data: null });
  assert.equal(bad.code, 1);
});

test('helpers: normalizeDomainsFlag, domainLabel, resolveDomains', () => {
  assert.deepEqual(normalizeDomainsFlag(['compare', '--domains']), ['compare', '--domains=all']);
  assert.deepEqual(normalizeDomainsFlag(['--domains', '--json']), ['--domains=all', '--json']);
  assert.deepEqual(normalizeDomainsFlag(['--domains', 'cyber']), ['--domains', 'cyber']);
  assert.equal(domainLabel('finance_and_accounting_index'), 'finance');
  assert.equal(domainLabel('engineering_index'), 'engineering');
  assert.deepEqual(resolveDomains(['cyber', 'cyber_index'], ['cyber_index']), ['cyber_index']);
  assert.throws(() => resolveDomains(['x'], ['cyber_index']), /x/);
});
