---
type: Plan Step
---

# Step 1: URL の抽出と一覧

## やること

`textgraph urls` を足し、調べる対象の URL を決めるところまで作る。この段階では `--dry-run`（対象の一覧を出すだけ）だけが動き、付けなければ「未実装」とせず、引数エラー（終了コード 2）で止める。

- 引数は `check` に合わせる: `[PATH...]`・`--staged`・`--changed`・`--diff`・`--recurse-submodules`・`--json`。差分の指定が無ければ全文書の URL が対象。
- 文書の範囲と `exclude` は `check` と同じ。`skills/` の `output/**`（取得した公式文書。URL は約 1 万件）は、これで自動的に外れる。

## 読むべきファイル・実行推奨Grep

**移植元の挙動を確かめるため（優先度: 高）**

- 読む: ZENN リポジトリの `scripts/check_article_links.py` の docstring・`extract`・`trim_url` と、`link_check.toml`

**既存の仕組みに乗せるため（優先度: 高）**

- 読む: `tools/textgraph/textgraph/extract.py` の `_mask_code` — コードブロックとコードスパンの除き方
- 読む: `tools/textgraph/textgraph/scope.py` の `open_scopes`・`Scope` と、`scan.py` の `document_paths`・`scan_links`（`tree.load` でまとめて読む所）
- 読む: `tools/textgraph/textgraph/config.py` — `KNOWN_KEYS` と型の検査
- 読む: `tools/textgraph/textgraph/cli.py` の `_cmd_check`・`_limits`

**影響を確かめるため（優先度: 中）**

- 読む: `workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/trials/textgraph/case.json` — 試験用のパッチが `extract.py` の今の中身に当てるものか、固定したコミットに当てるものか

## 触るファイル

- 新規: `tools/textgraph/textgraph/urls.py` — 対象の URL と出現場所の収集、差集合
- 変更: `tools/textgraph/textgraph/extract.py` — URL を抜き出す関数を足す（`extract_links` の結果は変えない）
- 変更: `tools/textgraph/textgraph/anchors.py` — フェンスとフロントマターを除く処理を関数に分け、`extract.py` と共有する
- 変更: `tools/textgraph/textgraph/config.py`・`config.example.toml` — 新しいキー
- 変更: `tools/textgraph/textgraph/cli.py` — `urls` コマンド
- 新規・変更: `tools/textgraph/tests/test_urls.py`・`test_config.py`・`test_cli.py`
- 変更: `tools/textgraph/README.md` — 設定の節

## 決定事項・注意点／落とし穴

| 決定                                                                         | 理由                                                                                                                                                                 |
| ---------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 設定のキーは `ignore_urls` と `url_default_branch`（既定 `main`）だけを足す  | タイムアウトや並列数は、設定で変えたい場面がまだ無い。コードの定数にする                                                                                             |
| `ignore_urls` は、`#` 以降を除いた URL 全体に当てる glob にする              | 既存のキーと書き方をそろえる。ただし今の `compile_glob` は先頭の `/` を落とすなどパス向けの正規化をするので、そのまま使えるかを確かめる                              |
| 例示用・手元専用のホストは、設定なしで常に外す                               | `localhost`・`*.example`・`example.com`・`*.test`・`*.invalid`・`*.local`・IP アドレス・ドットの無いホスト名。どのリポジトリでも同じ                                 |
| ユーザー名かパスワードを含む URL は調べない                                  | 認証情報を外へ送らないため                                                                                                                                           |
| フロントマターの中の URL は調べない                                          | 参考スクリプトと同じ。`extract_links` のフロントマターの扱いも変えない                                                                                               |
| コードブロックは、`_mask_code` に頼らず、`anchors.py` の見出し用の規則で除く | `_mask_code` は `~~~` のブロックを隠さず、4 連のバッククォートの中の 3 連で閉じたとみなす。直すと `check` の結果が変わるので、このプランでは触らず `報告事項` に書く |

- URL の末尾の切り方は、参考スクリプトに次の 2 つを足す。どちらも実測で誤検出になった: `~~https://…~~` の `~~` と、`hooks.md(生Markdown…)` のような閉じない `(`。
- `ignore_urls` の glob では `[...]` が文字クラスになる。README に書く。
- 差集合を作るときの変更前の設定は、`check` と同じく変更後の `.textgraph.toml` を使う。
- `exclude` を外した文書の URL は、変更前にもあったものとして扱われ、新しい URL にならない。README に書く。
- `PATH` で絞ったときも、変更前は全文書から集める。絞ると、別の文書に既にある URL まで新しく見える。

## ルール更新ポイント

- `tools/textgraph/README.md` の「設定」に 2 つのキーを足す。

## 作業単位

- [x] URL の抽出とテスト
- [x] 設定のキーと README の設定の節
- [x] `urls --dry-run`（差集合・`--json`・サブモジュール）とテスト

## 計画との差分

- コードブロックの除き方は、参考スクリプトから写さず `anchors.py` のものを共有した。同じ規則に加えて、リストや引用の中のフェンスも除ける。コードスパンは、`check` と同じく段落の中なら改行をまたいでも除く。
- URL は、対になっていない括弧の所で切り、その直後から次を探す。参考スクリプトの切り方では、`[![x](https://a)](https://b)` が 1 つの URL になり、後ろの URL を見落とす。
- 参考スクリプトは GitHub の `fdshg693/ZENN` からは取れず（404）、手元の別の clone にある同名のファイルを読んだ。
- 全リポジトリの文書で参考スクリプトと比べた（2026-12-27、774 件）。差は `~~`・閉じない `(`・括弧の切り方・リストの中のコードブロックだけで、どれも新しい方が正しい。

## 進め方

- **実行主体**: メインエージェント。後のステップの前提になる。
- `uv run --directory tools/textgraph pytest` を通す（2026-12-27 は 320 件で約 20 秒）。
