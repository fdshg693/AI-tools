# 配置先で直したものを source へ反映する（`upstream`・`tools reinstall`）

[README](../README.md) に戻る。各コマンドの挙動は `skill-tools skills upstream --help`・`skill-tools hooks upstream --help`・`skill-tools tools reinstall --help`（[cli-reference.md](cli-reference.md#skill-tools-skills-upstream)）。

他のリポジトリに入れたスキル・フックの不具合に、使っている最中に気づくことがあります。その場で配置先のコピーを直して動作を確かめ、`upstream` でその変更を元の source（この端末の clone）へ書き戻せます。`feedback add` で指摘を残して source 側で直されるのを待つ往復を、直せる場面では省くための機能です。ツールは他のリポジトリにコピーが無いので、書き戻しではなく source のツールを直接直します。

| 対象   | 直す場所                                | source への反映                                                        |
| ------ | --------------------------------------- | ---------------------------------------------------------------------- |
| スキル | 配置先（`.claude/skills/<name>` など）  | `skills upstream <skill>`                                              |
| フック | 配置先（`.claude/hooks/<file>` など）   | `hooks upstream <hook-id>`（元のソースへ戻し、配布ファイルを作り直す） |
| ツール | source の clone（`tools list` の path） | 不要。editable でないものだけ `tools reinstall <name>`                 |

どれも git のコミットはしません。書いたファイルが属する git リポジトリを出力するので、そこでコミットします。書き戻しは別のリポジトリ（source の clone）の作業ツリーを書き換えるので、`--dry-run` で書く内容を確かめてから実行します。

## スキル（`skills upstream`）

```powershell
skill-tools skills upstream --dry-run alpha
skill-tools skills upstream alpha
skill-tools skills upstream --global alpha
skill-tools skills upstream --all --include-new
```

manifest に記録したファイルごとに、配置先のファイル・source のファイル・インストール時に記録したハッシュ（base）の 3 つを比べます。

| 配置先        | source        | 結果                                                                       |
| ------------- | ------------- | -------------------------------------------------------------------------- |
| base から変更 | base のまま   | source へ書く                                                              |
| source と同じ | （問わない）  | 書かずに記録だけを付け直す                                                 |
| base から変更 | base から変更 | 衝突。1 件でもあれば何も書かずに終了コード `4`（`--force` で配置先を優先） |
| base から変更 | 消えている    | 衝突（同上）                                                               |
| base のまま   | base から変更 | 触らない。次の `skills update` で配置先に取り込む                          |

- 配置先で消したファイルは既定では飛ばし、`--include-deleted` を付けたときだけ source からも消します（`SKILL.md` は消しません）。配置先で作ったファイルは `--include-new` を付けたときだけ足します。[バンドルポリシー](bundle-policy.md)や source の `.gitignore` で外れるファイルは足さず、`.skill-tools` の `include:` で入ったファイル（`.env` など）は書き戻しません。配置先のスキル直下に作った `CHANGELOG.md` も対象外で、`skip:` と表示します（配布しないファイルなので、source のほうに書きます）。
- **`repo-notes/<repo_id>/`（リポジトリごとのメモ）**は、自分の [`repo_id`](configuration.md#repo_id) の分だけを書き戻します。新しいメモも `--include-new` なしで足します。次のものは、理由を出して飛ばします（`--force` でも同じ）。
  - ほかのリポジトリのメモ。直すのは、その事情を知る側です。`repo_id` を変えたときは、フォルダ名を新しい `repo_id` に変えてから書き戻します。
  - フォルダの直下の Markdown 以外のファイル。`.env` などは名前も出しません。
  - link 方式と `--global` のスキルにあるメモ。1 つのコピーを複数のリポジトリで使うので、source のスキルのフォルダに直接書きます。
  - 自分の `repo_id` が決まらないとき（[repo_notes](configuration.md#repo_notes)）のすべてのメモ。
- **書き戻したメモは source の一部になり、push すれば source を読める全員に見えます。** フォルダ名になるリポジトリ名も同じです。秘密や、公開できない名前を書きません。名前を出せないリポジトリでは、`repo_id` に別名を付けます。メモにしてよい内容かは、先に [repo-notes.md](repo-notes.md) の基準で確かめます。
- 書き戻せるのは、設定中の local source から入れた entry だけです。別の source から入れた entry、GitHub source の entry は終了コード `3` で、`--patch` を案内します。
- 書き戻した後は manifest のハッシュを付け直すので、その配置先は「source と同じ」状態として管理下に残り、次の `skills update` は drift で止まりません。
- **リンク方式（`--mode link`）のスキル**は、編集が入っているのはストアのコピーです。ストアのコピーを source へ書き戻し、ストアの記録を付け直します（プロジェクトの entry は変わりません）。同じストアを指すすべてのプロジェクトが drift から外れます（[link-mode-and-store.md](link-mode-and-store.md)）。
- 同じスキルを copy 方式で持つ他のプロジェクトは、次の `skills update` で取り込みます。そのプロジェクトのコピーにも編集があれば、そちらは drift で止まるので、残すか捨てるかを決めてから `--force` か `skills upstream` を使います。
- 書き込みに失敗したときは、変えた source のファイルを元に戻します。

## フック（`hooks upstream`）

```powershell
skill-tools hooks upstream --dry-run nested_agents_md
skill-tools hooks upstream nested_agents_md --agent claude
```

配布されるフックのファイルは、`scenarios/`・adapter・共通モジュールをまとめたビルド成果物です。`generated/` を直しても次のビルドで上書きされるので、配置先と source の配布ファイルの差分を、カタログと同じ場所の `sourcemap.json` で元のソースの行へ対応させて当て、source のビルドで配布ファイルを作り直します。**作り直した配布ファイルが配置先と一致したときだけ成功**とし、一致しないときは元のソースを戻して終了コード `4` で止まります。手順と制限の詳細は [hooks.md](hooks.md#hooks-サブコマンド) の `hooks upstream` の項です。

- ビルダーが書いた行（まとめた import、印、Copilot のガード）への変更、`sourcemap.json` が無いカタログは書き戻せません。`--patch` で差分を出します。
- ビルドに要るツール（`just`・`uv`）が PATH に無い、`generated/` に未コミットの変更があるときも止まります。
- **登録エントリ（`.claude/settings.json` の timeout など）の手編集は書き戻しません。** manifest には登録エントリのハッシュしか無く、どの値をどう変えたかを特定できないためです。source の `scenarios/<id>/hook.yaml` を直します。
- **seed 設定（`config/<id>.yaml` など）は書き戻しません。** 利用者がプロジェクトごとに編集する前提のファイルです。
- 作り直しで同じフックの他のエージェント向けのファイルも変わります。それらと他のプロジェクトには `hooks update` で取り込みます。

## 書き戻せないとき（`--patch`）

```powershell
skill-tools skills upstream alpha --patch > alpha.patch
skill-tools hooks upstream nested_agents_md --patch > hook.patch
```

`--patch` は source にも manifest にも何も書かず、source のルートからの相対パスで git 形式の差分を出します。GitHub source から入れたスキル（インストール時の commit と比べます）、衝突したもの、フックの対応できない変更に使います。source のリポジトリで `git apply` するか、本文にして `feedback add` に渡します。メモの扱いは書き戻しと同じです。インストール後に source 側が変わっていて元の中身が無いファイルは `base unavailable`、UTF-8 でないファイルは `binary` として外します。フックで元のソースへ対応できなかった変更は、配布ファイルのパスのまま `# skill-tools:` の行を付けて残します。

## ツール（直接編集と `tools reinstall`）

```powershell
skill-tools tools list --json
skill-tools tools reinstall aim2
```

ツールは他のリポジトリにコピーされないので、`upstream` はありません。`tools list --json` の `path` が source の clone のツールの場所で、そこを直接直します。

- `editable: true`（install コマンドに `--editable` がある。`uv tool install --editable` のもの）は、直した時点ですべてのプロジェクトに効きます。直したら先に source 側でそのツールのテストを回します。
- `editable: false`（`pnpm add -g .` など）は、直した後に `tools reinstall <name>` で install コマンドをもう一度実行します。editable なツールは `skip` と出して飛ばします（`--force` で実行）。
- `tools reinstall` は最後に、ツールごとにそのパスの git リポジトリと `git status --short` を出します。

## 書き戻した後にやること

1. 出力に出た git リポジトリで、変更を確かめてコミットします。スキルは版（`SKILL.md` の `meta.version`）の規約がある source なら、版を上げてからコミットします。メモだけを書き戻したときは、版を上げません（上げると、そのスキルを入れた全リポジトリに更新が届きます）。フックはソースと `generated/` を一緒にコミットします。source がサブモジュールを持つリポジトリなら、サブモジュールの中でコミットしてから親のポインタを更新します。
2. 同じ不具合の FB が残っていれば、コミットの後に `skill-tools feedback resolve <path> --as fixed --fixed-in <直した版>` で対応済みにします。
3. 他のプロジェクトは `skills update`／`hooks update`（全プロジェクトなら `--all-projects`）で取り込みます。

間違えて書き戻したときは、source のリポジトリの git で戻します（コミット前なら `git restore`）。書き戻した後の manifest は配置先の中身を記録しているので、source を戻した後は `skills update`（`--force` 不要）で配置先も source に揃います。
