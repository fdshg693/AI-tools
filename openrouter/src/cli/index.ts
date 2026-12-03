import { parseArgs } from 'node:util';
import pkg from '../../package.json' with { type: 'json' };
import { DEFAULT_MIN_INTELLIGENCE, MAX_LIMIT, OpenRouterFetchError, parseProviderOption, type PriceField } from '../core';
import { runCompare } from './commands/compare';
import { DEFAULT_LIST_LIMIT, MIN_LIST_LIMIT, runList } from './commands/list';
import { runProviders } from './commands/providers';
import { UsageError, type CliIO } from './io';

export const COMMAND = 'openrouter-models';
export const VERSION: string = pkg.version;

export const HELP = `${COMMAND} — OpenRouter のモデルを毎回ライブ取得して一覧・比較する

使い方:
  ${COMMAND} list [--provider <slug>] [--id <部分一致>] [--limit <1-${MAX_LIMIT}>] [--json]
  ${COMMAND} providers [--json]
  ${COMMAND} compare [--price prompt|completion] [--provider <slug,...>] [--min-index <n>] [--domains [<領域,...>]] [--json]
  ${COMMAND} --version | --help

サブコマンド:
  list       人気順の一覧（既定 ${DEFAULT_LIST_LIMIT} 件）。--id 指定時は ID の部分一致を新しい順で出す
  providers  作成組織 slug の一覧
  compare    intelligence_index と価格の Pareto 最適モデル（既定: 9 系統・下限 ${DEFAULT_MIN_INTELLIGENCE}・価格は prompt）
             --domains で領域別指数（engineering など）の列を足す。値を省くと全領域`;

const OPTIONS = {
  help: { type: 'boolean', short: 'h' },
  version: { type: 'boolean' },
  json: { type: 'boolean' },
  provider: { type: 'string' },
  id: { type: 'string' },
  limit: { type: 'string' },
  price: { type: 'string' },
  'min-index': { type: 'string' },
  domains: { type: 'string' },
} as const;

type OptionName = keyof typeof OPTIONS;

const ALLOWED: Record<string, readonly OptionName[]> = {
  list: ['json', 'provider', 'id', 'limit'],
  providers: ['json'],
  compare: ['json', 'provider', 'price', 'min-index', 'domains'],
};

/** 値なしの `--domains`（末尾、または次が `-` 始まり）を `--domains=all` にする。 */
export function normalizeDomainsFlag(argv: readonly string[]): string[] {
  const out: string[] = [];
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i] as string;
    const next = argv[i + 1];
    if (arg === '--domains' && (next === undefined || next.startsWith('-'))) out.push('--domains=all');
    else out.push(arg);
  }
  return out;
}

function parseLimit(value: string | undefined): number {
  if (value === undefined) return DEFAULT_LIST_LIMIT;
  const n = Number(value);
  if (!/^\s*-?\d+\s*$/.test(value) || !Number.isInteger(n)) throw new UsageError(`--limit: ${value} は整数ではありません`);
  if (n < MIN_LIST_LIMIT || n > MAX_LIMIT) {
    throw new UsageError(`--limit は ${MIN_LIST_LIMIT}〜${MAX_LIMIT} の範囲で指定してください`);
  }
  return n;
}

function parseMinIndex(value: string | undefined): number {
  if (value === undefined) return DEFAULT_MIN_INTELLIGENCE;
  const n = Number(value);
  if (value.trim() === '' || !Number.isFinite(n)) throw new UsageError(`--min-index: ${value} は数値ではありません`);
  if (n < 0) throw new UsageError('--min-index は 0 以上で指定してください');
  return n;
}

function parsePrice(value: string | undefined): PriceField {
  if (value === undefined) return 'prompt';
  if (value === 'prompt' || value === 'completion') return value;
  throw new UsageError(`--price は prompt か completion を指定してください（指定値: ${value}）`);
}

function parseDomains(value: string | undefined): 'all' | string[] | undefined {
  if (value === undefined) return undefined;
  if (value === 'all') return 'all';
  return parseProviderOption(value) ?? 'all';
}

/** CLI を実行して終了コードを返す（0: 成功、1: 取得失敗など、2: 使い方の誤り）。 */
export async function run(argv: readonly string[], io: CliIO): Promise<number> {
  try {
    const { values, positionals } = parseArgs({
      args: normalizeDomainsFlag(argv),
      options: OPTIONS,
      allowPositionals: true,
      strict: true,
    });
    if (values.version) {
      io.stdout(`${COMMAND} ${VERSION}`);
      return 0;
    }
    const [command, ...rest] = positionals;
    if (values.help || command === undefined) {
      io.stdout(HELP);
      return values.help ? 0 : 2;
    }
    const allowed = ALLOWED[command];
    if (!allowed) throw new UsageError(`不明なサブコマンドです: ${command}（list / providers / compare）`);
    if (rest.length > 0) throw new UsageError(`余分な引数です: ${rest.join(' ')}`);
    for (const name of Object.keys(values) as OptionName[]) {
      if (name !== 'help' && name !== 'version' && !allowed.includes(name)) {
        throw new UsageError(`--${name} は ${command} では使えません`);
      }
    }
    const json = Boolean(values.json);

    if (command === 'list') {
      await runList({ provider: values.provider, id: values.id, limit: parseLimit(values.limit), json }, io);
    } else if (command === 'providers') {
      await runProviders({ json }, io);
    } else {
      await runCompare(
        {
          priceField: parsePrice(values.price),
          providers: parseProviderOption(values.provider),
          minIndex: parseMinIndex(values['min-index']),
          domains: parseDomains(values.domains),
          json,
        },
        io,
      );
    }
    return 0;
  } catch (error) {
    if (error instanceof UsageError || (error as { code?: string }).code?.startsWith('ERR_PARSE_ARGS')) {
      io.stderr(`${COMMAND}: ${(error as Error).message}\n詳しくは ${COMMAND} --help`);
      return 2;
    }
    if (error instanceof OpenRouterFetchError) {
      io.stderr(`${COMMAND}: ${error.message}`);
      return 1;
    }
    io.stderr(`${COMMAND}: ${error instanceof Error ? error.message : String(error)}`);
    return 1;
  }
}
