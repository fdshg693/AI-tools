# openrouter-models — OpenRouter モデル一覧・比較 CLI

**関連スキル: `skills/plugins/topics/skills/openrouter-docs/SKILL.md`（特に [references/models-pricing-benchmarks.md](../../skills/plugins/topics/skills/openrouter-docs/references/models-pricing-benchmarks.md)）**

OpenRouter の [Models API](https://openrouter.ai/api/v1/models) から毎回ライブ取得して、モデルの一覧・作成組織の一覧・intelligence と価格の Pareto 比較を表（または JSON）で出す CLI。キャッシュも設定ファイルも持たない。

bucket 分け・散布図・複数モデルの並べ比較などの詳しい比較はサイト（[site/openrouter-site](../../site/openrouter-site/README.md)。公開 URL は https://d36nsp4c98enq3.cloudfront.net/ ）の責務で、CLI は持たない。

このパッケージには、CLI とサイト・定期更新 Lambda が共有するロジック（`core`）も入っている（「core の共有」節）。

## セットアップ

認証不要。API キー等の事前設定は無い。Node 20 以上が要る。

## インストール

```bash
cd tools/openrouter
pnpm install
pnpm build
pnpm add -g .
```

インストール後は `openrouter-models` コマンドが PATH 上でどこからでも使える。ソースを変えたら `pnpm build` し直す。

clone せずに特定のバージョンを入れるなら、[AI-tools の Release](https://github.com/fdshg693/AI-tools/releases) に添付した tarball（`pnpm pack` の成果物）を使う。タグは `openrouter-models-v<version>`。

```bash
pnpm add -g https://github.com/fdshg693/AI-tools/releases/download/openrouter-models-v<version>/openrouter-models-<version>.tgz
```

## 使い方

```bash
openrouter-models list
openrouter-models providers
openrouter-models compare
openrouter-models --version
openrouter-models --help
```

すべてのサブコマンドで `--json` を付けると、同じ内容を JSON で出す。終了コードは 0（成功）、1（取得の失敗など）、2（引数の誤り）。

### list — 人気順の一覧

```bash
openrouter-models list
openrouter-models list --provider openai
openrouter-models list --limit 20
openrouter-models list --id gpt-6
openrouter-models list --id openai/gpt --limit 10
openrouter-models list --json
```

- 既定は直近 1 週間の処理トークン数が多い順（`sort=most-popular`）に 100 件。列は `id` / `name` / `context_length`。
- `--provider` は作成組織 slug（`providers` の値）。API の `model_authors` にそのまま渡す。未知の値は空表で終了コード 0。
- `--id` はモデル ID の部分一致（大文字小文字は区別しない。名前は見ない）。カタログ全件から探し、OpenRouter への追加が新しい順に `--limit` 件出す。ヒットなしは空表で終了コード 0。
- `--limit` は 1〜1000。

### providers — 作成組織の一覧

```bash
openrouter-models providers
openrouter-models providers --json
```

カタログ全件の作成組織 slug（ID の `/` より前。`~` エイリアスの `~` は除く）をユニークにしてソートして出す。

### compare — intelligence と価格の Pareto 比較

```bash
openrouter-models compare
openrouter-models compare --provider openai,anthropic,google
openrouter-models compare --min-index 50
openrouter-models compare --price completion
openrouter-models compare --domains
openrouter-models compare --domains engineering,cyber
openrouter-models compare --json
```

- 指標は Artificial Analysis の `intelligence_index`（OpenRouter の `benchmarks.artificial_analysis` に入っている値）。価格が安く、指標が高いモデルの Pareto フロンティアを、価格の安い順に出す。bucket 分けはしない。
- 対象プロバイダの既定は 9 系統（`openai` / `anthropic` / `google` / `qwen` / `z-ai` / `minimax` / `x-ai` / `moonshotai` / `deepseek`）。`--provider` でカンマ区切りの subset に狭める。ここでの未知の slug はエラー（終了コード 2）。
- `--min-index` は intelligence の下限（既定 20、境界値は含む）。0 以上の数値。
- `--price` は価格軸。`prompt`（入力、既定）か `completion`（出力）。価格は `pricing` のベース値と `pricing.overrides[]` の最大値（$/M tokens、安全側＝最悪ケース）。overrides の条件（時間帯・トークン数）は判定しない。
- `id` に `:` を含む variant（`:free` / `:batch` など）、`~` 始まりのエイリアス、intelligence を持たないモデル、価格が `-1` のルーターは外す。
- 列は `id` / `name` / `index` / `price`。JSON も同じキー。
- `--domains` は、OpenRouter が返す領域別指数（`engineering_index`・`cyber_index` など）の列を足す。値を省くと、出したモデルに値のある全領域。カンマ区切りで選べる（`engineering`・`engineering_index`・表の見出し名 `finance` のどれでも可）。JSON では `domains` に API のキー名のまま入れる。値の無いセルは空（JSON は `null`）。
- 表の最後に、指数が Artificial Analysis 由来である旨を 1 行出す。

## core の共有

- `package.json` の `exports["./core"]` は TypeScript ソース（`src/core/index.ts`）を直接指す。サイト（`site/openrouter-site/`）と定期更新 Lambda は `workspace:*` で import し、Vite・tsup がソースを読む。ビルドが要るのは CLI の `bin`（`dist/cli.js`）だけ。
- 取得・正規化（スナップショットの型）・スコープ・価格・Pareto・bucket・ID／名前の検索・領域別指数の見出しと出典表示は `src/core/` に 1 か所だけ書く。CLI やサイトに同じロジックを書き直さない。
- `core` には Node 専用 API（`node:*`・`process`・`Buffer` など）を入れない。ブラウザ・Lambda・CLI で同じコードを動かすため。`pnpm typecheck` が `tsconfig.core.json`（Node の型も DOM の型も無し）で検査する。`fetch` は引数で差し替えられ、省略時はグローバルの `fetch`。
- CLI 固有の処理（引数・表の整形・終了コード）は `src/cli/` に置く。

## 旧コマンドからの移行

Python の `model-list`・`model-select` は廃止した。`uv tool install --editable` で入れていた場合は外す。

```bash
uv tool uninstall model-list model-select
```

| 旧                                             | 新                                                         |
| ---------------------------------------------- | ---------------------------------------------------------- |
| `model-list`                                   | `openrouter-models list`                                   |
| `model-list --provider X` / `--id` / `--limit` | `openrouter-models list --provider X` / `--id` / `--limit` |
| `model-list --list-providers`                  | `openrouter-models providers`                              |
| `model-list --pareto`                          | `openrouter-models compare`                                |
| `model-list --pareto --price completion`       | `openrouter-models compare --price completion`             |
| `model-list --rebuild`                         | 不要（毎回取得する）                                       |
| `model-select`（HTML レポート）                | サイト `site/openrouter-site/`                             |

- 旧 `model-list --pareto` の指標 `coding_index` は、OpenRouter の返す値が全件 null になったので引き継がない。`compare` は `intelligence_index` を使い、下限の既定は 20（旧 `model-select` の既定。旧 `--pareto` は 50）。
- 旧 `model-list` のキャッシュ（`output/pareto.json`）と旧 `model-select` の設定（`config.toml` の `intelligence_index_floor`）は無くなった。下限は `--min-index` で渡す。

## 既知の制約

- キャッシュを持たず毎回ライブ取得する（`compare`・`providers`・`list --id` はカタログ全件）。連続実行でレート制限に頻繁に触れる場合は API キー対応を追加検討する。
- ユニットテストは HTTP を呼ばない（`fetch` を差し替える）。ライブ取得の動作確認は、ビルド後に上のコマンドを手動で実行する。

## 開発

```bash
pnpm test        # node --import tsx --test
pnpm typecheck   # 全体と core（Node 専用 API の混入検査）の 2 回
pnpm build       # dist/cli.js（bin）と dist/core.js
```

## ファイル構成

```text
tools/openrouter/
├── README.md              # 本ファイル
├── AGENTS.md / CLAUDE.md  # @./README.md の取り込み
├── package.json           # パッケージ openrouter-models（bin と exports["./core"]）
├── tsconfig.json          # 全体の型検査
├── tsconfig.core.json     # core 用（Node・DOM の型なし）
├── tsup.config.ts         # dist/cli.js・dist/core.js のビルド
├── src/
│   ├── core/              # 取得・正規化・スコープ・価格・Pareto・bucket・検索・領域別指数（共有ロジック）
│   └── cli/
│       ├── bin.ts         # bin のエントリ（process との接続だけ）
│       ├── index.ts       # 引数の解析・サブコマンドの振り分け・--version・終了コード
│       ├── io.ts          # 入出力の型と UsageError
│       ├── format.ts      # 表（等幅）と JSON
│       └── commands/      # list / providers / compare
└── tests/                 # node:test のテストと fixture（実レスポンスの抜粋）
```
