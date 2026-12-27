---
type: Plan Step
---

# Step 2: URL の検査と出力

## やること

Step 1 で集めた URL を判定し、結果を `文書:行: URL -> 理由` で出す。

| 結果           | 条件                                                                                                              | 終了コード |
| -------------- | ----------------------------------------------------------------------------------------------------------------- | ---------- |
| 問題なし       | リダイレクトの後が 2xx・3xx。`GET` でも 405 が返るもの（API の入口など。サーバーは応答している）                  | 0          |
| 切れ           | `GET` でも 404・410。再試行しても名前解決できないホスト。調べているリポジトリ自身に無いパス                       | 1          |
| 確かめられない | 401・403・429・5xx・その他の 4xx・タイムアウト・TLS や接続の失敗・オフライン・時間切れ。stderr に理由と件数を出す | 0          |

`--time-limit SECONDS` を付けると、その時間で打ち切り、終わらなかった URL を「確かめられない」にする。既定は無制限。`--json` は `{"findings": [...], "unverified": [...], "checked": N}` を出す。

`--dry-run` は Step 1 の形（`文書:行: URL` と件数、`--json` は `{"urls": [{"source", "line", "url"}]}`）のまま残す。付けないときの引数エラーと、README の `url_default_branch` にある「判定はまだ無く」の断りは、このステップで消す。

## 読むべきファイル・実行推奨Grep

**移植元の挙動を確かめるため（優先度: 高）**

- 読む: ZENN リポジトリの `scripts/check_article_links.py` の `check_self`・`Fetcher`・`online`

**自分のリポジトリの判定に使うため（優先度: 高）**

- 読む: `tools/textgraph/textgraph/snapshot.py` の `GitTree.index`・`_open_submodule`・`has` と、Git の呼び出しでのフックの一時的な index の扱い
- 読む: `tools/textgraph/textgraph/scope.py` の `_submodules` — 親がつながるのは `--recurse-submodules` のときだけ

**文書を直すため（優先度: 中）**

- Grep: `http(s)`（`tools/textgraph/README.md`・`tools/_plugin/my-tools/skills/textgraph/`）— 「調べない」と書いてある箇所

## 触るファイル

- 新規: `tools/textgraph/textgraph/fetch.py` — 名前解決、HTTP の取得、判定
- 変更: `tools/textgraph/textgraph/urls.py` — 自分のリポジトリの判定と、結果の組み立て
- 変更: `tools/textgraph/textgraph/cli.py` — 出力と終了コード
- 新規・変更: `tools/textgraph/tests/test_fetch.py`・`test_urls.py`
- 変更: `tools/textgraph/README.md`・`pyproject.toml`（説明文）
- 変更: `tools/_plugin/my-tools/skills/textgraph/SKILL.md`・`README.md`
- 変更: アンブレラの `docs/integrations/cli-tools.md` — textgraph の説明

## 決定事項・注意点／落とし穴

| 決定                                                                                                                                                                          | 理由                                                                                                                                                                    |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 自分のリポジトリ群は、調べるリポジトリと親の `remote.origin.url`、親の `.gitmodules` の URL から決める。親は Git に聞いて探す（`rev-parse --show-superproject-working-tree`） | 設定に書き写さずに済む。`check` の `_climb`・`_descend` は流用しない。フックの `--staged` では親につながらず、サブモジュールは index でなく記録されたコミットを読むため |
| 見る時点は、調べているリポジトリ自身なら「変更後」、親や別のサブモジュールなら今の index にする                                                                               | 自身は `check` と同じ時点にそろえる。ほかのリポジトリは、作業ブランチにだけあるファイルを見つけるのが目的                                                               |
| 自身に無いパスは切れとする。親や別のサブモジュールに無いパスは、切れとせず HTTP で確かめる                                                                                    | ほかのリポジトリの clone は、`main` より古いか、別のブランチにいることがある                                                                                            |
| 有無は、大文字と小文字を区別し、ファイルかフォルダが一覧にあるかで見る（`Snapshot.has` は使わない）                                                                           | `has` は大小文字の違いを一致とみなすが、GitHub では 404 になる                                                                                                          |
| 手元で判定するのは `/blob/<url_default_branch>/` と `/tree/<url_default_branch>/` だけ                                                                                        | タグやほかのブランチの中身は、手元の一覧では分からない。issue・PR・releases と一緒に HTTP で調べる                                                                      |
| 指す先のリポジトリが手元に無いときは HTTP で調べる                                                                                                                            | 単体で clone したサブモジュールでも動かすため                                                                                                                           |
| `--time-limit` は、名前解決も含めた全体の期限にする。取得はデーモンスレッドで行い、期限が来たら終わった分の結果を出して終了する                                               | `getaddrinfo` は途中で止められず、`ThreadPoolExecutor` は終了時にスレッドを待つ。urllib の `timeout` も操作ごとの値で、全体の上限にならない                             |
| `HEAD` で 404・405・410・501 か接続の切断なら `GET` し直す。本文は読まない                                                                                                    | `HEAD` を正しく扱わないサーバーがある。参考スクリプトと同じ                                                                                                             |
| 同じホストへは同時に 2 件まで、全体では 8 件まで                                                                                                                              | 参考スクリプトの値。多くすると 429 と名前解決の失敗が増える                                                                                                             |
| すべてのホストの解決に失敗し、基準のホスト（`github.com`）も解決できなければオフラインとみなす                                                                                | 切れたホストが 1 つあるだけのときと区別する                                                                                                                             |
| `User-Agent` は、個人やリポジトリを特定できない固定の値にする                                                                                                                 | 外部へ送るため                                                                                                                                                          |

- リダイレクト先が例示用・手元専用のホストや IP アドレスになったら、追わずに「確かめられない」にする。
- ほかのリポジトリのファイルを見るときは、`check` と同じく、フックの一時的な index を引き継がない。
- 応答しないサーバーと、返ってこない名前解決のそれぞれで、`--time-limit` を守って終わり、先に見つけた切れも出ることをテストする。
- テストは外部のネットワークを使わない。HTTP は `127.0.0.1` の `http.server` で確かめるが、IP アドレスは常に外すので、`fetch.py` を直接呼ぶ。名前解決は差し替える。待ち時間のあるテストは、短いタイムアウトを渡して 1 件 1 秒以内にする。
- 作り終えたら、`skills` と `docs` で実際に `textgraph urls` を動かし、[アンブレラのプラン](../../../plans/text-urls-hook.md)にある一覧と大きく違わないか確かめる。

## ルール更新ポイント

- `tools/textgraph/README.md`: コマンドの仕様、終了コードの表、既知の制限（`#` 以降は確かめない、相手の都合で結果が変わる）、ファイル構成。
- `tools/_plugin/my-tools/skills/textgraph/SKILL.md`: 場面の表と出力の読み方。「textgraph では調べられないもの」から URL を外す。`description` にも URL の検査を足し、`meta.version` を上げる。同じフォルダの `README.md` の「保守」もそろえる。

## 作業単位

- [ ] 自分のリポジトリの URL の判定とテスト
- [ ] 名前解決・HTTP の検査・終了コードとテスト
- [ ] README と使い方スキル（アンブレラの `cli-tools.md` は、ポインタを進めるコミットに入れる）

## 進め方

- **実行主体**: メインエージェント。
- 登録済みツールの変更なので、コミット前に `maintenance/plugin/skills/changing-skills-and-tools/SKILL.md` に従って下流を確かめる。版はコミットのフックが上げる。
