# skill-tools

- 関連スキル
  - **tools\_plugin\my-tools\skills\skill-tools-cli\SKILL.md**
  - **maintenance\plugin\skills\discovering-skills\SKILL.md**

> 詳細は [docs/](docs/)（GitHub: <https://github.com/fdshg693/AI-tools/tree/main/skill-tools/docs>）。新しいコマンド・設定の説明は該当する docs/ のページに書き、この README には代表例だけを足す。

`skill-tools` は、`ai-tools.yaml` に登録された Agent Skill の一覧・配置・検索を一つの CLI にまとめたツールです。`maintenance/plugin/` のような未登録領域は対象にしません。目的別の組み合わせは `repo-workflows.yaml` の read-only catalog で確認できます。スキルの取得元（ローカル clone または GitHub）と CLI 専用インデックスの場所は、実行時の CWD から推測せず、設定ファイルで明示します。

source の SSOT yaml（`ai-tools.yaml`・`repo-tools.yaml`・`repo-workflows.yaml`・`repo-hooks.yaml`）は `registry/<name>` を先に探し、無ければ source ルートの `<name>` を読みます。yaml 内のパスはどちらでもリポジトリルート相対です。

同じ source（設定中の `source`）の `repo-tools.yaml` に登録された `tools/` 配下の first-class CLI ツールも、`tools list` で列挙し `tools install` でインストールコマンドを実行できます。`release` の値はここでは参照しません（タグ+GitHub Release の対象判定は別の関心事で、全エントリが列挙・インストール対象です）。

同じ source の `repo-hooks.yaml` が指すフックカタログ（agent-tooling が生成する `catalog.json`）から、Claude Code / Codex / Cursor / Antigravity / GitHub Copilot / Kilo 向けのエージェントフックを `hooks list` で一覧し、`hooks install` でプロジェクト（既定は CWD、`--project-dir` で変更）またはユーザー全体（`--global`）へファイル配置と登録ファイル（`.claude/settings.json` / `.codex/hooks.json` 等）へのエントリ追加まで行えます。`hooks installed` / `hooks update` / `hooks remove` はスキルと同じ manifest で管理します。

## Install / update

ローカル clone を開発しながら使う場合:

```powershell
uv tool install --editable tools/skill-tools
```

clone なしで GitHub `main` から導入・更新する場合:

```powershell
uv tool install --force "git+https://github.com/fdshg693/AI-tools.git#subdirectory=skill-tools"
```

`uv tool install` 済みの CLI は `skill-tools self-update` で最新の GitHub 版へ更新できます（[`self-update`](docs/commands.md#self-update) 参照）。版ごとに何が変わったかは [CHANGELOG.md](CHANGELOG.md) にあります。

インストール後、グローバル設定ファイルを作成します。設定ファイルには埋め込み既定値が明記されるため、以後はこのファイルだけを編集すれば全プロジェクトの既定動作を変更できます。

```powershell
skill-tools config init
```

`OPENROUTER_API_KEY` はプロセスの環境変数で渡すか、ソース checkout から実行する場合だけ `tools/skill-tools/.env` に設定します。設定ファイルへ API key を書かないでください。プロセス環境変数が常に優先され、`site/skills-site/.env` や CWD の `.env` は読みません。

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

## よく使うコマンド

コマンドは `skill-tools <グループ> <動詞>` の形です（例外はグループをまたぐ `status`・`lock`・`self-update` だけ）。`skill-tools --help` では「install & manage」「browse the source」「state & setup」「feedback」のまとまりで表示されます。全例とコマンドごとの詳細な挙動は [docs/commands.md](docs/commands.md)。

```powershell
skill-tools config show
skill-tools config explain alpha
skill-tools skills list
skill-tools skills install alpha
skill-tools skills install self
skill-tools skills installed
skill-tools skills update --dry-run
skill-tools skills remove alpha --dry-run
skill-tools skills sync --dry-run
skill-tools skills installed --unmanaged
skill-tools skills adopt --all --dry-run
skill-tools skills sync --update
skill-tools lock
skill-tools skills sync --locked
skill-tools skills install --global alpha
skill-tools skills install --mode link alpha
skill-tools hooks list
skill-tools hooks install --agent claude nested_agents_md
skill-tools tools list
skill-tools tools install aim tav
skill-tools index build
skill-tools index search --query "ローカルでベクトル検索したい"
skill-tools feedback add alpha --text "検索結果の並びが期待と違った"
skill-tools feedback list alpha
skill-tools feedback resolve <path> --as fixed --fixed-in 0.16.0
skill-tools status
skill-tools skills update --all-projects --dry-run
skill-tools projects list
skill-tools projects report
skill-tools self-update
```

通常利用では `--source` を毎回付けず、`skill-tools.yaml` に source を書いてください。`--source` / `--repo` / `--github-*` / `--index-path` は CI と移行用の override です。

## ドキュメント

- [CHANGELOG.md](CHANGELOG.md) — 版ごとの利用者向けの変更（0.8.4 以降）
- [docs/configuration.md](docs/configuration.md) — 設定の層・source・index・targets・`--global` の配置先・`install_skills`・fb・`repo-tools.yaml` の `description` locator
- [docs/commands.md](docs/commands.md) — コマンドごとの詳細な挙動（スキル・ストア・workflow・ツール・検索・状態（`status`）・設定・`projects`・`feedback add` / `feedback list` / `feedback resolve`）
- [docs/hooks.md](docs/hooks.md) — フックの配置先・登録ファイル・runner と `hooks` サブコマンド
- [docs/link-mode-and-store.md](docs/link-mode-and-store.md) — `--mode link` とストア
- [docs/bundle-policy.md](docs/bundle-policy.md) — バンドルコピーの除外/包含ポリシー
- [docs/index-and-search.md](docs/index-and-search.md) — インデックスの鮮度ゲート・埋め込みの再利用・検索
- [docs/safety.md](docs/safety.md) — transaction・journal・manifest schema・終了コード・Run logs
- [docs/lockfile.md](docs/lockfile.md) — コミットできる lockfile `skill-tools.lock`・`skills sync --locked`・`skills installed --check-lock`
- [docs/projects.md](docs/projects.md) — プロジェクト台帳（どのプロジェクトに入れたか）・操作の記録・`projects` サブコマンド・インストール数の集計（`projects report`）

## Development

```powershell
uv sync
uv run pytest tools/skill-tools/tests
uv run ruff check tools/skill-tools
uv tool install --editable tools/skill-tools --force
skill-tools --help
```
