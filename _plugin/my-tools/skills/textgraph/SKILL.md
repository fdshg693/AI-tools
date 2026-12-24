---
name: textgraph
description: Explains when to use the `textgraph` CLI for local file-link graphs in text files. Use when deciding between impact and check, when editing Markdown or SKILL.md and needing inbound references, when moving or deleting files and listing only the links that the change broke with `check --changed`, `--staged` or `--diff`, when choosing whether `fix --apply` is safe, when choosing `check --scripts` for script-comment links, or when falling back to grep for YAML or imports.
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
  description: テキストローカルリンクの impact / check / fix 判断
  version: 1.2.3
---

# textgraph CLI の使い方

`textgraph` はテキストファイル内のローカルファイルリンクを調べ、切れと参照関係を返す CLI。準備は要らず、毎回リポジトリを読み直す。CodeGraph がソースの呼び出し関係を見るのと同じ役割を、Markdown / SKILL.md / `.txt` などのリンクに対して持つ。MCP もファイル監視も無い。フラグの正本は `textgraph --help`。このスキルには転記しない。

## 前提条件

- `textgraph` コマンドが既にインストールされ、PATH 上で実行可能であること。このリポジトリの中で入っていなければ、`textgraph` を `uv run --project tools/textgraph textgraph` に置き換えて実行する（インストールはしない）
- 対象は git リポジトリ。索引は作らない（0.2 以前の `init`・`sync`・`status`・`files` は無い）
- 上の 2 通りとも使えない場合はこのスキルでは対処しない。ユーザーに `tools/textgraph/README.md` のセットアップを案内する
- 除外はリポジトリルートの `.textgraph.toml` だけで決まる。生成物で `check` が埋まるなら、除外を足すのはユーザーに確認してから。雛形のわざと架空にしたリンクは、ファイルごとの `exclude` ではなく `ignore_targets`（書かれたリンク先に当てる glob）で外す

## どれを使うか

| 知りたいこと                                        | 使うコマンド                                                                                                      | 使わない                       |
| --------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- | ------------------------------ |
| あるファイルを直したとき、どの文書が指しているか    | `textgraph impact <path>`（inbound が主、outbound は副。1 hop のみ）                                              | 広い grep、`codegraph explore` |
| リンク切れと候補（ドキュメント）                    | `textgraph check`                                                                                                 | いきなり `fix --apply`         |
| 自分の変更（移動・削除・編集）で増えた切れだけ      | `check --changed`（コミットする内容だけなら `--staged`、ブランチなら `--diff main...`）                           | 変更前後の表を目で diff        |
| 自分の変更に合わせて直し忘れた文書                  | `impact --changed`（変更したファイルを指す、触っていない文書。サブモジュールもまたぐなら `--recurse-submodules`） | 広い grep                      |
| スクリプトコメント内の `[text](url)` / `@./` の切れ | `textgraph check --scripts`                                                                                       | 広い grep                      |

`impact` の対象は文書に限らず、コードや設定ファイルでもよい。`<path>` はリポジトリ相対・絶対・basename。複数ヒットなら候補を出して止まるので、相対パスに絞る。

`check` が出すのは切れだけではない。書かれたパスのままでは当たらず suffix や basename で当たったリンク（移動で `../` の段数がずれたものなど）も `suggested` として出る。これは直す対象として扱う。

`missing-anchor` は、リンク先のファイルはあるが、その見出しが無いもの。候補の見出しを見て手で直す（`fix` は書き換えない）。

ここからは確かめられないリンク（アンブレラからサブモジュールの中、サブモジュールからアンブレラ、gitignore された生成物）は `external` で、既定では一覧にも終了コードにも入らず、stderr に件数だけ出る。切れではないので直さない。サブモジュールをまたぐリンクを調べたいときだけ `--external` で一覧に出す。

### ファイルを移動・削除するとき

終わったら `check --changed`。出た行が、その変更で増えた切れ。触っていない文書から消したファイルへのリンクも出る。前からある切れは件数だけが stderr に出るので、直さなくてよい。事前の準備は要らず、`git mv` していない移動も見分ける。

- `untracked`（`--staged` だけ）は `git add` し忘れ。リンクではなく、リンク先を `git add` する
- `stale-pointer` は、サブモジュールの中の変更をコミットしたのに、親でサブモジュールを `git add` していない
- アンブレラとサブモジュールをまたいで動かしたときは、アンブレラで `--recurse-submodules` を付ける

移動で切れたリンクは `fix --changed` で見て、`fix --changed --apply` で直す。変更前のリンク先から移動先を割り出すので（確度 `moved`）、`git mv` していなくてもよい。

コードの流れ・定義・呼び出しは [codegraph-docs](../../../../../skills/plugins/topics/skills/codegraph-docs/SKILL.md)。テキストのローカル参照は textgraph。両方いるときは先にそれぞれの 1 hop を取り、混ぜて推測しない。

## `fix --apply` してよいか

先に `check`。次に `fix`（dry-run）で hunk を見る。`--apply` してよいのは`moved`（`--changed`・`--diff` を付けたとき）、一意の `unique-suffix`、`git-rename`（旧パスが完全一致した rename）だけ。CLI もこの 3 つしか書き換えない。

- `git-rename-basename`（basename だけで当たった rename）と `unique-basename` は、`index.md`・`README.md`・`SKILL.md` のような短い名前で無関係なファイルを指しやすい。提案に留め、採るなら目で確かめて手で直す
- `ambiguous` は適用しない。候補はリンクのディレクトリ名を含むものに絞られているので、そこから選んで手で直す
- `external` は切れと決まったものではないので直さない

`--apply` 後は `check` で確認する。`--scripts` で直したなら `check --scripts`。lefthook にはまだ繋がない。

## grep に落とす条件

textgraph の対象外。

- YAML / JSON のパス文字列
- コードの import / 呼び出し（codegraph）
- HTML `<a href>`、http(s) / mailto
- フェンスコードやインラインバッククォート内の見かけ上のリンク

スクリプト内の `[text](url)` と `@./` は grep に落とさない。`check --scripts` / `fix --scripts` で見る。コメント判定はしない。

未解決のまま候補が無い outbound は、移動先が git 管理下のテキストに無い可能性が高い。そのときはパス断片で grep する。
