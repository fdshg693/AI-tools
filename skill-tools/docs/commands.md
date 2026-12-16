# コマンド

[README](../README.md) に戻る。コマンドごとの詳細な挙動。`skill-tools --help` と同じ「スキル」「フック」「ツール」「検索」「状態・設定」のまとまりで並べている。

## 例

```powershell
skill-tools config init
skill-tools config show --config C:\src\ai\tools\skill-tools\skill-tools.yaml.example
skill-tools config explain alpha
skill-tools --fb alpha --fb-text "検索結果の並びが期待と違った"
skill-tools --fb tools/llm/aim --fb-kind tool --fb-text "install の説明が足りない"
Get-Content feedback.txt | skill-tools --fb sample-flow --fb-kind workflow
skill-tools list-skills --source local --repo C:\src\ai
skill-tools workflow list
skill-tools workflow show microsoft-official-research
skill-tools install-skills --source local --repo C:\src\ai alpha
skill-tools install-skills --target claude,agents alpha
skill-tools install-skills self
skill-tools installed-skills --json
skill-tools install-skills --project-dir C:\src\other-project alpha
skill-tools installed-skills --project-dir C:\src\other-project
skill-tools install-skills --global --dry-run alpha
skill-tools install-skills --global alpha
skill-tools installed-skills --global
skill-tools installed-skills --unmanaged
skill-tools installed-skills --unmanaged --global --offline
skill-tools adopt --dry-run alpha
skill-tools adopt --all
skill-tools adopt --global .claude/skills/alpha
skill-tools update-skills --global
skill-tools remove-skills --global alpha
skill-tools config show --global
skill-tools install-skills --mode link --dry-run alpha
skill-tools install-skills --mode link alpha
skill-tools store list
skill-tools store update --dry-run
skill-tools store gc --dry-run
skill-tools update-skills alpha --dry-run
skill-tools remove-skills alpha --dry-run
skill-tools remove-skills --keep-files alpha
skill-tools sync-skills --dry-run
skill-tools sync-skills
skill-tools sync-skills --update --dry-run
skill-tools install-skills --source github --dry-run alpha
skill-tools list-tools
skill-tools list-tools --json
skill-tools install-tools --dry-run
skill-tools install-tools aim tav
skill-tools hooks list
skill-tools hooks list --agent codex --json
skill-tools hooks list --all
skill-tools hooks install --agent claude,codex nested_agents_md agent_sessions --dry-run
skill-tools hooks install --agent claude nested_agents_md
skill-tools hooks installed
skill-tools hooks install --project-dir ..\other-project --agent claude nested_agents_md
skill-tools hooks install --global --agent claude,codex nested_agents_md --dry-run
skill-tools hooks installed --global
skill-tools hooks update --dry-run
skill-tools hooks remove nested_agents_md --agent codex
skill-tools hooks sync --dry-run
skill-tools hooks sync --update
skill-tools status
skill-tools status --offline
skill-tools status --all-projects --exit-code
skill-tools update-skills --all-projects --dry-run
skill-tools sync-skills --all-projects
skill-tools hooks update --all-projects
skill-tools projects list
skill-tools projects scan C:\src --dry-run
skill-tools projects scan --from-store
skill-tools projects prune --dry-run
skill-tools report
skill-tools report --kind hook --since 2026-01-01 --json
skill-tools list-skills --with-counts
skill-tools self-update --dry-run
skill-tools self-update
skill-tools build-index --source local --repo C:\src\ai
skill-tools build-index --force
skill-tools search --query "ローカルでベクトル検索したい"
skill-tools search --query "ローカルでベクトル検索したい" --top 5 --json
```

通常利用では `--source` を毎回付けず、`skill-tools.yaml` に source を書いてください。`--source` / `--repo` / `--github-*` / `--index-path` は CI と移行用の override です。

## 共通オプション

- `--project-dir <path>` は `install-skills` / `installed-skills` / `update-skills` / `remove-skills` / `sync-skills` / `adopt`、`hooks install|installed|update|remove`、`config show` / `config explain` に付けられ、配置・管理するプロジェクトのルートを CWD から変えます。manifest・journal もそのルートの `.skill-tools/` を使い、設定はそのルートの `skill-tools.yaml` を重ねます（[configuration.md](configuration.md)）。相対パスは実際の CWD 基準で解決し、Junction・シンボリックリンクは実体へ解決します。存在するディレクトリだけを受け付け（作りません）、無ければ終了コード `2` です。`--repo` / `--index-path` / `--config` の相対パスも、これまでどおり実際の CWD 基準です。`list-skills` などの配置先を持たないコマンドには付きません。
- `--global` は `install-skills` / `installed-skills` / `update-skills` / `remove-skills` / `sync-skills` / `adopt`、`hooks install|installed|update|remove` と `config show` / `config explain` に付けられ、ユーザー全体の場所（ホーム配下。スキルの既定は `~/.claude/skills/<name>`、フックは [hooks.md](hooks.md) の表）へ配置・管理します。`--project-dir` とは同時に指定できません（終了コード `2`）。配置先と manifest の場所は [configuration.md](configuration.md) を参照してください。`--dry-run` や update/remove の表示は `~/.claude/skills/alpha` のようにホームからのパスで出します。manifest の local source は常に絶対パスで記録します。

## スキル

- `list-skills` は `source path<TAB>skill name<TAB>file count` を標準出力へ出し、解決済み source を stderr に出します。source path は local なら SKILL.md の絶対パス、GitHub なら `https://github.com/<owner>/<repo>/blob/<commit>/<path>` です。
  - `--with-counts` は末尾に、そのスキルを今管理している台帳のスコープ数（プロジェクト + `--global`。`report` の `current`）の列を足します。数え方は [projects.md の「インストール数の集計」](projects.md#インストール数の集計projects-report)。
- `install-skills` は config の source から bundle を全件 staging してから配置します。選択子は source path・リポジトリ相対の canonical ID・一意な skill 名のいずれかです。既存 skill は `--overwrite` なしでは変更しません。`--dry-run` はコピーしません。コピー対象は[バンドルコピーの除外/包含ポリシー](bundle-policy.md)で絞り込まれ、`.venv` などの生成物や `.env` は既定で同梱されません。
  - 選択子がカタログに無く、それが source 内に実在する `SKILL.md` のパス（canonical ID、または local source の絶対パス）なら、`skill not found: <選択子> (<canonical ID> exists in the source but is not registered in ai-tools.yaml, ...)` と出します（終了コード `2`）。名前での指定は未登録の領域を探しません（source 全体の走査と同名の誤検出を避けるため）。
  - プロジェクトへ入れるとき（`--global` でないとき）、同じスキル名がグローバルの manifest にあれば `warning: <name> is also installed user-wide (~/...); agents may load both copies` を stderr に出して続行します（`--dry-run` も同じ）。manifest に無くても、各 target のユーザー全体の配置先（`--global` と同じ解決順。既定 `~/.claude/skills/`）に同名で `SKILL.md` を含むディレクトリがあれば、`warning: <name> also exists user-wide, not managed by skill-tools (~/...); agents may load both copies` を出します（手置き・旧版のコピー。`remove-skills --global` では消せません）。中身は比べず、manifest で報告したパスは重ねて報告しません。プラグイン経由の重複は確かめません。
- `install-skills --target name[,name...]` は選択bundleを指定された全targetへ配置します。target名は `skill-tools.yaml` の `targets` に定義し、destinationはproject相対の安全なパスにします。すべてのtargetを事前検査し、installはproject単位lock内でpathを再検証してからstage・replaceします。`--dry-run` はsource、canonical ID、target名、最終相対pathをtargetごとに表示し、末尾に配置先を決めたキーを `(from targets.agents.destination)` のように添えます（`--target` 省略時も同じ。層まで見るときは [`config explain`](#config-explain)）。`--target`省略時は従来の単一destination動作です。
- `install-skills` 成功時は、管理情報をプロジェクトのルートの`.skill-tools/manifest.json`へ記録します。manifestはschema version、canonical ID、bundle名、target/destination、project-relative install path、source descriptor、配置ファイルごとのSHA-256、スキルの版（SKILL.md の `meta.version`。無いスキルでは記録しません）を持ちます。絶対install pathは保存せず、manifestや`.gitignore`の共有・管理方法も強制しません。
- スキルの版: SKILL.md の `meta.version`（文字列のときだけ。引用符なしの `1.2` のような数値・空は版なし）を、`install-skills` / `sync-skills` / `update-skills` の各行の末尾に 1 列足して出します（リンクの `(link -> ...)`・`(shared: ...)` はその後ろ）。版が無いスキルは列を足さず、従来どおりの出力です。`update-skills` は `update<TAB>...<TAB>1.0.0 -> 1.1.0`、版が同じで中身が違えば `1.1.0 (content changed, version not bumped)`、片方に版が無ければ `(none) -> 1.1.0` のように出し、`unchanged` の行は今の版を出します。版の大小は比べず、更新の要否は今までどおりファイルの hash で決めます（版を上げ忘れた変更も拾います）。
- `install-skills self` は、予約語 `self` を設定の `self_skill`（skill-tools を使うコンパニオンスキルの canonical ID）へ展開して通常の install と同じ経路で配置します。既定値は `tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md` で、`--dry-run` / `--overwrite` / `--target` もそのまま使えます。`self` はカタログ上の同名スキルより優先されるため、同名のスキルを入れたいときは canonical ID を渡します。`install-skills self other-name` は両方を入れ、引数なしの `install-skills` は全件インストールにならずエラーです。
- `install-skills --mode link` は、まずストアに entry が無ければコピーし（あればそのまま使い、更新はしません）、参照元を記録してから、プロジェクトの配置先にリンクを置いて manifest に記録します。ストアとプロジェクトは別のトランザクションで、ストアの後にプロジェクトを処理します。出力の各行の末尾に `(link -> <ストアの entry の絶対パス>)` が付きます（`--dry-run` も同じ）。既存の配置先は `--overwrite` なしでは変えず、`--overwrite` を付ければコピーとリンクを互いに置き換えられます。リンクをコピーで置き換えても、ストアの entry は消えず参照元の記録だけが消えます。
- `installed-skills` はsource・catalog・networkを参照せず、manifest記録を一覧します。TSV の列は `canonical_id<TAB>target<TAB>install_path<TAB>source<TAB>mode<TAB>version` で、`mode` は `copy` か `link`、`version` は記録した版（無ければ `(none)`）です（既存の列位置は変えていません）。TSV の `source` 列は、manifest にプロジェクト相対で記録した local source のパスも絶対パスに解決して出します（`hooks installed` も同じ。manifest の保存形式は変えません）。`target` 列は `--target` なしで入れた entry では `(default)` です。`--json`でmanifest entryの配列を記録どおりに出力し、各 entry は `mode` を、リンクの entry は `store`（ストア相対の entry の位置）も、版のあるスキルは `version` も持ちます。リンクの entry の `version` は、リンクを置いた・更新したときのストアの entry の版です。他のプロジェクトの `update-skills` や `store update` でストアが新しくなると、このプロジェクトの記録は次にここで `update-skills` を実行するまで古い版のままです。
- `installed-skills --unmanaged [--project-dir P | --global | --all-projects] [--json] [--offline]` は、配置先にあって manifest に記録されていないスキル（手でコピーしたもの・旧版の skill-tools で入れたもの）を一覧します。`--unmanaged` のときだけ設定と source を読むので、`--config` / `--source` / `--repo` / `--github-*` も付けられます（`--unmanaged` なしでこれらや `--offline` / `--all-projects` を付けると終了コード `2`。`--check-lock` とは併用できません）。スキルも manifest も変えません（中断した transaction の復旧は、`--unmanaged` なしの `installed-skills` と同じく行います）。
  - 探す場所はスコープの配置先の直下だけです。プロジェクトでは既定の `.claude/skills`、`targets` の各 destination、スキル個別の destination(s)、`--global` では `global_destination` と各 target の `global_destination_for` の解決結果です。`SKILL.md` を含み、そのルート相対パスが manifest の `installPath` に無いディレクトリを候補にします。プラグイン経由のスキル（`~/.claude/plugins/` など）は配置先の外なので対象外です。
  - 各候補は SKILL.md の `name` と同じ名前のカタログのスキルと、バンドルの hash で比べます。配置先のディレクトリは manifest と同じ相対パス・同じ[バンドルポリシー](bundle-policy.md)の除外（`.venv/`・`__pycache__/`・`.env` など）で hash するので、実行後にできたキャッシュでは変わりません。状態は `identical`（カタログのそのスキルと同一）/ `modified`（変更されたコピー。`detail` に `modified:` / `missing:` / `extra:` / `links:` のファイルを出します）/ `unknown`（同名のスキルがカタログに無い、または SKILL.md が読めない `invalid SKILL.md: ...`）です。同名のスキルがカタログに複数あれば全候補と比べ、一致したものを採り、どれとも一致しなければ候補をすべて出します。
  - リンク（Junction・symlink）は辿りません。設定の `store.path` の中を指すリンクは `store-link`（manifest から漏れたリンクの配置）として出し、それ以外を指すリンクは利用者の構成として一覧に出しません。
  - `--offline` は source を読まず、名前と場所だけを状態 `unchecked` で出します。
  - TSV の列は `install_path<TAB>name<TAB>status<TAB>canonical_id<TAB>detail`（`--global` は `~/...`、`--all-projects` は先頭に `scope` 列）。`--json` は `{"scopes": [{"scope", "root", "status", "detail", "source", "skills": [{"installPath", "destination", "name", "status", "canonicalIds", "version", "detail"}]}]}` です。stderr に source と状態ごとの件数（`summary:`）を出します。見つかっても終了コードは `0` です。
  - `--all-projects` は台帳のスコープ（[projects.md](projects.md)）を順に調べ、1 つの表にまとめます。失敗したスコープは `error` 行にして続け、最後にそのうち最大の終了コードで終わります。各プロジェクトの `skill-tools.yaml` を読むので `--config` / `--source` などは付けられません。
- `adopt [--project-dir P | --global] [--dry-run] [--target T] (<path|name>... | --all)` は、`installed-skills --unmanaged` で `identical` と判定されるディレクトリを、ファイルを動かさずに manifest へ `copy` 方式の entry として記録します（手で置いた・旧版で入れたスキルを管理下にする）。記録する hash・版・source は `install-skills` で入れたときと同じで、以後は `update-skills` / `remove-skills` / `sync-skills` の対象になります。設定と source を読むので `--config` / `--source` / `--repo` / `--github-*` も付けられます。
  - 選択子は、ディレクトリのパス（スコープのルート相対、または CWD からのパス）か、スキル名（SKILL.md の `name` かディレクトリ名）です。スキル名が複数の配置先のディレクトリに当たれば、そのすべてを対象にします。`--all` はスコープ内の `identical` をすべて取り込み、それ以外は stderr に `skip: ...` と出して飛ばします（終了コード `0`）。選択子と `--all` はどちらか一方だけです（両方・どちらも無しは終了コード `2`）。
  - 選択子で選んだものに 1 つでも取り込めないものがあれば、何も記録せずに止まります。`modified` は `install-skills --overwrite <canonical ID>` で入れ直すよう案内して終了コード `4`、`store-link` は `install-skills --mode link --overwrite` を案内して `4`、`unknown`（カタログに無い・SKILL.md が読めない）は `2`、選択子に当たる管理外のスキルが無いときは `4` です。
  - target は配置先から逆引きします。そのスキルを各 target（target 無しを含む）へ `install-skills` したときの配置先が、見つかったディレクトリと一致する target を記録します。ディレクトリ名がスキル名と違うなど、一致する target が無ければ終了コード `2`。複数の target が一致する（既定の `.claude/skills` と同じ destination を持つ名前付き target がある、など）ときも `2` で止まるので、`--target <name>` で選びます。target 無しの entry として記録するときは `--target default` です。
  - 記録は project lock の下で行い、中断した transaction を先に復旧してから、各ディレクトリをもう一度 hash します。判定のあとに中身が変わっていた、同じ install path が既に manifest にある、同じ canonical ID が同じ target で既に manifest にある、のいずれかなら manifest を書かずに止まります（終了コード `4`）。書き換えるのは manifest だけで、1 回の atomic な置換なので journal は使いません。
  - プロジェクトのルートがホームやその祖先のときは、`install-skills` と同じく終了コード `2` で止まります。ホームの `~/.claude/skills` などのスキルは `adopt --global` で取り込み、グローバルの manifest に記録します。
  - 取り込んだスキルは台帳とイベント記録に操作 `adopt` として記録します（[projects.md](projects.md)）。新しく入れた操作ではないので `install` の回数には数えません。`lockfile: true` なら `skill-tools.lock` も書き直します。出力は `adopt<TAB>canonical_id<TAB>install_path[<TAB>target][<TAB>version]`（`--dry-run` は `would adopt`）です。
- `update-skills` はリンクの entry について、プロジェクトではなくストアの entry を更新します。**同じスキルにリンクしている他のすべてのプロジェクトにも効きます**。出力の末尾に `(shared: store entry <path> has N link(s))` と参照元の数を出すので、`--dry-run` で影響範囲を確認してください。1 つのストアの entry を指すリンクが複数あっても更新は 1 回です。リンクが設定の `store.path` 以外のストアを指していると止まります（終了コード `4`）。`remove-skills` はリンクだけを消し、ストアの entry は残します（`(link only; the shared store entry is kept)`）。消えたリンクの entry は `store gc` で回収します。
- `sync-skills [--dry-run] [--overwrite] [--force] [--update | --no-update] [--locked]` は設定の `install_skills` を「入れたいスキルの一覧」として、manifest 管理のスキルをそれに揃えます（`hooks sync` のスキル版）。一覧をカタログで canonical ID に解決し、未管理のものを `install-skills` と同じ手順で入れ、manifest にあって一覧から外れたものを `remove-skills` と同じ手順で消します。比較は canonical ID だけで行い、既定ではすでに管理下のスキルは target・方式・source に関わらず触りません（中身の更新は `update-skills`、または下記の `--update`）。手で置いた（manifest に無い）スキルは消しません。
  - 変更の前に、消すスキルの drift 検査と入れるスキルの配置先の検査をすべて済ませ、1 つでも引っかかれば何も変えずに止まります（終了コード `4`）。適用は削除→追加の順で、`install-skills` と `remove-skills` のトランザクションを続けて実行します（全体で 1 トランザクションではありません）。
  - 方式は設定の `install_mode` で、配置先は `--target` なしの `install-skills` と同じです（`--mode` / `--target` は付きません）。`--overwrite` は新しく入れるスキルの既存ディレクトリに、`--force` は消すスキルの drift に効きます。
  - `install_skills` が無い・空のときは終了コード `2` です（全部消すことはしません。全部消すなら `remove-skills`）。一覧の選択子がカタログに無いときも終了コード `2` で、何も変えません。何も変わらないときは `(no changes)` と出します。
  - `--global` / `--project-dir` も使えます。リポジトリでは一覧を gitignore した `skill-tools.yaml` に書き、コミットするのはサンプルだけにして、clone 後に `cp skill-tools.example.yaml skill-tools.yaml && skill-tools sync-skills` で揃える使い方を想定しています。
  - `--update`（または設定 `sync.update: true`。[configuration.md](configuration.md#syncupdate)）を付けると、一覧に残っている管理下のスキルの中身の更新（`update-skills` を選択子なしで実行したのと同じ処理）まで行います。source が設定と違う entry は警告して飛ばし、カタログから消えたものは残します。drift 検査は削除・更新・追加のすべてについて先に済ませ、1 つでも引っかかれば何も変えません。適用の順は削除→更新→追加で、段ごとのトランザクションです。`--no-update` は設定の `sync.update: true` を 1 回だけ打ち消します。
  - **`--update` を付けると `--force` の意味が広がります**: 消すスキルの drift に加えて、更新するスキルの drift（手で編集したファイル）も上書きします。先に `--dry-run` で確認してください。
  - `--locked` は `--update` と併用できません（終了コード `2`。lockfile が中身を固定するため）。設定の `sync.update: true` は `--locked` のときは効きません。
  - `--locked` は、変更の前に `skill-tools.lock` と `install_skills`・source のバンドル・入っているスキルを比べ、違えば一覧を出して何も変えずに終了コード `4` で止まります（[lockfile.md](lockfile.md#skills-sync---locked)）。`--global` とは併用できません。
- `update-skills` / `sync-skills` に `--all-projects` を付けると、[プロジェクト台帳](projects.md)の全スコープへ順に実行します（各プロジェクトの設定を読み直し、1 つの失敗で止まらず、最後に集計と最大の終了コード）。対象・順序・飛ばすスコープ・終了コードは [projects.md](projects.md#全スコープへの操作--all-projects)。
- `lock [--project-dir DIR]` は manifest から `skill-tools.lock` を書き出します（中身が同じなら `unchanged`）。設定に `lockfile: true` があれば、manifest を書き換える操作の成功後に自動で書き直します（`--dry-run`・`--global` を除く）。`installed-skills --check-lock` は manifest と lockfile だけを比べ、ずれがあれば一覧を出して終了コード `4` です。詳細は [lockfile.md](lockfile.md)。
- `update-skills [skill...]` はmanifest記録を起点に、同じsource identityのentryだけを更新します。GitHubは同じowner/repository/refを再解決します。選択したentryのsourceが設定と異なる場合は暗黙切替を拒否し、catalogから消えたskillは警告して配置を保持します。`remove-skills [skill...]` はsource・catalog・network不要で、manifest entryのみを対象にします。選択子はcanonical ID、bundle名またはproject-relative install pathです。
- `update-skills` は、source のバンドル（[バンドルコピーの除外/包含ポリシー](bundle-policy.md)を通した後のファイル集合）の hash が manifest の記録（リンクの entry はストアの entry の記録）とすべて同じ entry を `unchanged` と出し、書き換えません（`--dry-run` も同じ。`hooks update` と同じ表示）。GitHub source で commit だけが進んで中身が同じときも書き換えないので、manifest の `commit` は前回の値のままです。`--force` で drift を戻すときは、中身が同じでも `update` になります。`unchanged` の entry でも、manifest に記録した版が source の版と違う（版を記録する前の skill-tools で入れた）ときは、ファイルに触らず manifest の版だけを書き足します（リンクの entry はストアの manifest にも。`--dry-run` では書きません）。版を埋めるためだけに `--force` は要りません。
- `update-skills` / `remove-skills` は既定で manifest に記録したファイルの hash・欠落と、その経路上の symlink を検証し、driftがあれば変更を中止します。エラーは `managed installation has drifted: <path> (modified: SKILL.md; missing: ...)` のように、変更・欠落のファイルを配置先相対ですべて列挙します。manifest に無いファイル（`.venv/`・`__pycache__/` など）は drift として扱わず、ディレクトリと一緒に消える旨を `note: unmanaged files will be deleted ...` で表示します。`--force`は記録したファイルの変更を置換または削除し得る破壊的操作です。実行前に`--dry-run`で対象を確認してください。manifest外のdirectoryは`--force`でも探索・削除しません。
- **配置先が丸ごと無い entry**（ディレクトリ・リンクを手で消した・改名した）は、drift の検査の例外です。
  - `remove-skills` と `sync-skills` の「一覧から外れたスキルを消す」段階は、`--force` なしで manifest から entry だけを外します。表示は `forget<TAB><id><TAB><path> (directory missing)`（`--dry-run` では `would forget`）で、stderr に警告を出し、終了コードは `0` です。消すものが無いので失われるデータもありません。有る entry と無い entry を 1 回の操作で混ぜられ、途中で失敗すればどちらも manifest に戻ります。
  - 判定はロックの中でもう一度行います。計画の後でディレクトリが現れた entry、計画の時点では有ったのに消えた entry は、表示と違う結果になるので何も変えずに止まります（終了コード `4`）。
  - リンクの entry では、リンクが無いとストアの場所を逆引きできないため、ストアの参照の記録（`referrers.json`）は残します。リンクが無いので `store gc` が猶予の後に記録ごと回収します。
  - 緩めるのは「配置先そのものが無い」場合だけです。途中のシンボリックリンク、リンクが実フォルダ・ファイルに置き換わっている場合、記録したファイルの改変・欠落は、今までどおり止まります。
  - `update-skills`（と `sync-skills --update`）は、配置先が無い entry を今までどおりエラー（終了コード `4`）にし、直し方を案内します。copy 方式は `update-skills --force <skill>` でディレクトリごと入れ直せます（`(force: the missing directory will be reinstalled)`）。link 方式は `--force` でもリンクを作り直さないので、`install-skills --overwrite <skill>` で入れ直します。管理をやめるなら `remove-skills <skill>` です。
  - `--update` なしの `sync-skills` は一覧に残っているスキルに触らないので、配置先が消えていても `(no changes)` と出します。代わりに stderr へ欠落の警告と直し方を出します。
- `remove-skills --keep-files <skill>...` は、ファイルを残して manifest から entry だけを外します（`forget<TAB><id><TAB><path> (files kept)`）。**入れたスキルを改造・改名するときは、先にこれで管理から外します**（外さずに改名すると、上の「配置先が無い entry」になります）。
  - drift の検査はしません（改造済みのものを外す操作なので）。スキル名の指定が必須で、省略すると終了コード `2` です（全件が管理から外れるのを防ぐため）。`--force` とは併用できません（終了コード `2`）。
  - copy 方式だけが対象です。link 方式の entry は、残したリンクが共有ストアを指す管理外のリンクになるので、終了コード `2` で断ります。link 方式のスキルを改造するなら、先に `install-skills --mode copy --overwrite <skill>` で copy 方式に入れ直してから外します。リンクを手で改名すると、元の場所にリンクが無いので `store gc` が猶予の後にストアの実体を消し、改名したリンクが切れます。
  - 外したスキルが設定の `install_skills` に残っていると、次の `sync-skills` が配置先の衝突（管理外のディレクトリがある）で止まります。一覧からも外してください。

## ストア

リンク方式の考え方と注意点は [link-mode-and-store.md](link-mode-and-store.md)。

- `store list [--json]` はストアの entry を `store_path<TAB>canonical_id<TAB>links<TAB>source` で一覧します（`links` は記録されている参照元の数で、リンクが実在するかはここでは確かめません）。`--json` は `{storePath, path, canonicalId, bundleName, source, referrers: [{projectRoot, installPath}]}` の配列です。ストアの場所は stderr に出します。
- `store update [skill...] [--dry-run] [--force]` は、プロジェクトを経由せずにストアの entry を設定中の source から更新します（そこを指す全プロジェクトに効きます）。選択子は canonical ID・スキル名・ストア相対のパスで、省略すると全 entry が対象です。source が設定と異なる entry は、選択したなら終了コード `4`、省略時は警告して飛ばします。ストアの entry を手で編集していれば drift として止まり、`--force` で置き換えます。
- `store gc [--dry-run]` は、参照元の記録を確かめ直し、プロジェクトのそのパスがもうその entry へのリンクでない記録を消してから、記録が 1 件も残らない entry を削除します。リンクが作られる前の記録を消さないよう、作られてから 1 時間以内でパスがまだ存在しない記録は残します。ストアの entry が drift していれば削除せずに止まります。`store` サブコマンドは `--config` / `--source` などで設定を選び、`--project-dir` / `--global` は付きません（ストアはプロジェクトに属さないため）。実行ログにはパスとスキル ID だけが残ります。

## workflow

- `workflow list` / `workflow show <id>` は local source の `repo-workflows.yaml` を読み、目的・順序付きstep・optional/choice分岐・handoffと、canonical skill ID / `repo-tools.yaml` keyから解決したskill prerequisite・tool・environment要件を表示します。GitHub sourceでは非対応です。list/showは外部API、installer、tool shell commandを実行しません。
- workflowが参照するskill closureについて、`requires_skills`は同じsource catalogで一意に見つかるskillだけ再帰解決します。catalog外のskill依存はsource外前提として解決対象に含めず、無関係なskillのcycleはworkflow表示に影響しません。

## フック

`hooks list|install|installed|update|remove|sync` の挙動は [hooks.md](hooks.md#hooks-サブコマンド)。

## ツール

- `list-tools` は source の `repo-tools.yaml` に登録されたツールを `tool name<TAB>path<TAB>install command<TAB>summary` の4列で標準出力へ出し、解決済み source を stderr に出します。`path` は local なら絶対パス、GitHub ならツールフォルダの blob URL です。`summary` は各エントリの `description` locator を解決した1行概要で、locator 未指定なら空文字です。locator が壊れている（ファイル無し・key 無し・型不一致）ときはツール名と locator を示して終了コード `2` で止まります。`release` の値で絞り込まず、全エントリを出します。`--json` を付けると `{name, path, install, description}` の配列を `json.dumps(..., indent=2)` で出します（stderr の `source: ...` は TSV と同じく出ます）。
- `install-tools` は選択したツールの `install` コマンドを source のルートで実行します。選択子は登録名またはリポジトリ相対の `path` で、1つも指定しなければ全ツールが対象です。`--dry-run` はコマンドを表示するだけで実行しません。実行は**local source が必要**で、GitHub source ではエラーになります（コマンドがリポジトリ相対のため）。あるツールのコマンドが非ゼロ終了した時点で停止し、そのツール名と終了コードを報告します。

## 検索

鮮度ゲート・埋め込みの再利用・検索の仕組みは [index-and-search.md](index-and-search.md)。

- `build-index` は CLI 専用の global index だけを書き、`skills-site` 側の index は読み書きしません。既定では7日間の鮮度ゲートがあり、登録スキルの検索本文hashと埋め込みmetadata hashが変わっていない場合に再生成をスキップします（[index-and-search.md](index-and-search.md)）。
- `search` は保存済み snapshot だけを検索します。GitHub source でも branch を再取得しません。index 未作成・API key 未設定・別 source の index は非ゼロ終了です。fingerprint 不一致とインデックスの古さは stderr の警告にとどめ、検索自体は成功します。
  - local source では、結果の canonical ID が今の source のカタログ（`ai-tools.yaml` に登録されたスキル）に無ければ、`warning: N of M result(s) are not in the source's current catalog (...): <canonical ID>, ...; run skill-tools build-index` を stderr に出します。該当する canonical ID は先頭 5 件まで列挙し、残りは `and N more` とまとめます（table 出力の列は変えません）。`--json` では各結果の `inSourceCatalog` が `true`／`false` になります（確かめなかったときは `null`）。古さの警告とは別で、作って間もない index でもスキルの移動・登録解除の後なら出ます。結果からは落とさず index の値をそのまま出します（そのまま `install-skills` に渡すと `skill not found` になります）。GitHub source はネットワークを使わない約束なので確かめません。
- `build-index` でAPIキーが必要な場合は、環境変数を設定するか、ソース checkout の `tools/skill-tools/.env.example` を `tools/skill-tools/.env` にコピーして設定します。

## 状態・設定

- <a id="status"></a>`status [--project-dir P | --global | --all-projects] [--json] [--offline] [--exit-code]` は、管理下のスキル・フックが最新かを entry ごとに一覧します。**何も変更しません**（journal の復旧も lock の取得も台帳の更新もしない）。判定は `update-skills` / `hooks update` と同じ検査を、適用せずに行います。
  - 状態は `up-to-date`／`outdated`（スキルは `1.0.0 -> 1.1.0`、版が同じなら `content changed`）／`drifted`（配置先のファイルが manifest と違う。リンクの entry はリンク先のストアの entry をストアの manifest の hash で見る。リンクが別の場所を指す・実体のディレクトリに置き換わっている・設定のストアと違うストアを指すときも。フックは登録ファイルのエントリが手で変えられた・消えたときも）／`missing`（配置先・リンク・フックのファイルがすべて無い。リンク先のストアの entry が無いときも）／`not-in-catalog`／`source-mismatch`（設定の source と記録の source が違う。`update-skills` はこの entry を飛ばす）。判定の順はこの逆（手元の `missing`・`drifted` が先）です。
  - 中断した transaction の journal が残っているスコープは、entry を判定せず `interrupted` と出すだけです（次の管理操作で復旧されます）。リンク先のストアに journal が残っているときは、そのリンクの entry を `interrupted` にします。
  - `--offline` は source を読まず、ファイルが manifest どおりか（`drifted`・`missing`）だけを確かめます。問題の無い entry は `intact` です。ネットワークも設定ファイルの source も要りません。
  - 出力は TSV（`kind` `id` `path` `state` `detail`。フックの `id` は `<hook> (<agent>)`）で、stderr に source と状態ごとの件数（`summary:`）を出します。`--json` は `{"scopes": [...]}` で、各 entry に `state`・`modified`／`missing`（manifest 相対のファイル一覧）・`detail`、スキルには `installedVersion`／`availableVersion` を付けます。
  - `--all-projects` は[プロジェクト台帳](projects.md)の全スコープ（プロジェクトのパス順、`--global` が最後）を順に見ます。各プロジェクトの設定はそのルートの `skill-tools.yaml`（とグローバル設定）で読み直し、全体への上書き（`--config` / `--source` / `--repo` / `--github-*`）は暗黙の source 切り替えになるので終了コード `2` で拒否します。source は同じ識別子ごとに 1 回だけ作ります（GitHub source の API 呼び出しを繰り返さない）。同じストアの entry を複数のプロジェクトが指していても、ストアの判定は 1 回です。TSV の先頭に `scope` 列が付き、ディレクトリが無い（`missing`）・manifest が無い（`no-manifest`）・読めない（`error`）スコープは `scope` 行で出して続けます。`--project-dir` / `--global` とは同時に使えません。
  - 終了コード: 一覧を出せれば、更新できるもの・drift があっても `0`。`--exit-code` を付けたときだけ、`up-to-date`／`intact` 以外の entry か `interrupted` のスコープがあれば `5`。設定・source・manifest の異常は `2`／`3`／`4`（`--all-projects` では全スコープを出し終えてから、起きた異常のうち最大のコードで終わる）。
- <a id="report"></a>`report [--json] [--kind skill|hook] [--since YYYY-MM-DD] [--sort current|total|name] [--offline]` は、スキル（`--kind hook` ならフック）ごとのインストール数を、この PC の台帳・manifest・イベント記録から集計します。**呼び出し回数ではなくインストール数**のラフな指標です。何も変更しません。
  - 出力は TSV（`id` `current` `project` `global` `unmanaged` `installs` `removes` `updates` `catalog`）。`--json` は `{"kind", "since", "offline", "skippedScopes", "skippedEvents", "items": [{"id", "current": {"project", "global", "total"}, "unmanaged", "installs", "removes", "updates", "inCatalog"}]}` で、パスを含みません。
  - `--sort` の既定は `current`（今の導入数の多い順）、`total` はインストール回数の多い順、`name` は ID 順です。
  - `--offline` は source を読まず、カタログ（未導入のスキル・`catalog` 列）と管理外のコピー（`unmanaged` 列）を出しません（`-` / `null`）。
  - `--config` / `--source` / `--repo` / `--github-*` は、未導入のスキルを出すためのカタログだけを選びます。管理外のコピーの照合は、各スコープ自身の設定で行います。
  - 数の定義・数えないもの・終了コードは [projects.md の「インストール数の集計」](projects.md#インストール数の集計projects-report)。
- `projects list|scan|prune|forget` は、skill-tools が管理するプロジェクトと `--global` の台帳を表示・取り込み・掃除します。挙動・記録の範囲・無効化は [projects.md](projects.md)。
- `config show` は採用した設定ファイル、グローバル設定ファイルのパス、`config.cwd`（CWD の `skill-tools.yaml`。`--project-dir` 指定時は `(not read: --project-dir)` を付ける）と `config.project`（実際に重ねるプロジェクトの `skill-tools.yaml` と `found` / `missing`）、source 種別、index path、fb path、解決済みの `self_skill` を出して終了します。`SKILL_TOOLS_FB_DIR` で上書きしているときはそのパスも出します。API key の値は出しません。
  - `source.*` は**スキルカタログの取得元**（local ならリポジトリのパス）で、この CLI 自身の場所ではありません。CLI 自身は `package.pyproject`（`pyproject.toml` の絶対パス）と `package.readme`（`[project].readme` が指すファイル）で出します。wheel など `pyproject.toml` が同梱されないインストールでは `package.pyproject: (not shipped with this install)` と `package.dir`（`skill_tools` パッケージの場所）を出し、`package.readme` は出さず終了コード `0` で終わります。
  - `source.fingerprint` / `resolved.commit` は、設定中の source と一致する index があるときだけ、index に保存済みの値を出します。source のファイルを読み直して再計算しないため、巨大な local source でも即座に終わります。index が無い・source が一致しないときは fingerprint 行を出しません（`index: missing` / `index.source: mismatch`）。
- <a id="config-explain"></a>`config explain [--target t[,t...]] [--global | --project-dir <path>] [<skill>...]` は、各スキルの配置先と、それを決めたキー・層（組み込み既定 / グローバル設定 / プロジェクトの `skill-tools.yaml` / `--config` の単一ファイル）を出します。`--target` を省くと、`--target` 省略時と設定にある全 target を並べます。スキルを省くと、スキル個別の設定が無いスキルの配置先と、`skills:` に設定があるスキルを出します（カタログを読まない）。manifest に記録済みの entry は `managed at <記録の場所>` として添えます。何も変更しません。解決順と出力例は [configuration.md の「配置先の解決」](configuration.md#配置先の解決)。
- <a id="self-update"></a>`self-update [--dry-run]` は skill-tools **自身**を更新します（スキル更新の `update-skills` とは別物）。インストール元は配布メタデータの `direct_url.json`（PEP 610）で判定します。
  - **editable install**（`dir_info.editable`）は何もせず、ローカル clone で `git pull` するよう案内して終了コード `0` で終わります。
  - それ以外は `uv tool install --force "git+<URL>#subdirectory=<dir>"` を実行します。以前 git からインストールしていれば、その URL・`@<branch/tag>`・subdirectory を引き継ぎ、そうでなければ既定の GitHub `fdshg693/AI-tools`（subdirectory `skill-tools`）を使います（branch 未指定なら既定ブランチの最新）。`tools/` がサブモジュール `AI-tools` になる前にアンブレラ `fdshg693/ai` の `tools/skill-tools` から入れた環境は、既定の `AI-tools` へ切り替えます。
  - `uv tool install` で入れた環境（`uv-receipt.toml` がある）でなければ、終了コード `4` で中止します。`uv` が PATH に無い場合も同様です。
  - Windows では実行中の `skill-tools.exe` を自分自身で置換できないため、更新は本コマンド終了後に別プロセスで始まり、進捗は一時ディレクトリの `skill-tools-update.log` に出ます。完了後に `skill-tools --version` で確認してください。
  - `--dry-run` は実行予定のコマンドを表示するだけです。
  - 更新で何が変わったかは [CHANGELOG.md](../CHANGELOG.md) を見てください。

## フィードバック（`--fb`）

- `--fb <name>` はサブコマンドと併用しない、書き込み専用の入口です。`<name>` はスキル名または canonical ID、`repo-tools.yaml` の登録キーまたはリポジトリ相対 path、`repo-workflows.yaml` の id です。`--fb-kind skill|tool|workflow` を省略すると3種すべてから探し、2件以上一致したら保存せず終了コード `2` で候補を `kind: id`（skill は canonical ID）として出します。0件も終了コード `2` で、`list-skills` / `list-tools` / `workflow list` を案内します。`--fb-text` を省略すると本文は標準入力です。本文が空なら終了コード `1` で保存しません。成功時は保存したファイルの絶対パスだけを標準出力に出します。`--config` / `--source` / `--repo` / `--github-*` は `list-skills` と同じようにカタログを選びます。`OPENROUTER_API_KEY` は不要です。`workflow` コマンドは local source 限定ですが、`--fb` の workflow 名は `repo-workflows.yaml` の id だけを読むので GitHub source でも解決できます。
  - 保存先は `<fbルート>/skills|tools|workflows/<対象名>/<YYYYMMDD-HHMMSS>-fb.md` です。対象名はスキル名、ツールの登録キー、workflow id です。時刻は UTC で、同一秒の衝突は `-2`, `-3` を id 側に付けます（`20260913-123456-2-fb.md`）。ファイルの先頭に YAML frontmatter を付け、その後に本文を受け取ったまま書きます（0.16.0 から。それより前のファイルは本文だけです）。作成は排他的で、既存ファイルは上書きしません。
  - frontmatter のキーは `id`（UUID）・`status`（`open`、対応後は `resolved`）・`kind`（`skill` / `tool` / `workflow`）・`target`（skill は canonical ID、tool は登録キー、workflow は id）・`version`・`installed_version`・`cli_version`（skill-tools 自身の版）・`created`（UTC の `2026-09-13T12:34:56Z`）・`title` です。`--fb-title` を省略すると、題名は本文の最初の空でない行（見出しの `#` を除き 80 文字まで）です。
  - `version` は FB を書いた時点の source の版です。skill は SKILL.md の `meta.version`、tool は `pyproject.toml` / `package.json` の版、workflow は `null` です。
  - `installed_version` は実際に入っていた版です。skill は CWD のプロジェクトの manifest、そこに無ければグローバルの manifest の版で、link 方式ではストアの entry の版を優先します。配置先が複数あって版が違えば `1.2.21, 1.2.22` のように重複を除いて全部書きます。tool は `pyproject.toml` の `[project.scripts]`（`package.json` は `bin`）のコマンドを `--version` 付きで 5 秒まで待って実行し、出力の版を取ります。管理外のコピー・プラグインとして読み込まれたスキル・取得に失敗したときは `null` で、FB は保存し終了コードも変えません。
  - パスに使う対象名はカタログで解決できた値だけです。`[A-Za-z0-9._-]` 以外や `..` を含む名前は保存せず終了コード `2` です。
  - 種別を省略したとき、1種別のカタログが壊れていても他種別の一致は保存できます。`--fb-kind` で指定した種別が壊れているときはそのエラーで止まります。

### `fb list` / `fb resolve`

```powershell
skill-tools fb list
skill-tools fb list alpha --all
skill-tools fb list --fb-kind tool --since 2026-12-01 --json
skill-tools fb resolve <path>... --as fixed --fixed-in 0.16.0 --note "並び順を修正"
skill-tools fb resolve <path> --as wontfix --note "仕様どおり"
```

- `fb list [<name>] [--fb-kind K] [--since YYYY-MM-DD] [--all] [--json]` は FB ルートのファイルを一覧します。既定は `status: open` だけを新しい順に出し、`--all` で対応済みも含めます。`<name>` はフォルダ名（スキル名・登録キー・workflow id）か `target` と一致させます。`--since` は `created` の UTC の日付で絞ります。
- 列は `created`・`kind`・`target`・`version`（記録した版）・`current`（**今の source の版**）・`status`（対応済みは `resolved:<resolution>`）・`title`・`path` です。記録した版と今の版が違うときは `current` に ` *` を付けます（その後に変更があった印）。`--json` では `current_version`・旧形式かどうかの `legacy` も出します。
- source が読めなくても一覧は出し、`current` だけを空にして stderr に警告します。
- `fb resolve <path>... --as fixed|wontfix|invalid|duplicate [--fixed-in <版>] [--note "..."]` は frontmatter に `status: resolved`・`resolution`・`fixed_in`・`note`・`resolved_at` を書きます。本文は変えません。`--as fixed` では `--fixed-in` が必須です。成功したファイルのパスを 1 行ずつ出します。
- `resolve` は FB ルートの外のパス・`<ルート>/skills|tools|workflows/<名前>/<時刻>-fb.md` の形でないパス・シンボリックリンク（Junction を含む）を経由するパスを、どれも書き換える前に終了コード `2` で拒否します。書き込みは同じフォルダの一時ファイルからの置き換えです。
- frontmatter の無い旧形式も読みます。種別・対象はパス、`created` はファイル名、題名は本文の先頭行から決めます。旧形式を `resolve` すると frontmatter を足し、`id` を振り、`version`・`installed_version`・`cli_version` は `null` にします。本文が `---` で始まっていても、必須キー（`id`・`status`・`kind`・`target`・`created`）が揃っていなければ frontmatter とはみなしません。`id:` を含む壊れた frontmatter は stderr に警告して旧形式として扱い、一覧は止めません。
- ここの `status` は、`maintenance/scripts/skill/query/rank_skill_risk.py` の「open fb」（最後の dogfood より新しいファイルの数）とは別物です。
