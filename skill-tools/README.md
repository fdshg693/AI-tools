# skill-tools

- 関連スキル
  - **tools\_plugin\my-tools\skills\skill-tools-cli\SKILL.md**
  - **maintenance\plugin\skills\discovering-skills\SKILL.md**

> 詳細は [docs/](docs/)（GitHub: <https://github.com/fdshg693/AI-tools/tree/main/skill-tools/docs>）。新しいコマンド・設定の説明は該当する docs/ のページに書き、この README には代表例だけを足す。

`skill-tools` は、`ai-tools.yaml` に登録された Agent Skill の一覧・配置・検索を一つの CLI にまとめたツールです。検索は、配布するエージェントフック、`repo-tools.yaml` の CLI ツール、テンプレートも対象にします。`maintenance/plugin/` のような未登録領域は対象にしません。スキルの取得元（ローカル clone または GitHub）と CLI 専用インデックスの場所は、実行時の CWD から推測せず、設定ファイルで明示します。

source の SSOT yaml（`ai-tools.yaml`・`repo-tools.yaml`・`repo-hooks.yaml`・`repo-templates.yaml`・`device-setup.yaml`）は `registry/<name>` を先に探し、無ければ source ルートの `<name>` を読みます。yaml 内のパスはどちらでもリポジトリルート相対です。

同じ source（設定中の `source`）の `repo-tools.yaml` に登録された `tools/` 配下の first-class CLI ツールも、`tools list` で列挙し `tools install` でインストールコマンドを実行できます。`release` の値はここでは参照しません（タグ+GitHub Release の対象判定は別の関心事で、全エントリが列挙・インストール対象です）。

同じ source の `repo-hooks.yaml` が指すフックカタログ（agent-tooling が生成する `catalog.json`）から、Claude Code / Codex / Cursor / Antigravity / GitHub Copilot / Kilo 向けのエージェントフックを `hooks list` で一覧し、`hooks install` でプロジェクト（既定は CWD、`--project-dir` で変更）またはユーザー全体（`--global`）へファイル配置と登録ファイル（`.claude/settings.json` / `.codex/hooks.json` 等）へのエントリ追加まで行えます。スキルが必須とするスキルとフックは、`skills install` が一緒に入れます（[docs/needs.md](docs/needs.md)）。`hooks installed` / `hooks update` / `hooks remove` はスキルと同じ manifest で管理します。

同じ source の `repo-templates.yaml` が指すフォルダのテンプレート（リポジトリにコピーして使う、プランや設計判断の記録などの一式）は、`templates list` で一覧し、`templates install` で導入し、`templates update` で手元の変更を残したまま更新できます。テンプレートが一緒に使うスキルとフックも、導入時に入ります（[docs/templates.md](docs/templates.md)）。

## Install / update

ローカル clone を開発しながら使う場合:

```powershell
uv tool install --editable tools/skill-tools
```

clone なしで GitHub `main` から導入・更新する場合:

```powershell
uv tool install --force "git+https://github.com/fdshg693/AI-tools.git#subdirectory=skill-tools"
```

`uv tool install` 済みの CLI は `skill-tools self-update` で最新の GitHub 版へ更新できます（[`skill-tools self-update --help`](docs/cli-reference.md#skill-tools-self-update) 参照）。版ごとに何が変わったかは [CHANGELOG.md](CHANGELOG.md) にあります。

スキルの更新で何が変わるかは、`skill-tools skills update --dry-run` が、変わったファイルと、スキルに `CHANGELOG.md` があれば間の版の内容を出します。本文の差分は `skill-tools skills diff <skill>` で見ます。

インストール後、グローバル設定ファイルを作成します。設定ファイルには埋め込み既定値が明記されるため、以後はこのファイルだけを編集すれば全プロジェクトの既定動作を変更できます。

```powershell
skill-tools config init
```

`OPENROUTER_API_KEY` は任意で、設定すると `index search` が意味検索も使います（無ければ語彙検索だけで動きます。[docs/index-and-search.md](docs/index-and-search.md)）。プロセスの環境変数で渡すか、ソース checkout から実行する場合だけ `tools/skill-tools/.env` に設定します。設定ファイルへ API key を書かないでください。プロセス環境変数が常に優先され、`site/skills-site/.env` や CWD の `.env` は読みません。

スキルなどの取得元を GitHub にする場合（`source` の `type: github`）は、環境変数 `GITHUB_TOKEN` も設定してください。未認証の GitHub API は 60 回/時までで、`index build` などで上限に達します。

## 利用記録の送信

スキル・フック・テンプレートの導入の記録と `feedback add` の本文（送信者の名前付き）を、開発者の収集 API へ送れます（プロジェクトのパスやファイルの中身は送りません）。**既定では送りません。** 協力してもらえるときは、グローバル設定に `telemetry: {enabled: true}` を書きます。送る内容と止め方は [docs/telemetry.md](docs/telemetry.md)。

## 最小の設定

設定はグローバル設定とプロジェクトの `skill-tools.yaml` を重ねて使います（層とマージの規則は [docs/configuration.md](docs/configuration.md)）。最小限、スキルの取得元（source）とインデックスの場所を書きます。

```yaml
source:
  type: local
  path: C:/src/ai

index:
  path: ~/.cache/skill-tools/skill-index.json
```

設定例は [skill-tools.yaml.example](skill-tools.yaml.example) を参照してください。

## コマンド

コマンドは `skill-tools <グループ> <動詞>` の形です（例外はグループをまたぐ `status`・`doctor`・`lock`・`self-update` だけ）。コマンドごとの挙動と例は `skill-tools <グループ> [<動詞>] --help` が正本で、全コマンド分を 1 枚にしたものが [docs/cli-reference.md](docs/cli-reference.md)（生成物）です。

| グループ      | 動詞                                                                            | 対象                                                                      |
| ------------- | ------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `skills`      | `list` `install` `installed` `update` `diff` `sync` `remove` `adopt` `upstream` | `ai-tools.yaml` に登録されたスキル                                        |
| `hooks`       | `list` `install` `installed` `update` `sync` `remove` `upstream`                | `repo-hooks.yaml` のエージェントフック                                    |
| `lock`        | （単独）                                                                        | `skill-tools.lock` の書き出し                                             |
| `store`       | `list` `update` `gc`                                                            | `--mode link` の共有ストア                                                |
| `tools`       | `list` `install` `reinstall`                                                    | `repo-tools.yaml` のツール                                                |
| `templates`   | `list` `install` `installed` `update` `diff` `remove`                           | `repo-templates.yaml` が指すテンプレート                                  |
| `index`       | `build` `search`                                                                | スキル・フック・ツール・テンプレートを横断する CLI 専用の検索インデックス |
| `notes`       | `list` `show`                                                                   | source にある、スキルについてのリポジトリごとのメモ                       |
| `status`      | （単独）                                                                        | 管理下のスキル・フック・テンプレートが最新か                              |
| `doctor`      | （単独）                                                                        | この端末に足りない設定                                                    |
| `projects`    | `list` `scan` `prune` `forget` `report`                                         | 管理しているプロジェクトの台帳とインストール数の集計                      |
| `config`      | `show` `explain` `init`                                                         | 解決済みの設定                                                            |
| `self-update` | （単独）                                                                        | skill-tools 自身の更新                                                    |
| `feedback`    | `add` `list` `resolve`                                                          | スキル・ツール・フック・テンプレートへのフィードバック                    |
| `proposals`   | `add` `list` `resolve`                                                          | 新しいスキルの登録の申請                                                  |

```powershell
skill-tools skills install alpha
skill-tools skills sync --dry-run
skill-tools status
skill-tools skills sync --help
```

通常利用では `--source` を毎回付けず、`skill-tools.yaml` に source を書いてください。`--source` / `--repo` / `--github-*` / `--index-path` は CI と移行用の override です。

## ドキュメント

- [CHANGELOG.md](CHANGELOG.md) — 版ごとの利用者向けの変更（0.8.4 以降）
- [docs/configuration.md](docs/configuration.md) — 設定の層・source・index・targets・`--global` の配置先・`install_skills`・fb・`repo-tools.yaml` の `description` locator
- [docs/cli-reference.md](docs/cli-reference.md) — 全コマンドの `--help` を 1 枚にした生成物（手編集しない。正本は `--help`）
- [docs/hooks.md](docs/hooks.md) — フックの配置先・登録ファイル・runner と `hooks` サブコマンド
- [docs/link-mode-and-store.md](docs/link-mode-and-store.md) — `--mode link` とストア
- [docs/bundle-policy.md](docs/bundle-policy.md) — バンドルコピーの除外/包含ポリシー
- [docs/index-and-search.md](docs/index-and-search.md) — 検索の対象（スキル・フック・ツール・テンプレート）・インデックスの鮮度ゲート・埋め込みの再利用・検索結果の形
- [docs/safety.md](docs/safety.md) — transaction・journal・manifest schema・終了コード・Run logs
- [docs/upstream.md](docs/upstream.md) — 配置先で直したスキル・フックを source へ書き戻す `upstream`（3 者比較・衝突・`--patch`）と、ツールを source で直接直す流れ（`tools reinstall`）
- [docs/proposals.md](docs/proposals.md) — 導入先で作ったスキルの登録の申請（`proposals`）と、登録する側・申請元の手順
- [docs/repo-notes.md](docs/repo-notes.md) — リポジトリごとのメモ（`repo-notes/`・`notes`）を使ってよい場面・書き方・棚卸し
- [docs/lockfile.md](docs/lockfile.md) — コミットできる lockfile `skill-tools.lock`・`skills sync --locked`・`skills installed --check-lock`
- [docs/templates.md](docs/templates.md) — テンプレートの導入・更新・衝突の解決と、その記録 `skill-tools.templates.lock`
- [docs/projects.md](docs/projects.md) — プロジェクト台帳（どのプロジェクトに入れたか）・操作の記録・`projects` サブコマンド・インストール数の集計（`projects report`）
- [docs/needs.md](docs/needs.md) — スキルが必要とする・テンプレートが同梱するスキル・フックの不足の判定と、操作ごとの扱い・`needs.skip`
- [docs/doctor.md](docs/doctor.md) — この端末に足りない設定のチェック（`doctor`）と、導入時の警告
- [docs/telemetry.md](docs/telemetry.md) — 利用記録の送信（同意のしかた・送るもの・送らないもの・止め方・手元の記録）と、届いたフィードバックを読む方法（`feedback list --cloud`）

## Development

```powershell
uv sync
uv run pytest tools/skill-tools/tests
uv run ruff check tools/skill-tools
uv tool install --editable tools/skill-tools --force
skill-tools --help
```
