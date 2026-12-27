# 設定

[README](../README.md) に戻る。設定の層・source・index・targets・global 配置先。フックの設定は [hooks.md](hooks.md)、`--mode link` とストアは [link-mode-and-store.md](link-mode-and-store.md)。

通常の設定は次の順でマージされます（後の層が優先されます）。

1. 組み込み既定値（GitHub `fdshg693/ai@main` と OS のキャッシュ領域）
2. グローバル設定（`%APPDATA%/skill-tools/skill-tools.yaml` または XDG 設定ディレクトリ）
3. プロジェクトの `skill-tools.yaml`（プロジェクト固有の上書き）。`--project-dir` を指定したときはそのディレクトリの、指定しないときは実行 CWD の `skill-tools.yaml` を読みます。どちらも無ければ読みません。`--project-dir` 指定時に CWD の yaml へ戻ることはありません（指定先を開いたときの設定と、入れた内容がずれないようにするため）

`--global` を指定したときは 1 と 2 だけを使い、プロジェクトの `skill-tools.yaml` は CWD のものも含めて読みません（どこから実行しても同じ結果にするため）。

`--config` と `SKILL_TOOLS_CONFIG` は明示的な単一設定ファイルとして扱い、上記のグローバル/プロジェクトのマージを行いません。`--project-dir` と併用したときも指定先の `skill-tools.yaml` は読まず、`config show` が `config.project: ... (not read: explicit config file)` と出します。プロジェクトの設定が無い場合はグローバル設定を使います。グローバル設定が削除されていても、埋め込み既定値で動作しますが、`config show` が警告を表示します。

CWD は「プロジェクトのルート（既定は CWD、`--project-dir` で変更）」の既定値としてだけ使い、カタログのリポジトリ位置の推測には使いません。source と index は設定に書いた値を解決します。

```yaml
source:
  type: local
  path: C:/src/ai

index:
  path: ~/.cache/skill-tools/skill-index.json

# Feedback directory. Omit to use the checkout's fb/ or the OS cache.
fb:
  path: ~/.cache/skill-tools/fb

# Canonical ID that `skills install self` expands to (the default is shown).
self_skill: tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md

# Optional named install targets. Select one or more with `skills install --target`.
targets:
  claude:
    destination: .claude/skills
  agents:
    destination: .agents/skills
skills:
  skills/plugins/coding/skills/testing/SKILL.md:
    destination: .agents/skills
    destinations:
      agents: .agents/custom-skills
```

## 配置先の解決

スキルの配置先（`<配置先>/<スキル名>`）は、次の順で最初に見つかったキーで決まります。キーの名前は `config explain` と `skills install --dry-run` の表示と同じです。

| 場面                          | 解決順（左が優先）                                                                                                            |
| ----------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| プロジェクト・`--target t`    | `skills.<id>.destinations.<t>` → `targets.<t>.destination` → `skills.<id>.destination` → 組み込み既定 `.claude/skills`        |
| プロジェクト・`--target` 省略 | `skills.<id>.destination` → 組み込み既定 `.claude/skills`                                                                     |
| `--global`・`--target t`      | `targets.<t>.global_destination` → `targets.<t>.destination` → `global_destination` → 組み込み既定 `.claude/skills`（下の節） |
| `--global`・`--target` 省略   | `global_destination` → 組み込み既定 `.claude/skills`                                                                          |

- `targets.<t>.destination` は名前付き target の配置先です。`skills install --target claude,agents` のように 1 つのスキルを複数の場所へ入れるときに使います。
- `skills.<id>.destinations.<t>` は、そのスキルだけ `--target <t>` の配置先を変えます。`<t>` は `targets:` にある名前でなければなりません（無ければ `ConfigError`）。
- `skills.<id>.destination` は、**`--target` を省いたときの**そのスキルの配置先です。`--target` 省略時にスキル個別の配置先を書く手段はこのキーだけなので、`destinations.<t>` の旧形式ではなく、別の場面のためのキーです（非推奨ではありません）。`--target` 省略で入れた entry は manifest の `target` が `null` になり、名前付き target で入れた entry とは別物として管理されます。
- `skills.<id>.destination(s)` はプロジェクト専用で、`--global` では読みません。
- どの層（組み込み既定・グローバル設定・プロジェクトの `skill-tools.yaml`、または単一ファイルの `--config`）に書いたキーも同じ規則で解決します。層のマージは後の層が優先です。

### 解決の経緯を確かめる（`config explain`）

```powershell
skill-tools config explain alpha                 # --target 省略と、設定にある全 target
skill-tools config explain --target agents alpha # 指定した target だけ
skill-tools config explain --global alpha        # --global の配置先
skill-tools config explain                       # スキル個別の設定が無いスキルと、設定があるスキル
```

各スキル・各 target について、配置先と「どの層のどのキーで決まったか」を出します。

```text
scope: project C:\src\proj
layers (later wins):
  built-in default
  global config: C:\Users\me\AppData\Roaming\skill-tools\skill-tools.yaml
  project config: C:\src\proj\skill-tools.yaml
skill: plugins/one/skills/alpha/SKILL.md (alpha)
  (no --target)	moved/alpha	from skills.plugins/one/skills/alpha/SKILL.md.destination in project config C:\src\proj\skill-tools.yaml
    managed at .claude/skills/alpha (recorded install path; skills update keeps it, a new install uses the path above)
  agents	.agents/skills/alpha	from targets.agents.destination in global config C:\Users\me\AppData\Roaming\skill-tools\skill-tools.yaml
```

- `--config` / `SKILL_TOOLS_CONFIG` のときは層をマージしないので、`config file: <path> (single file; ...)` の 1 層だけを出します。`--global` では `project config: not read (--global)` と出し、設定にあるスキル個別のキーを `ignored with --global: ...` として列挙します。
- `managed at` は manifest に記録済みの entry の場所です。`skills update` は記録の場所を使うので、設定を変えても既存の entry は動きません。設定の配置先と違うときは括弧書きで差を示します。新しい場所へ移すには `skills remove` してから `skills install` します。
- `skills install --dry-run`（`skills sync --dry-run` の install 行も）は、各行の末尾に決め手のキーを `(from targets.agents.destination)` のように添えます（層まで見るときは `config explain`）。実際の install の出力は変わりません。

### 効かない組み合わせの警告

設定を読むときに、正しい形だが配置先を決めることがない書き方を `warning:` で知らせます（終了コードは変わりません）。

- プロジェクトの `skill-tools.yaml` の `global_destination` / `targets.<t>.global_destination`。`--global` はプロジェクトの設定を読まないので効きません。グローバル設定に書きます（`--config` の単一ファイルは `--global` でも読むので警告しません）。
- `destination` も `destinations` も無い `skills.<id>`。

警告ではなくエラーになる書き方もあります。`skills.<id>.destinations.<t>` の `<t>` がどの `targets` にも無いときは、`ConfigError`（終了コード `2`）で止まります（`skill destinations reference unknown targets: ...`）。target 名の打ち間違いを見逃さないためです。

## `--global` の配置先

`--global` でユーザー全体の場所（ホーム配下）へ入れるときの配置先は、ホーム相対の別の解決順で決まります。

```yaml
# --target を省略した --global の配置先（既定 .claude/skills）
global_destination: .claude/skills
targets:
  claude:
    destination: .claude/skills # global_destination が無ければ --global でもこの値
  antigravity:
    destination: .agents/skills
    global_destination: .gemini/config/skills # プロジェクトとユーザーで相対パスが違う target だけ書く
```

解決順は `targets.<name>.global_destination` → `targets.<name>.destination` → トップレベル `global_destination` → `.claude/skills` です（`--target` 省略時はトップレベル `global_destination` → `.claude/skills`）。`skills.<canonical-id>.destination(s)` はプロジェクト専用の上書きで、`--global` では使いません。値は `destination` と同じく安全な相対パスだけを受け付けます。`CLAUDE_CONFIG_DIR` などエージェント側の環境変数は見ないので、場所を変えている場合は `global_destination` を書きます。

`--global` の manifest・journal はホームの `.skill-tools/` ではなく、`SKILL_TOOLS_HOME/global`、無ければ Windows は `%LOCALAPPDATA%\skill-tools\global`、それ以外は `$XDG_STATE_HOME/skill-tools/global`（既定 `~/.local/state/skill-tools/global`）に置きます。index と違いキャッシュ領域ではないので、キャッシュを消してもグローバルに入れたスキルの管理情報は残ります。`config show --global` が `scope.state_dir` に場所を出します。

`self_skill` は `skills install self` の展開先で、空でないリポジトリ相対パスです（絶対パスと `..` は不可）。`skills:` の中には置きません（`skills:` のキーは配置先上書き用の canonical ID だからです）。設定ロード時にファイルの存在は確認せず、実在は install 時にカタログから探します。見つからなければ `skill not found` で終了コード `2` になります。`config show` は解決済みの値を `self_skill:` に出し、`config init` が書くファイルにも既定値を明記します。

`skills sync` が揃える「入れたいスキル」の一覧はトップレベルの `install_skills:` に書きます。要素は `skills install` と同じ選択子（canonical ID・一意なスキル名・`self`）です。`skills:` の下に置かないのは、`skills:` のキーが配置先上書き用の canonical ID だからです。グローバルとプロジェクトの両方に書いたときは、`hooks.install.<agent>`（[hooks.md](hooks.md)）と同じくプロジェクトの一覧がグローバルの一覧を丸ごと置き換えます（連結しません）。

```yaml
install_skills:
  - self
  - skills/plugins/coding/skills/review/SKILL.md
  - gh-pr
```

`source.type` は `local` または `github` だけです。`config init` が作成するグローバル設定では、source と index の既定値も省略せずに記載します。インデックスの既定保存先は Windows では `%LOCALAPPDATA%\skill-tools\skill-index.json`、XDG では `$XDG_CACHE_HOME/skill-tools/skill-index.json`、それ以外は `~/.cache/skill-tools/skill-index.json` です。`SKILL_TOOLS_HOME` または `index.path` で上書きできます。

使い方のフィードバック（`feedback add`）の保存先は `fb.path` です。checkout または editable install（隣に `pyproject.toml` がある）では `<skill-tools プロジェクト>/fb`、wheel などで `pyproject.toml` が同梱されないときは OS キャッシュ領域の `skill-tools/fb`（`SKILL_TOOLS_HOME` を含む）が既定です。優先順は環境変数 `SKILL_TOOLS_FB_DIR`、設定の `fb.path`、既定値です。設定ファイル内の相対パスは、その設定ファイルのあるディレクトリ基準で解決します（`index.path` と同じ）。実行ログの `logs/` とは別のディレクトリです。

既定の保存先は全プロジェクトで共通です。FB ファイルの `from` に、書いたリポジトリの [`repo_id`](#repo_id) が残るので、`feedback list --from .` で今いるリポジトリの分だけを見られます。新しいスキルの申請（[proposals.md](proposals.md)）も、このフォルダの `proposals/` に入ります。

`source.type: local` のファイル一覧は `git ls-files --cached --others --exclude-standard` で取得します。チェックアウト済みのサブモジュールは、その中でも同じ `git ls-files` を実行し、サブモジュールのパスの下のファイルとして数えます（未初期化のサブモジュールの中身は見えません。アンブレラでは `just sub-init` を先に実行します）。対象が git 管理下でない（`.git` が無い、git が使えない等）場合はディレクトリ走査へフォールバックし、その際は `.git` / `.venv` / `venv` / `node_modules` / `__pycache__` / `.mypy_cache` / `.pytest_cache` / `.ruff_cache` / `.tox` / `.codegraph` / `.pnpm-store` / `.turbo` / `.next` / `.astro` を除外します。フォールバックは gitignore を解釈しないため、fingerprint 計算（`index build` など）が git 管理下より遅くなります。`config show` は fingerprint を再計算しません。

## グローバル設定だけで読むキー

`projects.record`（真偽値、既定 `true`）は、管理操作のたびにプロジェクト台帳 `projects.json` とイベント記録 `events.jsonl`（どちらも `SKILL_TOOLS_HOME`、無ければ `%LOCALAPPDATA%\skill-tools` / `$XDG_STATE_HOME/skill-tools`）へ書くかどうかです。台帳とイベントの中身・`projects` コマンドは [projects.md](projects.md)。`false` で記録しません。環境変数 `SKILL_TOOLS_PROJECTS_DISABLE=1` は設定より優先して記録を止めます。`config show` が `projects.record: true (default)` のように値と根拠（`default` / `global config` / `SKILL_TOOLS_PROJECTS_DISABLE`）を出し、`config init` が書くファイルにも既定値を明記します。

```yaml
projects:
  record: false
```

`telemetry`（`enabled`・`user`・`endpoint`・`fetch_feedback`・`my_installs`）は、利用記録を収集 API へ送るかどうかと、付けるユーザー名・送信先、`feedback list` で届いたフィードバックも読むかどうかと、そのうち自分のものとみなす端末です。**既定では送らず**、`enabled: true` を書いたときだけ送ります。`user` を書かないと、フィードバックには Git の名前が付きます（`user: ""` で匿名）。送る内容・止め方・環境変数は [telemetry.md](telemetry.md)。`config show` が `telemetry.enabled: false (default)` のように値と根拠を出します。旧版が止まらないよう、`config init` はこのキーを書き出しません。

```yaml
telemetry:
  enabled: true
```

`doctor`（`profile`・`skip`）は、`skill-tools doctor` と導入時の警告がこの端末で何を調べるかです。`--config`・`SKILL_TOOLS_CONFIG` を使っても、グローバル設定のファイルから読みます。書き方は [doctor.md](doctor.md#端末側の設定)。`config show` が `doctor.profile`・`doctor.skip` を出し、`config init` はこのキーを書き出しません。

この 3 つのキーは**グローバル設定でだけ**読みます。プロジェクトの `skill-tools.yaml`・`--config`・`SKILL_TOOLS_CONFIG` に書いた `projects:`・`telemetry:`・`doctor:` は警告を出して無視します。設定のトップレベルの未知のキーは `ConfigError`（終了コード `2`）になるので、この版で足したキーをコミットされ得るプロジェクトの設定に書くと、旧版の skill-tools がそのプロジェクトで全コマンドを止めてしまうためです。

| キー                       | 足した版 | 旧版での扱い                                                                                       |
| -------------------------- | -------- | -------------------------------------------------------------------------------------------------- |
| `projects.record`          | 0.9.0    | グローバル設定にあると旧版は全コマンドが終了コード `2`。旧版に戻すときはグローバル設定から消す     |
| `lockfile`                 | 0.10.0   | プロジェクトの設定にでも書けるキー（下記）。書いたプロジェクトでは旧版の全コマンドが終了コード `2` |
| `telemetry`                | 0.20.0   | グローバル設定にあると旧版は全コマンドが終了コード `2`。旧版に戻すときはグローバル設定から消す     |
| `telemetry.fetch_feedback` | 0.35.0   | グローバル設定にあると旧版は全コマンドが終了コード `2`。先に skill-tools を更新してから書く        |
| `telemetry.my_installs`    | 0.47.0   | グローバル設定にあると旧版は全コマンドが終了コード `2`。先に skill-tools を更新してから書く        |
| `doctor`                   | 0.21.0   | グローバル設定にあると旧版は全コマンドが終了コード `2`。先に skill-tools を更新してから書く        |
| `needs`                    | 0.28.0   | プロジェクトの設定にでも書けるキー（下記）。書いたプロジェクトでは旧版の全コマンドが終了コード `2` |
| `repo_id`                  | 0.37.0   | プロジェクトの設定に書くキー（下記）。書いたプロジェクトでは旧版の全コマンドが終了コード `2`       |
| `repo_notes`               | 0.44.0   | プロジェクトの設定にでも書けるキー（下記）。書いたプロジェクトでは旧版の全コマンドが終了コード `2` |
| `sync.update`              | 0.11.0   | プロジェクトの設定にでも書けるキー（下記）。書いたプロジェクトでは旧版の全コマンドが終了コード `2` |

## repo_id

`repo_id` は、プロジェクトのリポジトリを指す名前です。clone や worktree の場所、端末が違っても同じ値になります。試験的な機能で、形は今後変わることがあります。

書かなければ `origin` の URL から作ります。github.com なら `owner/repo`、ほかのホストなら `host/owner/repo` で、すべて小文字です。https と ssh で同じ値になり、URL のユーザー名・トークン・ポートは入りません。サブモジュールの中では、サブモジュールの `origin` を使います。`origin` が無い、ローカルのパスを指す、使えない文字を含むときは「無し」になります。

```yaml
repo_id: example/my-app
```

- 書くのは、`origin` が無い・fork で値が変わる・ssh の `Host` の別名を使っている・本当の名前を出したくない、などのときです。`/` で区切った 2 つ以上の要素で書き、使える文字は英数字と `.`・`_`・`-` です（大文字は小文字にします）。
- 読むのは、プロジェクトの `skill-tools.yaml` と `--config`・`SKILL_TOOLS_CONFIG` のファイルだけです。全プロジェクトが同じ名前になるのを防ぐため、グローバル設定に書くと終了コード `2` で止まります。
- ほかの設定と同じく、プロジェクトのルートで実行したときだけ効きます。サブフォルダで実行すると `skill-tools.yaml` を読まず、`origin` から作った値になります。
- `config show` が `repo_id: owner/repo (origin)` のように、値と根拠を出します。

## repo_notes

スキルのフォルダの `repo-notes/<repo_id>/` には、そのリポジトリで使って分かったこと（リポジトリごとのメモ）が Markdown で入っていることがあります。`skills install` などは、既定では自分の [`repo_id`](#repo_id) の分だけを入れます。ほかのリポジトリの分も入れるときに `repo_notes.include` を書きます。メモを使ってよい場面と書き方は [repo-notes.md](repo-notes.md)。試験的な機能です。

```yaml
repo_notes:
  include:
    - example/other-app # ほかのリポジトリの repo_id。"*" は全部
```

- 変えた後は、次の `skills update` でメモが増減します（`repo note added:` のように、スキル本体の変更と分けて出ます）。メモだけの変更では、スキルの版は変わりません。
- グローバル設定にも書けます。プロジェクトの一覧があれば、連結せずに置き換えます。どのスキルにもメモが無い `repo_id` を書くと警告します（打ち間違いを見つけるため）。
- `--mode link` と `--global` では、メモを入れません。1 つのコピーを複数のリポジトリで使うためです。省いたスキルを `note:` で知らせます。本文は `notes show <skill>` で読めます。
- 自分の `repo_id` が決まらないときは、`include` の分だけを入れます。実行した場所で読まない `skill-tools.yaml`（サブフォルダで実行したときの、リポジトリのルートのもの。`--config` を付けたときの、プロジェクトのもの）に `repo_id` があるときも、決まらない扱いにします。別名で隠した名前を、`origin` から取って使わないためです。
- `config show` が `repo_notes.include:` に解決結果を出します。

## lockfile

`lockfile`（真偽値、既定 `false`）を `true` にすると、manifest を書き換える操作の成功後にプロジェクトのルートの `skill-tools.lock` を書き直します（中身・`skills sync --locked`・`skills installed --check-lock` は [lockfile.md](lockfile.md)）。

```yaml
lockfile: true
```

`projects.record` と違い、プロジェクトの `skill-tools.yaml` に書くためのキーです（グローバル設定に書けば全プロジェクトで有効になります）。そのため、コミットされたプロジェクトの設定に書くと、0.9.x 以前の skill-tools はそのプロジェクトで全コマンドが終了コード `2` で止まります。使う全員の skill-tools を 0.10.0 以降にしてから書いてください。`config show` が `lockfile:` に解決結果を出します。

## sync.update

`sync.update`（真偽値、既定 `false`）を `true` にすると、`skills sync` / `hooks sync` が `--update` を付けたときと同じく、一覧に残っている管理下のスキル・フックの中身の更新まで行います（[cli-reference.md](cli-reference.md#skill-tools-skills-sync)、[hooks.md](hooks.md)）。`--no-update` で 1 回だけ打ち消せます。`skills sync --locked` では更新しません。

```yaml
sync:
  update: true
```

`lockfile` と同じく、プロジェクトの `skill-tools.yaml` にもグローバル設定にも書けます。コミットされたプロジェクトの設定に書くと、0.10.x 以前の skill-tools はそのプロジェクトで全コマンドが終了コード `2` で止まります。使う全員の skill-tools を 0.11.0 以降にしてから書いてください。`config show` が `sync.update:` に解決結果を出します。

## needs.skip

`needs.skip`（部品名 → 理由）は、スキルが必須とするスキル・フックのうち、無くてよいものです。意味と書き方は [needs.md](needs.md#無くてよい部品needsskip)。

`lockfile` と同じく、プロジェクトの `skill-tools.yaml` にもグローバル設定にも書けます（両方に書くと合わさります）。0.27.x 以前の skill-tools は、このキーのある設定で全コマンドが終了コード `2` で止まるので、使う全員が 0.28.0 以降にしてから書いてください。`config show` が `needs.skip:` に部品名を出します。

## `repo-tools.yaml` の `description` locator

source の `repo-tools.yaml` の各エントリは、`description` にそのツールの概要の取得元を `<repo相対path>[#<dotted key>]` の1文字列で書けます（例: `tools/llm/imagegen/pyproject.toml#project.description`）。path は `repo-tools.yaml` からの相対で、`install` と同じ基準です。形式は拡張子で決まり、`.toml` / `.json` / `.yaml` / `.yml` は `#key` が必須でその値を、それ以外はプレーンテキストとして最初の見出し行（先頭の YAML frontmatter は読み飛ばす）を概要にします。`#key` はドット区切りでテーブルや配列を辿れます。locator 未指定のエントリは概要を空で表示し、ファイル・key・型が壊れているときは `tools list` がエラーで止まります。

設定例は [skill-tools.yaml.example](../skill-tools.yaml.example) を参照してください。
