---
type: Plan
status: planning-breakdown
steps:
  tests-log: todo # テストが本物の logs/ に書かないようにする
  cli-messages: todo # cost・models.json・--prompt の扱い
  wrap-up: todo
---

# aim の残りの直し 実装プラン

## やること

Python 製から Node 製に入れ替えたとき（版 0.2.0）に見つかった、`llm/aim` の小さな問題を直す。

- **tests-log**: `pnpm test` を 1 回動かすと、本物の `llm/aim/logs/` に 3 行増える（2026-12-28 に確認）。書かないようにする。
- **cli-messages**:
  - `--cost --format json` が `0.09999999999999999` のような誤差をそのまま出すのを直す（テキストの表示は `0.1`）。
  - `models.json` が無いときのエラーで、`models.json.example` をコピーするよう案内する。
  - `--prompt` と、位置引数か標準入力を同時に渡したとき、`--prompt` 以外を黙って捨てるのを直す。

## 読むべきファイル・実行推奨Grep

**ログの出力先を確かめるため（優先度: 高）**

- 読む: `llm/aim/tests/parallel.test.ts` — `runParallel` に `logBaseDir` を渡していないテストがある。渡しているテストが見本になる
- Grep: `runParallel|appendLog`（`llm/aim/src/`・`llm/aim/tests/`） — ほかに書く所が無いか

**出力とエラーを直すため（優先度: 高）**

- 読む: `llm/aim/src/pricing.ts` の `formatCostJson`・`formatPerMillion`
- 読む: `llm/aim/src/config.ts` の `models.json` を読む所
- 読む: `llm/aim/src/cli.ts` の、プロンプトを決める所

## 触るファイル

- `llm/aim/tests/parallel.test.ts`（1 行はほかのテストの可能性がある。Grep で決める）
- `llm/aim/src/pricing.ts`・`config.ts`・`cli.ts` と、それぞれのテスト
- `llm/aim/README.md` — 動きを変えた所
- `web-research/tav-cli/tav_core/__init__.py` — docstring の `.env` loading を直す。`environment.py` は環境変数と設定ファイルだけを読む

## 決定事項・注意点／落とし穴

| 決定                                                      | 理由                                                                                                                             |
| --------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| JSON の単価は、数値のまま、テキストと同じ桁に丸める       | 文字列にすると、読む側が壊れる                                                                                                   |
| `--prompt` と位置引数の併用はエラー、標準入力は警告にする | 位置引数は打ち間違い。標準入力は、パイプやフックの中で意図せず繋がっていることがあり、エラーにすると動いている呼び出しが壊れうる |

- ログの `cost` は常に空（単価の計算が未実装）。このプランでは扱わない。
- テストを CI で動かすのは、アンブレラの `plans/aim-ci-and-install.md` で扱う。`tests-log` は、それと順番を問わない。

## ルール更新ポイント

- `llm/aim/README.md` と、動きが変わるなら `aim --ai-help`・`aim-cli` スキルの判断節。

## 進め方

- **実行主体**: メインエージェント。

## 報告事項

## 完了記録
