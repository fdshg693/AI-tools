# Changelog

skill-tools の利用者から見た変更の記録。形は [Keep a Changelog](https://keepachangelog.com/ja/1.1.0/) に合わせ、新しい版を上に書く。

- 見出しは `## <版> - <YYYY-MM-DD>`。版は `pyproject.toml` の `version` と同じ値で、日付はその版をコミットした日。
- 挙動を変えるコミットでは `pyproject.toml` の版を手で上げ（新機能はマイナー、修正はパッチ）、同じコミットでその版の見出しを足す。
- docs・テストだけのコミットでも pre-commit がパッチを自動で上げる。そうした版はここに載せないので、**載っていない版があるのは正常**。
- 内部のリファクタリングは載せない。
- 0.8.4 より前の変更は `git log -- skill-tools`（[AI-tools](https://github.com/fdshg693/AI-tools)）を参照。

## 0.28.0 - 2026-12-21

### Added

- `tools list --json` の各ツールに `editable` を足した。install コマンドに `--editable` があれば `true` で、source の clone をそのまま実行しているので、直した時点で反映される。`false`（`pnpm add -g .` やビルドが要るもの）は直した後に入れ直しが要る。
- `tools reinstall <name>...` で、source を直したツールの install コマンドをもう一度実行できる。名前の指定は必須。editable なツールは入れ直さずに `skip` と出す（`--force` で実行、`--dry-run` で実行せずに表示）。最後に、ツールごとにそのパスが属する git リポジトリと `git status --short` を標準エラーに出し、コミット先を示す。

## 0.27.0 - 2026-12-21

### Added

- `hooks upstream` で、配置先で直したフックのファイルを、元のソース（agent-tooling の `scenarios/`・adapter・共通モジュール）へ書き戻せる。カタログの `sourcemap.json` で差分を元のソースの行へ対応させ、source の `build` で配布ファイルを作り直し、作り直したファイルが配置先と一致したときだけ manifest のハッシュを付け直す。一致しない・ビルドが失敗したときは元のソースを戻して再ビルドし、終了コード 4 で止まる。
- source の配布ファイルもインストール後に変わっていたら衝突として止まる（`--force` で今のソースに当てる）。ビルダーが書いた行への変更・`sourcemap.json` の無いカタログ・`generated/` の未コミットの変更・ビルドに要るツールが無いときも終了コード 4。登録エントリの手編集は書き戻さず `hook.yaml` を直すよう案内する。
- `hooks upstream --patch [FILE]` で、元のソースのパスに読み替えた git 形式の差分を出せる。対応できなかった変更は配布ファイルのパスのまま印を付けて残す。

## 0.26.0 - 2026-12-21

### Added

- `skills upstream --patch [FILE]` で、source にも manifest にも書かずに、インストール時の中身から配置先の中身への差分を git 形式で標準出力（`FILE` を付けたらそのファイル）へ出せる。パスは source のルートからの相対なので、source のリポジトリで `git apply` するか、`feedback add` の本文に貼って渡せる。GitHub source（インストール時に記録した commit と比べる）・別の clone から入れた entry・衝突した entry にも使える。link 方式の entry はストアのコピーとの差分になる。
- `--patch` では、インストール後に source 側も変わっていて元の中身が無いファイルを `base unavailable`、UTF-8 で読めないファイルを `binary` として外し、stderr に出す。`--include-new`・`--include-deleted` は書き戻すときと同じに効く。`--force` とは併用できない（終了コード 2）。
- GitHub source・別の source の entry・衝突で止まったときの案内に、`--patch` を足した。

## 0.25.0 - 2026-12-21

### Added

- `skills upstream` が link 方式（`--mode link`）のスキルも書き戻す。編集が入っているストアのコピーを、ストアの記録したハッシュを基準に copy 方式と同じ 3 者比較で source へ書き戻し、ストアの記録を付け直す。同じストアを指す全プロジェクトの `skills update`・`store update` が drift で止まらなくなる。プロジェクト側の entry は変わらない。ストアの記録の付け直しに失敗したときは終了コード 4 で、source に書いた分を戻す。

## 0.24.0 - 2026-12-21

### Added

- `skills upstream` で、配置先（プロジェクト・`--global`）で直した copy 方式のスキルのファイルを、設定中の local source（この端末の clone）のスキルのディレクトリへ書き戻せる。配置先・source・インストール時に記録したハッシュの 3 者を比べ、source 側も変わっていたファイルは衝突として何も書かずに終了コード 4 で止まる（`--force` で配置先の内容を優先）。書き戻したファイルのハッシュを manifest に記録し直すので、次の `skills update` は drift で止まらない。
- `skills upstream` は、配置先で消したファイルは `--include-deleted`、新しく作ったファイルは `--include-new` を付けたときだけ source に反映する。`.skill-tools` の `include:` で入ったファイル（`.env` など）は書き戻さない。git のコミットはしない。書いたファイルが属する git リポジトリと、版を上げてコミットする案内を出す。link 方式の entry と GitHub source はこの版では扱わない。

## 0.23.0 - 2026-12-20

### Added

- `index search` が、スキル・配布するフック・`repo-tools.yaml` のツールをまとめて順位付けする。結果の `canonicalId` は、種類ごとに `skills install`・`hooks install`・`tools install` へそのまま渡せる（`tools install` は今までどおり local source だけ）。
- `index search --kind skill|hook|tool` で種類を絞れる。繰り返し指定できる。`--kind skill` の順位とスコアは、以前のスキルだけの検索と同じ。
- `index search --json` の各結果に `kind` を足した。フックには `agents`、ツールには `install` も付く。

### Changed

- **`index search` の既定の対象が全種類になった。** スキルだけが要るスクリプトは `--kind skill` を付ける。`--json` の `tool`・`plugin`・`status` は、スキル以外では `null` になる。
- `index search` の表で、`score` の次に `kind` 列が入った（以降の列は 1 つずつ後ろにずれる）。
- `inSourceCatalog` を種類ごとに判定する。カタログが読めない種類だけが `null` になる。カタログに無い結果の警告では、ID の前に種類を出す。

## 0.22.0 - 2026-12-20

### Added

- `index build` が、スキルに加えて、配布するフックと `repo-tools.yaml` のツールもインデックスに入れる。フック・ツールも名前と説明を埋め込み API に送る（ツールの `README.md` は送らない）。`index search` の対象は、この版ではスキルだけのまま。
- フックまたはツールのカタログが読めないとき（サブモジュールが未初期化など）は、警告してその種類だけを飛ばし、スキルのインデックスは作る。

### Changed

- **インデックスの schema が 3 になった。** 以前のインデックスでは `index search` が終了コード `2` で止まるので、一度 `skill-tools index build` を実行して作り直す（全件の埋め込みをやり直す）。
- `index build` は、本文と説明だけでなく、ツールの `install` や表示用パスなどが変わったときも作り直す。完了メッセージは種類ごとの件数を出す。

## 0.21.0 - 2026-12-19

### Added

- **`skill-tools doctor`**: スキル・フック・ツールが動くために、この端末でまだ足りない設定を一覧にする。source の `registry/device-setup.yaml` を読むだけで、何も変更せず、設定の値も表示しない。`--exit-code` を付けると、必須の不足があるとき終了コード `5`。詳細は [docs/doctor.md](docs/doctor.md)。
- グローバル設定の `doctor.profile`・`doctor.skip`。グローバル設定だけで読むキーで、0.20.x 以前はこのキーがあると全コマンドが終了コード `2` で止まる。先に skill-tools を更新してから書く。
- `skills install`・`skills sync`・`hooks install`・`hooks sync`・`tools install` の最後に、新しく入れたものに関係する不足を標準エラーに警告する。終了コードは変わらない。

## 0.20.0 - 2026-12-19

### Added

- **利用記録を開発者の収集 API へ既定で送る。** 対象は、スキル・フックの install / update / remove などの操作と、`feedback add` のフィードバック（本文を含む）。プロジェクトの絶対パスやファイルの中身は送らない。初回は送らずに stderr で 1 度だけ知らせ、次のコマンドから送る。送信に失敗しても、コマンドの結果と終了コードは変わらない。送る内容・手元の記録は [docs/telemetry.md](docs/telemetry.md)。
- 送信を止めるには、グローバル設定に `telemetry: {enabled: false}` を書くか、環境変数 `SKILL_TOOLS_TELEMETRY_DISABLE=1` を設定する。`CI` があるときは自動で止まる。`telemetry` はグローバル設定だけで読むキーで、0.19.x 以前はこのキーがあると全コマンドが終了コード `2` で止まる。
- `config show` に `telemetry.enabled`（理由つき）・`telemetry.user`・`telemetry.endpoint`・`telemetry.outbox`（送信待ちの件数）を足した。
- `events.jsonl` のスキルのイベントに `version`（`meta.version`）を足した。0.19.x 以前の `projects report` は、`version` の付いた行を読めない行として飛ばす。

## 0.19.0 - 2026-12-19

### Added

- `feedback add` / `feedback list` の `--kind` に `hook` を足した。名前はフック ID（`hooks list --all` に出るもの。配布しないフックも含む）で、`<fb ルート>/hooks/<フック ID>/` に保存する。フックには版が無いので、`version`・`installed_version` は `null` になる。

### Changed

- `feedback add` は `--kind` を省くとフックも探す。同名のスキル・ツール・workflow があるときは、今までどおり候補を出して終了コード 2 で止まる。
- `feedback resolve --fixed-in` の説明を「版またはコミット」に改めた（受け付ける値は変わらない）。

## 0.18.0 - 2026-12-16

### Changed

- **破壊的変更: サブコマンドを `skill-tools <グループ> <動詞>` に統一した。** 旧名のエイリアスは無く、旧名は `invalid choice` で終了コード 2 になる。スクリプト・エイリアス・CI で旧名を使っていれば書き換える。

  | 旧                                                     | 新                                                                                     |
  | ------------------------------------------------------ | -------------------------------------------------------------------------------------- |
  | `list-skills`                                          | `skills list`                                                                          |
  | `install-skills`（`install-skills self`）              | `skills install`（`skills install self`）                                              |
  | `installed-skills`（`--unmanaged`・`--check-lock`）    | `skills installed`（同じ）                                                             |
  | `update-skills` / `sync-skills` / `remove-skills`      | `skills update` / `skills sync` / `skills remove`                                      |
  | `adopt`                                                | `skills adopt`                                                                         |
  | `workflow list` / `workflow show`                      | `workflows list` / `workflows show`                                                    |
  | `list-tools` / `install-tools`                         | `tools list` / `tools install`                                                         |
  | `build-index` / `search`                               | `index build` / `index search`                                                         |
  | `report`                                               | `projects report`                                                                      |
  | `--fb NAME [--fb-kind K] [--fb-text T] [--fb-title T]` | `feedback add NAME [--kind K] [--text T] [--title T]`（本文を stdin から読むのは同じ） |
  | `fb list [--fb-kind K]` / `fb resolve`                 | `feedback list [--kind K]` / `feedback resolve`                                        |

  `hooks ...`・`store ...`・`projects list|scan|prune|forget`・`config ...`・`status`・`lock`・`self-update` は変わらない。

- `skill-tools.lock` のヘッダーのコメントが新しいコマンド名になった。既存の lock ファイルは、次に `lock`（または `lockfile: true` での自動書き直し）が走ったときにヘッダーの 3 行だけ書き換わる。`skills installed --check-lock`・`skills sync --locked` はヘッダーを比べないので、古いヘッダーのままでも通る。
- `docs/commands.md` を廃止し、コマンドごとの挙動と例を `--help`（各コマンドの説明と `examples:`）に移した。全コマンドの `--help` を 1 枚にした [docs/cli-reference.md](docs/cli-reference.md) は生成物。
- 実行ログで伏せる値の表記を `[feedback text redacted]`・`[feedback list output redacted]` に改めた（伏せる対象は `feedback add --text/--title`・`feedback resolve --note` と `feedback list` の出力）。

## 0.17.3 - 2026-12-16

### Fixed

- ホームで `installed-skills` などを実行したとき、ホームを project として台帳に載せない（0.6.0 より前の版がホームに残した manifest）。そこでの操作はイベントにも記録しない。すでに台帳に載っているホームの行は、`report`・`status --all-projects`・`installed-skills --unmanaged --all-projects` も `home` として飛ばし、`report` で数えない。
- `sync-skills --all-projects` は、`install_skills` が空で飛ばすスコープの journal を復旧しない。
- `installed-skills --unmanaged` と `adopt` は、リンクになっている `.venv`・`node_modules` など（リンク切れを含む）を、実フォルダと同じく無視する。以前はそれだけで `modified` になっていた。

## 0.17.2 - 2026-12-16

### Fixed

- 複数の target に入れたスキルの一部の target だけを `remove-skills` で外したとき、`remove` イベントを記録しない。`report` の `removes` が多く数えられていた。そのスコープの manifest からスキルが無くなったときだけ `remove` を記録する。
- `events.jsonl` への追記の間、専用のロック（`events.lock`）を取る。Windows で同時に実行したコマンドの記録が消える・壊れることがあった。

## 0.17.1 - 2026-12-16

### Fixed

- `sync-skills --locked` が配置先を比べるようになった。すでに入っているスキルは `installed-skills --check-lock` と同じく比べ、これから入れるスキルは hash に加えて配置先も比べる。**これまで配置先がずれていても通っていた CI の `--locked` が、終了コード 4 で止まるようになる**（誤って通っていたもの）。
- lockfile が 2 つの target に記録しているスキルが片方にしか入っていないとき、`--locked` が `install-skills --target <名前>` を案内する。

### Changed

- `--check-lock` と `--locked` は、スキルの `mode` と `source`（GitHub の ref・commit）だけの違いを `note` の行にとどめ、失敗にしない。

## 0.17.0 - 2026-12-16

### Added

- `remove-skills --keep-files <skill>...` で、ファイルを残して管理だけを外す（copy 方式のみ）。入れたスキルを改造・改名する前に使う。

### Changed

- 配置先（ディレクトリ・リンク）が丸ごと無い entry を、`remove-skills` と `sync-skills` の削除の段階が `--force` なしで manifest から外す（`forget ... (directory missing)`。警告付き）。以前は `managed installation is missing` で止まり、`--force` でも外せなかった。
- `update-skills` / `sync-skills --update` は配置先が無い entry で止まるとき、直し方（`update-skills --force`・`install-skills --overwrite`・`remove-skills`）を案内する。copy 方式は `update-skills --force` でディレクトリごと入れ直せる。
- `--update` なしの `sync-skills` は、一覧に残るスキルの配置先が無いと stderr に警告を出す。

## 0.16.0 - 2026-12-16

### Added

- `--fb` が保存するファイルの先頭に frontmatter（`id`・`status`・`kind`・`target`・`version`・`installed_version`・`cli_version`・`created`・`title`）を付ける。FB を書いた時点の source の版と、実際に入っていた版が分かる。
- `--fb-title` で FB の題名を付ける（省略時は本文の最初の行）。
- `fb list` で、未対応の FB を記録した版・今の source の版と並べて一覧する。
- `fb resolve --as fixed|wontfix|invalid|duplicate [--fixed-in <版>]` で、FB を対応済みにする。

### Changed

- 実行ログで `--fb-title`・`--note` の値と `fb list` の出力を伏せる。

## 0.15.0 - 2026-12-04

### Added

- `hooks install` が GitHub Copilot 向けのフック（`agent_sessions`・`notify`）を配置し、登録ファイルへエントリを足せるようになった。

## 0.14.0 - 2026-11-28

### Added

- `config explain <skill>` で、スキルの配置先がどの設定キー・層から決まったかを表示する。
- `--dry-run` の表示に、配置先を決めた設定キーの注記を付ける。

## 0.13.0 - 2026-11-27

### Added

- `report` で、スキルごとのインストール数をプロジェクト台帳・manifest・操作の記録から集計する。
- `list-skills --with-counts` で、一覧にインストール数を添える。

## 0.12.0 - 2026-11-27

### Added

- `installed-skills --unmanaged` で、手でコピーした・古い版で入れたなど、manifest に載っていないスキルを一覧する。
- `adopt` で、source と同一のコピーをファイルを動かさずに manifest へ登録する。

## 0.11.0 - 2026-11-27

### Added

- `status` で、プロジェクトに入っているスキル・フックが source より古いかを読み取り専用で表示する。
- `update-skills` などに `--all-projects` を付けると、台帳にある全プロジェクトへまとめて適用する。
- `sync-skills --update`（設定では `sync.update`）で、同期のついでに既に入っているスキル・フックも更新する。

## 0.10.0 - 2026-11-27

### Added

- コミットできる lockfile `skill-tools.lock` と、それを書く `lock`、従って入れる `sync-skills --locked`、ずれを検査する `installed-skills --check-lock`。

### Changed

- manifest が各スキルの `meta.version` を記録する（schema v4）。`update-skills` は版の変化を表示する。

## 0.9.0 - 2026-11-27

### Added

- スキル・フックを入れたプロジェクトを台帳に記録し、操作の履歴を残す。`projects` サブコマンドで一覧・確認する。

## 0.8.4 - 2026-11-27

### Changed

- `skill-tools --help` のサブコマンドを「skills」「hooks」「tools」「search」「status & config」のまとまりで表示する。
- README の詳細を `docs/` のページに分けた。
