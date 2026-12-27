---
type: Plan
status: implementing-in-progress
steps: # 上から実行順
  01-extract-and-list: done
  02-fetch-and-judge: in-progress
  99-wrap-up: todo
---

# textgraph の URL 検査 実装プラン - 概要

## 要件

- 文書に書かれた http(s) の URL が切れていないかを調べるコマンド `textgraph urls` を足す。
- `--staged`・`--changed`・`--diff` で、その変更で新しく入った URL だけを調べられる。
- 参考: 別リポジトリ ZENN（`fdshg693/ZENN`）の `scripts/check_article_links.py` と `link_check.toml`。抽出・判定の考え方を移し、下の「主要な決定事項」にある点は変える。
- コミット時の検査と、既存の切れた URL の修正は、アンブレラのプラン `text-urls-hook`（`plans/text-urls-hook.md`）で行う。本プランが完了してから着手する。

## 実装ステップ

1. [01-extract-and-list.md](01-extract-and-list.md) — URL の抽出、差分での絞り込み、設定、`--dry-run`（ネットワークは使わない）
2. [02-fetch-and-judge.md](02-fetch-and-judge.md) — 自分のリポジトリの URL の判定、HTTP の検査、出力と終了コード、文書
3. [99-wrap-up.md](99-wrap-up.md) — 報告事項と完了記録

## 主要な決定事項

| 決定                                                                                     | 理由                                                                                                                                                                           |
| ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `check` のオプションでなく、別のコマンド `urls` にする                                   | `check` はネットワークを使わず、同じコミットなら結果が変わらない。CI の必須チェックとフックがこれに依存している                                                                |
| 新しい URL は、リポジトリ全体の URL の差集合で決める（変更後 − 変更前）                  | 参考スクリプトと同じ。文書の移動や、別の文書に既にある URL の追記では調べ直さない                                                                                              |
| 標準ライブラリだけで書く                                                                 | textgraph は依存なしで、フックは `tools` の作業ツリーのコードを直接動かす                                                                                                      |
| 切れとみなすのは、404・410 と、再試行しても名前解決できないホストだけ                    | 403・429・5xx・タイムアウト・TLS の失敗は、相手の都合やアクセス制限でも起きる。2026-12-27 の実測でも、`support.google.com` の 58 件が 429 だった                               |
| 名前解決は、HTTP の前にホストごとに 1 回、低い並列度で行い、失敗したら再試行する         | 並列に取得しながら解決させると、実在するホストまで失敗する。2026-12-27 の実測（32 並列）では 374 件が名前解決の失敗になり、4 並列で解決し直すと、残ったのは 1 ホストだけだった |
| 自分のリポジトリ群の `main` を指す GitHub の URL は、先に手元の Git のファイル一覧を見る | 作業ブランチにだけあるファイルへの URL は、マージするまで HTTP では 404 になる。実測で見つかった 4 件が、すべてこれだった                                                      |
| オフラインと時間切れは「確かめられなかった」として出し、切れには数えない                 | 参考スクリプトはオフラインで失敗させるが、ここではネットワークの都合で全員のコミットを止めない。呼び出し側が区別できるよう、件数を出力に含める                                 |

## 変更/新規ファイル一覧

### 新規

- `tools/textgraph/textgraph/urls.py`・`tools/textgraph/textgraph/fetch.py`
- `tools/textgraph/tests/test_urls.py`・`tools/textgraph/tests/test_fetch.py`

### 変更

- `tools/textgraph/textgraph/extract.py`・`anchors.py`・`config.py`・`cli.py`
- `tools/textgraph/tests/test_config.py`・`test_cli.py`
- `tools/textgraph/README.md`・`config.example.toml`・`pyproject.toml`（説明文）
- `tools/_plugin/my-tools/skills/textgraph/SKILL.md`・`README.md`
- アンブレラの `docs/integrations/cli-tools.md`（textgraph の説明。ポインタを進めるコミットに入れる）

## ルール更新ポイント

- `tools/textgraph/README.md`（Step 1 で設定、Step 2 でコマンドの仕様・制限・ファイル構成）。「http(s) などの URL は調べない」「http(s) / mailto は無視する」は `check` の説明として残し、`urls` へ案内する。
- 使い方スキル `textgraph` の `SKILL.md`（Step 2）。場面の表に 1 行と、出力の読み方を足す。

## 進め方

- **実行主体**: メインエージェントが `steps` の順に進める。
- 未着手のプラン [textgraph-link-tests.md](../textgraph-link-tests.md) はリンク解決のテストを足すもので、触るファイルが重ならない。順序は問わない。
