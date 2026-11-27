# プロジェクト台帳

[README](../README.md) に戻る。skill-tools がこの PC のどこで動いたかの記録（台帳 `projects.json`）と、スキル・フックの操作の記録（`events.jsonl`）、それを扱う `projects` コマンド。

## 置き場所と中身

どちらも状態ディレクトリにあります。`SKILL_TOOLS_HOME`、無ければ Windows は `%LOCALAPPDATA%\skill-tools`、それ以外は `$XDG_STATE_HOME/skill-tools`（既定 `~/.local/state/skill-tools`）です。`global/`・`store/` と同じく、キャッシュ領域には置きません（キャッシュを消しても記録は残ります）。

- `projects.json` — skill-tools が管理するスコープの一覧です。プロジェクトはルートの絶対パス、`--global` は `global` として 1 件ずつ持ち、最初と最後に確認した時刻だけを記録します。**何が入っているかは記録しません**。`projects list` が毎回各スコープの manifest を読みます（manifest が正本）。
- `events.jsonl` — スキル・フックの `install` / `reinstall` / `update` / `remove` を 1 行 1 件の JSON で追記します。時刻・種別（`skill` / `hook`）・スキルの canonical ID かフック ID・スコープ（`project` / `global` / `store`）・プロジェクトのルート・方式（`copy` / `link`）・フックのエージェント・source（local は `local` とだけ、GitHub は `owner/repository`）を持ちます。ファイルの中身や local source のパスは記録しません。行は追記するだけで、`projects prune` / `forget` でも消しません。

## 自動で記録するもの

- manifest を書き換える管理操作が成功したとき: `install-skills` / `update-skills` / `remove-skills` / `sync-skills`、`hooks install|update|remove|sync`、`store update`。プロジェクトのスコープも `--global` も記録します。
- 同じスコープへの入れ直し（`install-skills --overwrite` で管理中のスキルを入れ直す）は `reinstall` で、`install` の回数には数えません。`update-skills` で中身が変わらなかった（`unchanged`）スキルは記録しません。
- `store update` はストアの操作として 1 件（スコープ `store`）だけ記録し、リンクしている各プロジェクトの `update` にはしません。
- `installed-skills` / `hooks installed` も、成功すれば台帳の最終確認時刻を更新します（イベントは記録しません）。
- 記録しないもの: `--dry-run`、失敗したコマンド、スキルが実際に呼ばれたか（呼び出しのトラッキングはしません）。

台帳・イベントの書き込みに失敗しても、`warning: ...` を stderr に出すだけで、コマンドの成否と終了コードは変わりません。

## 無効化

グローバル設定に `projects: {record: false}` を書くか、環境変数 `SKILL_TOOLS_PROJECTS_DISABLE=1` を設定すると、自動の記録をしません（[configuration.md](configuration.md#グローバル設定だけで読むキー)。プロジェクトの `skill-tools.yaml` に書いても効きません）。無効のとき `projects list` は `note: automatic recording is off (...)` を stderr に出します。明示的に実行した `projects scan` / `prune` / `forget` は無効でも台帳を変えます。

## プライバシー

台帳とイベントはプロジェクトの**絶対パス**を含みます。どちらもこの PC のローカルファイルで、skill-tools が外へ送ることはありません。共有・公開するときは中身を確認してください。複数 PC の集計はしません。

## `projects` サブコマンド

`projects` サブコマンドは source・index・network を使いません（`scan` が `store.path` のために設定を読むだけです）。

- `projects list [--json]` は台帳のスコープごとに `scope<TAB>root<TAB>last_seen<TAB>skills<TAB>hooks<TAB>status` を出します。`root` は `--global` なら `~`、`last_seen` はローカル時刻の ISO 8601 です。`skills` / `hooks` は各 manifest をその場で数えた値で、`status` が `ok` 以外のときは `-` です。
  - `status`: `ok`、`missing`（ディレクトリが無い）、`no-manifest`（`.skill-tools/manifest.json` が無い）、`unreadable`（manifest が読めない・不正。理由を stderr に出す）。
  - `--json` は `{scope, root, firstSeenAt, lastSeenAt, status, skills, hooks}` の配列です（`root` は `--global` では省略、時刻は UNIX 時刻の秒、`skills` / `hooks` は `ok` 以外で `null`、`unreadable` には `detail`）。
  - manifest は読むだけで、中断した journal の復旧（`recover_transaction`）はしません。他のプロジェクトのファイルを書き換えないためです。復旧はそのプロジェクトで次に管理操作をしたときに行われます。
- `projects scan <dir>... [--depth N] [--from-store] [--dry-run] [--config <path>]` は、skill-tools の台帳が無かった頃から使っているプロジェクトを取り込みます。
  - `<dir>` の下（`<dir>` 自身を 0 段目として `--depth` 段まで、既定 `3`）から `.skill-tools/manifest.json` を持つディレクトリを探し、台帳に登録します（登録済みなら最終確認時刻を更新）。既定の走査先は持たないので、ディレクトリを明示します。
  - 走査は Junction・シンボリックリンクを辿らず、`.git`・`node_modules`・`.venv` などの依存・キャッシュのディレクトリ（[configuration.md](configuration.md) のフォールバック走査と同じ除外）とストアの中を枝刈りします。見つかったプロジェクトの下も続けて探します（入れ子のプロジェクトも登録します）。
  - `--from-store` はストアの `referrers.json` に記録されたプロジェクト（`--mode link` で入れたプロジェクト）を登録します。`<dir>` と併用できます。どちらも無いと終了コード `2` です。
  - ホームやその祖先（0.6.0 から project のスコープとして扱わない）、ストアの中、ディレクトリや manifest が無いものは `skip<TAB><root><TAB>(<理由>)` と出して登録しません。`--global` のスコープは scan では登録しません（次に `--global` で管理操作をすれば記録されます）。
  - 出力は新規なら `register<TAB><root>`、登録済みなら `refresh<TAB><root>` で、`--dry-run` では `would ` が付き台帳を変えません。イベントは記録しません。
- `projects prune [--dry-run]` は、`missing` と `no-manifest` のスコープを台帳から外し、`forget<TAB><scope><TAB><root><TAB>(<status>)` と出します。確認はしません。`unreadable` は外しません。プロジェクトのファイル・manifest・イベントは触りません。外したスコープも、そこで次に管理操作をすれば自動で戻ります（外付けドライブを外している間に `prune` すると、そのドライブのプロジェクトも `missing` として外れます）。
- `projects forget <path>` / `projects forget --global` は 1 件だけ台帳から外します。`<path>` は CWD 基準の相対パスでもよく、存在しなくても構いません。台帳に無ければ終了コード `2` です。

台帳・イベントのファイルが読めない・不正・新しい版の skill-tools が書いたものなら、`projects` サブコマンドは終了コード `2` で止まります。
