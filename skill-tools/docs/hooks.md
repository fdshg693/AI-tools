# フック

[README](../README.md) に戻る。フックの配置先・登録ファイル・runner と `hooks` サブコマンドの挙動。トランザクションと journal は [safety.md](safety.md)。

フックのインストール先は `hooks:` で上書きできます（すべて任意）。

```yaml
hooks:
  default_agents: [claude, codex] # `hooks install` で --agent を省略したときの対象
  agents:
    claude:
      destination: .claude/hooks # フックファイルの配置先（プロジェクト相対）
      settings_file: project # project=.claude/settings.json / local=.claude/settings.local.json
    codex:
      destination: .codex/hooks
      global_destination: .codex/hooks # --global の配置先（ホーム相対）
  install: # `hooks sync` が揃える、エージェントごとの入れるフック id
    claude: [nested_agents_md, agent_sessions]
    codex: [nested_agents_md]
```

| agent       | 既定の配置先                   | 登録ファイル                                                                                      | 登録するコマンド                                                                    |
| ----------- | ------------------------------ | ------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| claude      | `.claude/hooks/`               | `.claude/settings.json`（`settings_file: local` で `.local`）                                     | `command` + `args`（`${CLAUDE_PROJECT_DIR}/<dir>/<file>`）                          |
| codex       | `.codex/hooks/`                | `.codex/hooks.json`                                                                               | `command`（`git rev-parse --show-toplevel` 基準）+ PowerShell 用 `commandWindows`   |
| cursor      | `.cursor/hooks/`               | `.cursor/hooks.json`（`version: 1`）                                                              | プロジェクトルート相対（matcher はエントリ内）                                      |
| antigravity | `.agents/hooks/`               | `.agents/hooks.json`（フック id をケバブケースにしたキー配下）                                    | プロジェクトルート相対。matcher があるイベントだけ `{matcher, hooks: [...]}` で包む |
| copilot     | `.github/hooks/agent-tooling/` | `.github/hooks/agent-tooling.json`（`version: 1`。`.github/hooks/` のほかのファイルには触れない） | プロジェクトルート相対の `type` + `command` に `cwd: "."`（matcher はエントリ内）   |
| kilo        | `.kilo/plugin/`                | なし                                                                                              | 配置だけで有効（TS プラグインが隣の Python を起動）                                 |

`--global` では次の場所を使います。`settings_file: local` と `destination` はプロジェクト専用で無視し、配置先は `hooks.agents.<agent>.global_destination`（ホーム相対）で変えられます。

| agent       | `--global` の配置先               | 登録ファイル                          | 登録するコマンド                                                                                                     |
| ----------- | --------------------------------- | ------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| claude      | `~/.claude/hooks/`                | `~/.claude/settings.json`             | `command` + `args`（配置したファイルの絶対パス。`uv-project` の `--project` もホームの絶対パス）                     |
| codex       | `~/.codex/hooks/`                 | `~/.codex/hooks.json`                 | 絶対パスを POSIX の `command` は `'...'`、PowerShell の `commandWindows` は `'...'`（`'` は `''`）で囲む             |
| cursor      | `~/.cursor/hooks/`                | `~/.cursor/hooks.json`                | `~/.cursor/` 相対（`hooks/<file>`）。配置先を `.cursor/` の外にしたときは絶対パス                                    |
| antigravity | `~/.gemini/config/hooks/`         | `~/.gemini/config/hooks.json`         | 絶対パスの `type` + `command`。キーはフック id のケバブケース。matcher があるイベントだけグループで包む              |
| copilot     | `~/.copilot/hooks/agent-tooling/` | `~/.copilot/hooks/agent-tooling.json` | 絶対パスの `type` + `command`（`cwd` なし）。`COPILOT_HOME` には追従しない（使うなら `global_destination` で変える） |
| kilo        | `~/.config/kilo/plugin/`          | なし                                  | 配置だけで有効                                                                                                       |

- 絶対パスはインストール時に1回だけ計算してエントリに書きます（パスは `/` 区切り）。Windows で入れた Codex のエントリは POSIX 側の `command` にも Windows のパスが入ります。ホームの場所が変わったら `hooks update --global` で入れ直します。
- `distributable: false` のフックは `--global` では常に終了コード `2` です。ユーザー全体の場所が無いエージェントを `--agent` で指定したときも終了コード `2`、`hooks.default_agents` 経由なら警告して飛ばします。
- **`~/.claude/settings.json` は実行中の Claude Code 自身も書き換えます。** skill-tools は登録ファイルを書く直前に読み直し、読んでから内容が変わっていれば何も書かずに終了コード `4` で止まります。Claude Code を閉じてから実行し、ファイル全体が整形し直されるので先に `--dry-run` で確認してください。
- **Copilot のリポジトリのフックは、フォルダーを信頼するまで走りません。** `copilot -p` で試すときは `--trust-folder` を付け、リポジトリルートから起動します（サブディレクトリから起動すると `--trust-folder` はそのディレクトリしか信頼せず、ルートの `.github/hooks/` は読まれません）。`.github/hooks/agent-tooling.json` と `.github/hooks/agent-tooling/` は Copilot cloud agent も読むので、コミットせず `.gitignore` に入れます。プロジェクトに copilot を入れると `hooks install`／`update` がこの注意を警告として出します。
- プロジェクトと `--global` の両方に同じフックを入れると二重に発火します。二重発火の警告は1つの登録ファイルの中しか見ないので、この組み合わせは検出しません。どちらか一方に入れてください。

カタログの `runner` が `python` なら `python <file>`（Windows）または `python3 <file>`（それ以外）、`uv-script`（PEP 723）なら `uv run --script <file>`、`uv-project` なら `uv run --project <project root> <file>` で起動します。Python の起動名は `hooks install`／`hooks update` を実行した OS で決まり、登録ファイルに OS 別の欄を持つ Codex だけは常に POSIX 側 `python3`・`commandWindows` 側 `python` の両方を書きます。別の OS へ移ったら、その端末で `hooks update` すると古い登録（manifest の hash で特定）が消えて新しい起動名で登録し直されます。

### ファイルが無いとき

Python と uv は、起動するファイルが無いと終了コード `2` で終わります。Claude Code・Codex・Cursor はこれを拒否とみなし、Copilot の `preToolUse` は `0` 以外をすべて拒否するので、フックのファイルが消えると対象のツールがすべて止まります。カタログの `onError` が `pass` のフックでは、これを避ける形で登録します。

| agent       | macOS・Linux                                                                           | Windows                                                |
| ----------- | -------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| claude      | ファイルを確かめてから起動する Python のコードを `args` の `-c` で渡す（無ければ `1`） | 同じ                                                   |
| codex       | 末尾に `\|\| exit 1`                                                                   | 変えない（`powershell -Command` が `2` を `1` にする） |
| cursor      | 末尾に `\|\| exit 1`                                                                   | `python -c "<確かめるコード>" <file>`（無ければ `1`）  |
| copilot     | 末尾に `\|\| exit 0`（失敗は debug のログにだけ残る）                                  | `python -c "<確かめるコード>" <file>`（無ければ `0`）  |
| antigravity | 変えない（`0` 以外でも止まらない）                                                     | 変えない                                               |

- `onError: deny` のフックは、止めるのが目的なのでこの形にしません。`onError` の無い版 1 のカタログでは、どちらか分からないので今までのコマンドのままです。
- 版 2 のカタログから claude に登録するエントリには、`onError` に関係なく `"bash": "exit 0"` と `"powershell": "exit 0"` が付きます。GitHub Copilot CLI も `.claude/settings.json` のフックを動かしますが、`args` を捨てて `python3` だけを起動し、失敗してツールを拒否するためです。Claude Code はこの 2 つのキーを無視します。

## `hooks` サブコマンド

- `hooks list` は source の `repo-hooks.yaml` → `catalog.json` を読み、`hook id<TAB>agents<TAB>summary` の3列を標準出力へ、解決済み source を stderr へ出します。副作用はありません。GitHub source では、この 2 ファイルのあるリポジトリの書庫だけをダウンロードします。`repo-hooks.yaml` が無い source は「フック0件」（`(no hooks)`）で、エラーにしません。`distributable: false`（このリポジトリ構造が前提のフック）は既定で表示せず、`--all` で summary 末尾に `(not distributable)` を付けて表示します。`--agent claude|codex|cursor|antigravity|copilot|kilo` でそのエージェント向けのフックだけに絞り、`--json` では `{id, description, distributable, requiresTools, agents}` の配列（`agents` は `--agent` 指定時その1つだけ、ファイルパスは source 相対）を出します。カタログの検証は厳格で、未知キー・不正なパス・カタログが参照するのに source に無いファイルは終了コード `2` で止まります。フックカタログはスキルのカタログと独立しており、壊れていても `skills list` / `skills install` などスキル系コマンドには影響しません。
- `hooks install [--agent a,b] <hook-id>...` は選んだフック×エージェントごとに、(1) カタログの配布ファイルを配置先へコピー、(2) seed 設定（`config/<id>.yaml` 等）を**未存在時だけ**配置、(3) 登録ファイルへエントリを追加、(4) manifest へ記録、を1トランザクションで行います。`--agent` 省略時は `hooks.default_agents`、それも無ければ終了コード `2`。フックが一部の agent に非対応ならその agent を警告して飛ばし、どれにも対応しなければエラーです。配置先に manifest 管理外の同名ファイルがあれば `--overwrite` 無しでは止まり、同じフック×エージェントが既に管理下なら `hooks update` を案内して止まります。`--dry-run` は配置・登録予定を `would install` / `would seed` / `would register` で表示するだけです。
  - そのフックを必須とするスキルが入っていなければ、名前と導入コマンドを知らせます。逆に `skills install` は、スキルが必須とするフックをここと同じ手順で入れます（[needs.md](needs.md#skills-install)）。
  - `distributable: false` のフックは、local source のパスがプロジェクトルート（既定は CWD、`--project-dir` で変更）と同じとき、つまりそのリポジトリ自身への自己インストールでだけ入れられます（それ以外と `--global` は終了コード `2`）。
  - `requiresTools` のツールが PATH に無ければ、`skill-tools tools install <name>` を案内する警告を出して続行します。
  - 登録ファイルに manifest 管理外で同じフックファイルを実行するエントリがあれば「二重発火し得る」と警告します（自動削除はしません）。
  - GitHub source からも入れられます（配布物は commit 済みの generated ファイルで、コマンドは実行しません）。
- 登録ファイルの編集は skill-tools が追加したエントリだけが対象です。追加エントリの正規化 JSON の SHA-256 を manifest に記録し、remove/update はその hash と一致するエントリだけを消します。Claude/Codex は同じ event・matcher のグループがあればその `hooks[]` 末尾に追記し、無ければグループを新設します。削除で空になったグループ・event キー・ファイルは消します。利用者自身のエントリの順序・内容と未知キーは保持しますが、**ファイル全体をインデント2の JSON で書き直すため整形差分が出ます**。コメント付き（JSONC）など JSON として読めない登録ファイルは編集せずエラーで止まります。
- `hooks installed [--json]` は manifest の `hooks` 記録を `hook_id<TAB>agent<TAB>install_dir<TAB>registered_in<TAB>source` で一覧します（source・network 不要）。
- `hooks update [<hook-id>...] [--agent a,b]` は同じ source identity の記録だけを、旧エントリの削除と新エントリの追加を1トランザクションにして更新します（配置先は記録どおり、登録ファイルは現在の設定に従う）。変更の無いものは `unchanged` と表示します。source 切替の拒否・カタログから消えたフックの保持はスキルの `skills update` と同じです。`hooks remove [<hook-id>...] [--agent a,b]` は source・config 不要で、記録されたファイルと登録エントリだけを消します。どちらも選択子なしなら全管理フックが対象です。
- `hooks sync [--dry-run] [--overwrite] [--force] [--update | --no-update]` は設定の `hooks.install.<agent>` を「入れたいフックの一覧」として、管理フックをそれに揃えます。列挙されていて未管理のものを `hooks install` と同じ手順で入れ、manifest にあって列挙から外れたもの（列挙に無いエージェントの分も含む）を `hooks remove` と同じ手順で消します。どちらも 1 トランザクションです。入っているスキルが必須とするフックと、導入済みのテンプレートが同梱するフックは、列挙に無くても消しません（[needs.md](needs.md)）。既定ではすでに管理下のフックは触りません（中身の更新は `hooks update`）。`--update`（または設定 `sync.update: true`）を付けると、列挙に残っている管理フックも `hooks update` と同じく入れ直し、削除・更新・追加を 1 トランザクションで行います。source が設定と違うフックは警告して飛ばします。`--update` のときの `--force` は、消すフックに加えて更新するフックの drift にも効きます。`--no-update` で設定を打ち消せます。`hooks.install` が無い・空のときは終了コード `2` です。`--overwrite` は新しく入れるフックに、`--force` は消すフックの drift に効きます。`--global` でも使え、そのときはユーザー全体の場所が無いエージェントを警告して飛ばします。リポジトリでは入れるフックの一覧を gitignore した設定ファイルに書き、コミットするのはサンプルだけにする、という使い方を想定しています。
- `hooks update` / `hooks sync` に `--all-projects` を付けると、[プロジェクト台帳](projects.md)の全スコープへ順に実行します（`hooks.install` が空のスコープは飛ばす）。詳細は [projects.md](projects.md#全スコープへの操作--all-projects)。
- `hooks update` / `hooks remove` は既定で drift（配置ファイルの変更・欠落、登録エントリの手編集・削除）があれば中止します。`--force` は変更されたフックファイルを置換・削除し、見つからない登録エントリは警告してスキップします。seed 設定は利用者が編集する前提なので hash 追跡せず、`remove` でも消しません。
- `hooks upstream [<hook-id>...] [--agent a,b] [--dry-run] [--force] [--patch [FILE]]` は、配置先で直したフックのファイルを、そのファイルの元になったソース（agent-tooling の `scenarios/`・adapter・共通モジュール）へ書き戻します。配布ファイルは複数のソースをまとめたビルド成果物なので、配置先と source の配布ファイル（`generated/<agent>/<file>`）の差分を、カタログと同じディレクトリの `sourcemap.json` で元のソースの行へ対応させて当て、`sourcemap.json` の `build`（続けて `check`）を source ルートで実行して配布ファイルを作り直します。作り直した配布ファイルが配置先と一致したときだけ成功とし、manifest のハッシュを付け直すので、次の `hooks update` は drift で止まりません。一致しない・ビルドが失敗したときは、元のソースを戻してもう一度ビルドし、終了コード `4` で止まります。git のコミットはしません（ソースと `generated/` を一緒にコミットします）。スキル・ツールと合わせた流れ（書き戻せないときの `--patch`、書き戻した後にやること）は [upstream.md](upstream.md) にまとめています。
  - 3 者比較の考え方は `skills upstream` と同じです。source の配布ファイルがインストール後に変わっていれば衝突として何も書きません（`--force` で今のソースに当てます）。配置先が source と同じファイルは記録を付け直すだけです。
  - ビルダーが書いた行（まとめた import、印、Copilot のガード）への変更、`sourcemap.json` が無いカタログ、2 つのコピーが同じ行を別々に変えたものは書き戻せず、終了コード `4` で `--patch` を案内します。
  - ビルドは source のコマンドを実行するので、要るツール（`just`・`uv`）が PATH に無ければ終了コード `4` です。`generated/` に未コミットの変更があるときも、ビルドで上書きしないよう止まります。
  - 登録エントリの手編集（`.claude/settings.json` の timeout など）は書き戻さず `skip: ... registration edited` と出します。source の `scenarios/<id>/hook.yaml` を直してください。seed ファイル・配置先で消したファイル・`distributable: false` のフックは対象外です。
  - 書き戻せるのは設定中の local source から入れたフックだけです（別の source・GitHub source は終了コード `3`）。作り直しで同じフックの他エージェント向けのファイルも変わるので、それらと他のプロジェクトには `hooks update` で取り込みます。
  - `--patch` は何も書かず、元のソースのパス（source ルート相対）に読み替えた git 形式の差分を出します。対応できなかった変更は配布ファイルのパスのまま `# skill-tools:` の行を付けて残します。インストール後に source 側の配布ファイルが変わっていたファイルは `base unavailable` として外します。
