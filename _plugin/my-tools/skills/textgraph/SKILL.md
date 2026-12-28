---
name: textgraph
description: Finds broken links between local files, dead http(s) URLs in documents, and documents left out of date by a change, with the `textgraph` CLI (リンク切れ・URL の切れ・文書の直し忘れの検査). Use after editing Markdown or SKILL.md files, before and after moving, renaming or deleting any file (ファイルの移動・削除・改名), when looking for documents that still describe changed code or settings, when checking a branch or PR for broken links, after adding external URLs to a document or when asked whether its URLs are still alive (外部リンクの生存確認), or when a commit is stopped by a broken link.
# 前提条件: `textgraph` コマンドが PATH 上にインストール済み（`uv tool install --editable tools/textgraph`）であること。このリポジトリの中なら、入れずに `uv run --project tools/textgraph textgraph ...` でも動く。API キーは不要。このスキルはインストール・セットアップは一切行わない。
# このスキルの設計意図・前提条件の背景は同階層の README.md 参照（人間のメンテナ向け）
meta:
  tag: []
  requires_repo_tools: textgraph
  requires_env: none
  dependencies: none
  requires_install: uv tool install --editable tools/textgraph
  requires_hooks: none
  requires_skills: none
  status: experimental
  description: リンク切れ・URL の切れ・文書の直し忘れを、作業の場面ごとに textgraph で調べて直す
  version: 2.2.0
---

# textgraph でリンク切れと直し忘れを調べる

`textgraph` は、Markdown などの文書にあるローカルファイルへのリンクと http(s) の URL を調べる CLI。git リポジトリの中ならどこでも、準備なしで使える。フラグの一覧は `textgraph <コマンド> --help`。

## 前提条件

`textgraph` が PATH に無いとき、このリポジトリの中なら `textgraph` を `uv run --project tools/textgraph textgraph` に置き換える。それもできなければ、インストールは試みず、ユーザーに `tools/textgraph/README.md` のインストール手順を案内する。

## 場面ごとの使い方

| 場面                    | 実行するもの                                                                                       |
| ----------------------- | -------------------------------------------------------------------------------------------------- |
| 文書を直した            | `textgraph check --changed`                                                                        |
| ファイルを消す・動かす  | 前に `textgraph impact <path>`、後に `textgraph fix --changed`、最後に `textgraph check --changed` |
| コードや設定を変えた    | `textgraph impact --changed`                                                                       |
| 外部の URL を書いた     | `textgraph urls --changed`（[URL の切れ](#url-の切れ)）                                            |
| PR を出す・レビューする | `textgraph check --diff main...`（`main` はマージ先のブランチ）                                    |
| コミットで止まった      | `textgraph check --staged` を実行し、[出力の読み方](#出力の読み方と直し方)に従う                   |

`--changed`・`--staged`・`--diff` を付けた `check` は、その変更で新しく生じた切れだけを出す。触っていない文書から、消した・動かしたファイルへのリンクも含む。前からある切れは件数だけが stderr に出る。自分の変更とは関係ないので、頼まれていなければ直さない。

変更がアンブレラとサブモジュールにまたがるときは、親のリポジトリで `check`・`impact` に `--recurse-submodules` を付ける（`fix` には無いので、リポジトリごとに実行する）。

### ファイルを消す・動かす

1. 動かす前に `textgraph impact <path>` で、指している文書（`inbound`）を見る。消すなら、それぞれをどう直すか決める。
2. 動かした後に `textgraph fix --changed` で書き換えの予定を見て、よければ `--apply` を付ける。`git mv` していなくても移動先を追う。
3. `textgraph check --changed` で残りを見て、手で直す。

### コードや設定を変えた

`textgraph impact --changed` は、変更したファイルを指していて、まだ直していない文書を並べる。直し忘れの**候補**で、切れではない（終了コードはいつも 0）。該当箇所を読み、説明が変更とずれているものだけ直す。

## 出力の読み方と直し方

`check` は 1 件 1 行で `文書:行: リンク -> 理由` を出す。終了コードは 0 が問題なし、1 が切れあり、2 が実行できなかった。

| 理由                                                             | 意味                                                       | 直し方                                                                                   |
| ---------------------------------------------------------------- | ---------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `suggested (moved)`                                              | リンク先かリンク元が動いた                                 | `fix` に同じ差分の指定と `--apply` を付ける                                              |
| `suggested (unique-suffix)`・`suggested (git-rename)`            | 書かれたパスでは当たらず、候補が 1 つに決まった            | `fix` で書き換えの内容を見てから `--apply`                                               |
| `suggested (unique-basename)`・`suggested (git-rename-basename)` | ファイル名だけで見つけた候補。無関係なファイルのことがある | 候補を開いて確かめ、合っていれば手で直す                                                 |
| `ambiguous`                                                      | 候補が複数ある                                             | 選んで手で直す                                                                           |
| `unresolved`                                                     | リンク先が無い                                             | 消したファイルなら、リンクを外すか代わりを指す。心当たりが無ければパスの断片で grep する |
| `missing-anchor`                                                 | ファイルはあるが、その見出しが無い                         | リンク先の今の見出しに合わせて手で直す                                                   |
| `untracked`                                                      | リンク先を `git add` し忘れている                          | リンクは直さず、リンク先を `git add` する                                                |
| `stale-pointer`                                                  | サブモジュールのコミットが親に反映されていない             | リンクは直さず、親でサブモジュールを `git add` する                                      |

- `fix --apply` が書き換えるのは、`moved`・`unique-suffix`・`git-rename` だけ。`fix` は作業ツリーに書くので、`--staged` と `--diff A..B` は使えない。ステージ済みの切れは `fix --changed` で直して `git add` し直す
- `N links not checked` は、サブモジュールの中や gitignore された生成物など、確かめられないリンクの件数。切れではないので直さない

### URL の切れ

`check` は URL を見ない。`urls` がネットワークを使って調べ、切れだけを stdout に出す。`--changed` などを付けると、その変更で増えた URL だけを調べる。付けなければ全文書の URL を調べ、数百件なら 1 分ほどかかる（`--time-limit 秒数` で打ち切れる）。

| 出力                                               | 意味                                         | 直し方                                                                                               |
| -------------------------------------------------- | -------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `HTTP 404`・`HTTP 410`                             | ページが無い                                 | 移転先を探す。差し替える前に開いて読み、文書の説明がそのページに書いてあるかを確かめる。無ければ外す |
| `host name does not resolve`                       | ホストが無い                                 | URL の書き間違いを確かめ、違えば上と同じ                                                             |
| `no such file in this repository`                  | このリポジトリ自身を指す URL の先が無い      | 今のパスに直す                                                                                       |
| `could not be verified`（stderr。`HTTP 429` など） | 相手やネットワークの都合で確かめられなかった | 切れではないので、URL を消したり変えたりしない。`offline` と `time limit reached` は後で実行し直す   |

private リポジトリやログインが要るページは、存在していても 404 になることがある。そうした URL と、わざと架空にした URL は、ユーザーに確認してから、ルートの `.textgraph.toml` の `ignore_urls` に足す（`https://github.com/OWNER/**` のように書く）。

### わざと架空にしたリンク

雛形やサンプルのリンクが切れとして出たら、次の順で考える。2 と 3 はリポジトリの検査範囲を狭めるので、ユーザーに確認してから、ルートの `.textgraph.toml` に足す。

1. リンクとして表示する必要が無ければ、バッククォートで囲む
2. 囲めなければ、そのリンク先を `ignore_targets` に足す（同じ文書のほかのリンクは検査され続ける）
3. ファイル全体が外部の文書の写しなら、そのファイルを `exclude` に足す

## textgraph では調べられないもの

- フロントマターに値として書いたパス（`sources: [docs/a.md]` など）。ルートの `.textgraph.toml` の `frontmatter_keys` に項目名があれば、その項目だけは本文のリンクと同じく調べる。無ければ切れていても `0 broken links` になるので、grep で調べ、項目名を足すかをユーザーに確認する
- YAML / JSON のファイルの中のパス、HTML の `<a href>`、バッククォートやコードブロックの中のパス → grep
- コードの import と呼び出し関係 → [codegraph-docs](../../../../../skills/plugins/topics/skills/codegraph-docs/SKILL.md)
- URL の `#` 以降の見出しと、開いたページの内容が文書の説明と合っているか → ページを開いて読む

スクリプトのコメントに書いた `[text](path)` や `@./path` は、`check`・`fix` に `--scripts` を付けると調べられる。
