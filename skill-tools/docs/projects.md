# プロジェクト台帳

[README](../README.md) に戻る。skill-tools がこの PC のどこで動いたかの記録（台帳 `projects.json`）と、スキル・フック・テンプレートの操作の記録（`events.jsonl`）、それを扱う `projects` コマンド。

## 置き場所と中身

どちらも状態ディレクトリにあります。`SKILL_TOOLS_HOME`、無ければ Windows は `%LOCALAPPDATA%\skill-tools`、それ以外は `$XDG_STATE_HOME/skill-tools`（既定 `~/.local/state/skill-tools`）です。`global/`・`store/` と同じく、キャッシュ領域には置きません（キャッシュを消しても記録は残ります）。

- `projects.json` — skill-tools が管理するスコープの一覧です。プロジェクトはルートの絶対パス、`--global` は `global` として 1 件ずつ持ち、最初と最後に確認した時刻だけを記録します。**何が入っているかは記録しません**。`projects list` が毎回各スコープの manifest を読みます（manifest が正本）。
- `events.jsonl` — スキル・フックの `install` / `reinstall` / `update` / `remove`（スキルは `adopt` も）と、テンプレートの `install` / `update` / `remove` を 1 行 1 件の JSON で追記します。時刻・種別（`skill` / `hook` / `template`）・スキルの canonical ID かフック ID かテンプレート名・版（スキルの `meta.version` は 0.20.0 から。テンプレートの版。フックには無い）・スコープ（`project` / `global` / `store`）・プロジェクトのルート・方式（`copy` / `link`）・フックのエージェント・source（local は `local` とだけ、GitHub は `owner/repository`）を持ちます。ファイルの中身や local source のパスは記録しません。行は追記するだけで、`projects prune` / `forget` でも消さず、圧縮もしません（累計の回数が失われるため）。追記の間は同じフォルダの `events.lock` を取ります（台帳の `projects.lock` とは別）。他のプロセスが 2 秒ほど持ったままなら、その 1 件は記録せず警告だけを出します。

## 自動で記録するもの

- manifest を書き換える管理操作が成功したとき: `skills install` / `skills update` / `skills remove` / `skills sync` / `skills adopt`、`hooks install|update|remove|sync`、`store update`。プロジェクトのスコープも `--global` も記録します。
- 同じスコープへの入れ直し（`skills install --overwrite` で管理中のスキルを入れ直す）は `reinstall` で、`install` の回数には数えません。`skills update` で中身が変わらなかった（`unchanged`）スキルは記録しません。
- `remove` は、そのスコープの manifest からスキル（canonical ID）が無くなったときだけ記録します。複数の target に入れたスキルの一部の target だけを外したときは記録しません（追加の target への install が `reinstall` なのと対になります）。配置先が無く manifest から外しただけのとき（`forget ... (directory missing)`）も、同じ規則で `remove` です。
- `skills adopt`（配置先に手で置いた・旧版で入れた、カタログと同一のスキルを manifest に記録する）は `adopt` で、新しく入れた操作ではないので `install` の回数には数えません。
- `store update` はストアの操作として 1 件（スコープ `store`）だけ記録し、リンクしている各プロジェクトの `update` にはしません。
- `templates install|update|remove`（0.26.0 から）は、テンプレートごとに 1 件記録します。一緒に導入・更新・削除したテンプレート（`includes`）も別の 1 件です。
  - `update` は版が変わったときだけです。衝突が残って終了コード `4` で終わった更新も 1 件と数え、そのあと衝突を片付けるだけの実行は記録しません。
  - 同じテンプレートをプロジェクトの複数の場所に入れていても 1 件です。2 か所目への導入と、ほかの場所に残っているうちの削除は記録しません。
  - 0.25.x 以前の `projects report` は、`template` の行を読めない行として飛ばし、件数を警告に出します。
- `skills installed` / `hooks installed` / `templates installed` も、成功すれば台帳の最終確認時刻を更新します（イベントは記録しません）。最終確認時刻は「成功した操作の時刻」で、途中で失敗したコマンドでは進みません。
- 記録しないもの: `--dry-run`、失敗したコマンド、ホームやその祖先での操作（0.6.0 より前の skill-tools がホームに残した manifest を `skills installed` / `skills remove` で片付けるとき。台帳にも載せずイベントも記録しません）、スキルが実際に呼ばれたか（呼び出しのトラッキングはしません）。
- 古い skill-tools がホームを台帳に載せていたときは、その行を `projects report`・`status --all-projects`・`skills installed --unmanaged --all-projects`・変更系の `--all-projects` のどれもが `home` として飛ばします（`projects report` は数えません）。自動では台帳から消さないので、`projects forget <ホーム>` で外します。

台帳・イベントの書き込みに失敗しても、`warning: ...` を stderr に出すだけで、コマンドの成否と終了コードは変わりません。

## 無効化

グローバル設定に `projects: {record: false}` を書くか、環境変数 `SKILL_TOOLS_PROJECTS_DISABLE=1` を設定すると、自動の記録をしません（[configuration.md](configuration.md#グローバル設定だけで読むキー)。プロジェクトの `skill-tools.yaml` に書いても効きません）。無効のとき `projects list` は `note: automatic recording is off (...)` を stderr に出します。明示的に実行した `projects scan` / `prune` / `forget` は無効でも台帳を変えます。

## プライバシー

台帳とイベントはプロジェクトの**絶対パス**を含みます。どちらもこの PC のローカルファイルで、skill-tools がファイルを外へ送ることはありません。共有・公開するときは中身を確認してください。`telemetry.enabled: true` を設定した端末だけは、同じ操作の記録を、絶対パスを除いた別の形で収集 API へ送ります（内容と止め方は [telemetry.md](telemetry.md)）。その送信は `projects.record: false` では止まりません。複数 PC の集計はしません。

## `projects` サブコマンド

`projects` サブコマンドは source・index・network を使いません（`scan` が `store.path` のために設定を読むだけです）。

- `projects list [--json]` は台帳のスコープごとに `scope<TAB>root<TAB>last_seen<TAB>skills<TAB>hooks<TAB>templates<TAB>status` を出します。`root` は `--global` なら `~`、`last_seen` はローカル時刻の ISO 8601 です。`skills` / `hooks` は各 manifest を、`templates` は `skill-tools.templates.lock` をその場で数えた値で、`status` が `ok` 以外のときは `-` です。その lock だけが読めないときは `templates` だけが `-` になり、理由を stderr に出します。
  - `status`: `ok`、`missing`（ディレクトリが無い）、`no-manifest`（`.skill-tools/manifest.json` も `skill-tools.templates.lock` も無い）、`unreadable`（manifest が読めない・不正。理由を stderr に出す）。
  - `--json` は `{scope, root, firstSeenAt, lastSeenAt, status, skills, hooks, templates}` の配列です（`root` は `--global` では省略、時刻は UNIX 時刻の秒、`skills` / `hooks` / `templates` は `ok` 以外で `null`、読めないものがあるときは `detail`）。
  - manifest は読むだけで、中断した journal の復旧（`recover_transaction`）はしません。他のプロジェクトのファイルを書き換えないためです。復旧はそのプロジェクトで次に管理操作をしたときに行われます。
- `projects scan <dir>... [--depth N] [--from-store] [--dry-run] [--config <path>]` は、skill-tools の台帳が無かった頃から使っているプロジェクトを取り込みます。
  - `<dir>` の下（`<dir>` 自身を 0 段目として `--depth` 段まで、既定 `3`）から `.skill-tools/manifest.json` か `skill-tools.templates.lock` を持つディレクトリを探し、台帳に登録します（登録済みなら最終確認時刻を更新）。既定の走査先は持たないので、ディレクトリを明示します。
  - 走査は Junction・シンボリックリンクを辿らず、`.git`・`node_modules`・`.venv` などの依存・キャッシュのディレクトリ（[configuration.md](configuration.md) のフォールバック走査と同じ除外）とストアの中を枝刈りします。見つかったプロジェクトの下も続けて探します（入れ子のプロジェクトも登録します）。
  - `--from-store` はストアの `referrers.json` に記録されたプロジェクト（`--mode link` で入れたプロジェクト）を登録します。`<dir>` と併用できます。どちらも無いと終了コード `2` です。
  - ホームやその祖先（0.6.0 から project のスコープとして扱わない）、ストアの中、ディレクトリや manifest が無いものは `skip<TAB><root><TAB>(<理由>)` と出して登録しません。`--global` のスコープは scan では登録しません（次に `--global` で管理操作をすれば記録されます）。
  - 出力は新規なら `register<TAB><root>`、登録済みなら `refresh<TAB><root>` で、`--dry-run` では `would ` が付き台帳を変えません。イベントは記録しません。
- `projects prune [--dry-run]` は、`missing` と `no-manifest` のスコープを台帳から外し、`forget<TAB><scope><TAB><root><TAB>(<status>)` と出します。確認はしません。`unreadable` は外しません。プロジェクトのファイル・manifest・イベントは触りません。外したスコープも、そこで次に管理操作をすれば自動で戻ります（外付けドライブを外している間に `prune` すると、そのドライブのプロジェクトも `missing` として外れます）。
- `projects forget <path>` / `projects forget --global` は 1 件だけ台帳から外します。`<path>` は CWD 基準の相対パスでもよく、存在しなくても構いません。台帳に無ければ終了コード `2` です。

台帳のファイルが読めない・不正・新しい版の skill-tools が書いたものなら、`projects` サブコマンドは終了コード `2` で止まります。`projects` は `events.jsonl` を読まないので、イベントのファイルが壊れていても止まりません（読むのは `projects report`）。

## インストール数の集計（`projects report`）

`skill-tools projects report` は、台帳・各スコープの manifest・`events.jsonl` から、スキル（`--kind hook` ならフック、`--kind template` ならテンプレート）ごとの数を出します。どのスキルがよく入れられているか・入れられていないかのラフな指標で、**スキルが実際に呼ばれた回数ではありません**（呼び出しは記録しません）。範囲は**この PC だけ**です。

- `current`（`project` / `global`）— 今そのスキルを管理しているスコープの数。毎回 manifest から数え、イベントから逆算しません（イベントは台帳ができる前の導入や手作業の削除を含まないため）。同じスコープで複数の target（フックなら複数のエージェント、テンプレートなら複数の場所）に入れていても 1 と数えます。テンプレートは manifest の代わりに `skill-tools.templates.lock` から数え、`--global` は対象にしません。手でコピーしただけのものは数えません。
- `unmanaged` — そのスキルの管理外のコピーを持つスコープの数。`skills installed --unmanaged` の判定で `identical`、または同名のカタログスキルが 1 つだけの `modified` になったものです（同名が複数ある `modified` はどのスキルか決まらないので数えません）。1 スコープ 1 と数えます。manifest を持たないディレクトリは台帳に無いので数えません。スキルだけで、`--offline` では数えません。
- `installs` / `removes` / `updates` — スコープ `project` / `global` の `install` / `remove` / `update` イベントの件数。`reinstall`・`adopt`・スコープ `store`（`store update`）は数えません。フックはエージェントごとに 1 件です。`--since YYYY-MM-DD` はその日のローカル時刻 0 時以降のイベントだけを数えます（`current` は常に今の値）。
  - `updates` は更新の操作の回数で、そのスキルにリンクしているプロジェクトの数ではありません。リンクの entry はストアの entry を 1 回更新すれば全プロジェクトに効くので、`skills update --all-projects` でも `update` を記録するのは最初に更新したプロジェクトだけです。
- 未導入 — カタログにあって上の数がすべて 0 のスキルも行として出します（`catalog` 列 `yes`）。逆に、manifest やイベントにあってカタログに無い ID は `catalog` 列 `no` です。`--offline` ではカタログを読まないので、未導入の行は出ず `catalog` 列は `-` です。フックは `distributable: false` のものをカタログに含めません。
- 単位は canonical ID（フックはフック ID、テンプレートは名前）です。canonical ID が変わったスキル（スキルの移動・再編）は、旧 ID と新 ID を別のスキルとして数えます。

台帳のスコープのうち、ディレクトリが無い（`missing`）・manifest が無い（`no-manifest`）・manifest が読めない（`unreadable`）・ホームやその祖先（`home`）のものは数えず、外した件数を stderr に `warning:` で出します。`events.jsonl` の壊れた行も飛ばして件数を stderr に出し、集計は止めません。管理外のコピーの照合に失敗したスコープ（source が読めないなど）も、件数と理由を stderr に出して続けます。台帳や `events.jsonl` 自体が読めないときは終了コード `2`、カタログの source が読めないときは `3` です。

`--json` は ID ごとの数だけでパスを含まないので、複数の PC の出力を手で足し合わせられます。skill-tools が集計の結果を外へ送ることはありません（操作ごとの記録は、同意した端末だけが送ります。[telemetry.md](telemetry.md)）。

`skills list --with-counts` は、一覧の末尾に `current` の合計を足します（`index search` の並び順は変えません）。

## 全スコープへの操作（`--all-projects`）

`skills update` / `skills sync` / `hooks update` / `hooks sync` に `--all-projects` を付けると、台帳の全スコープへ同じコマンドを順に実行します。確認だけなら先に `status --all-projects`（[cli-reference.md](cli-reference.md#skill-tools-status)）を使います。

- **対象と順序**: 台帳の全スコープを、プロジェクトのパスの辞書順、`--global` を最後に処理します（台帳の登録順ではありません。プロジェクトで止まった問題を先に見せるため）。各スコープの前に `== <ルート> ==`（global は `== ~ (global) ==`）を出し、その下に 1 スコープで実行したときと同じ出力が続きます。並列には実行しません。
- **飛ばすスコープ**（`(skipped: <理由>)` と出し、失敗には数えません）: ディレクトリが無い（`missing`）・manifest が無い（`no-manifest`）スコープ（片付けは `projects prune`）、ホームやその祖先のプロジェクト（`home`）、`skills sync` で `install_skills` が無い・空のスコープ（中断した操作の journal の復旧もしません）、`hooks sync` で `hooks.install` が空のスコープ、選択子を渡したときにそれを管理していないスコープ。
- **設定と source**: 各スコープはそのルートの `skill-tools.yaml`（とグローバル設定）を読み直します。全体への上書き（`--config` / `--source` / `--repo` / `--github-*`）は暗黙の source 切り替えになるので終了コード `2` で拒否します。設定の source が manifest の記録と違う entry は、1 スコープのときと同じく「source changed」の警告で飛ばします。source とカタログは同じ識別子ごとに 1 回だけ作って使い回します（GitHub source の API 呼び出しを繰り返さない）。
- **選択子**: `skills update alpha --all-projects` / `hooks update <id> --all-projects` は、その選択子を管理しているスコープだけが対象で、各スコープには管理している選択子だけを渡します。どのスコープも管理していない選択子があれば、全スコープを処理した後に `error: no scope manages '<選択子>'` を出して終了コード `4` にします。
- **オプション**: `--dry-run`・`--force`・（sync 系の）`--overwrite` は全スコープに同じ意味で効きます。`--force` を付けると `--dry-run` で確かめるよう stderr に注意を出します。`skills sync --locked` は lockfile がプロジェクトごとのものなので併用できません（終了コード `2`）。`--project-dir` / `--global` とも同時に使えません（終了コード `2`）。
- **リンクの entry**: ストアの entry は最初に処理したプロジェクトで 1 回だけ更新され、同じ entry にリンクしている後のプロジェクトでは `unchanged` と出て、manifest の版だけを書き足します（`store update` を全スコープのたびに呼びません）。
- **失敗時の継続と終了コード**: 1 つのスコープが失敗（drift・source が読めない・ロック中など）しても残りを続け、`error: <ルート>: <理由>` を stderr に出します。最後に `summary: N succeeded, M failed, K skipped` を stderr に出し、失敗があれば失敗したスコープの終了コードのうち最大の値（`4` > `3` > `2` > `1`）、無ければ `0` で終わります。
- 成功したスコープごとに、1 スコープのときと同じく台帳の最終確認時刻・イベント・（`lockfile: true` なら）`skill-tools.lock` を更新します。台帳が空なら `(no recorded projects; ...)` と出して `0` です。
