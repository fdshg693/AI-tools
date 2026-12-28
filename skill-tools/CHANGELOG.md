# Changelog

skill-tools の利用者から見た変更の記録。形は [Keep a Changelog](https://keepachangelog.com/ja/1.1.0/) に合わせ、新しい版を上に書く。

- 見出しは `## <版> - <YYYY-MM-DD>`。版は `pyproject.toml` の `version` と同じ値で、日付はその版をコミットした日。
- 挙動を変えるコミットでは `pyproject.toml` の版を手で上げ（新機能はマイナー、修正はパッチ）、同じコミットでその版の見出しを足す。
- docs・テストだけのコミットでも pre-commit がパッチを自動で上げる。そうした版はここに載せないので、**載っていない版があるのは正常**。
- 内部のリファクタリングは載せない。
- 0.8.4 より前の変更は `git log -- skill-tools`（[AI-tools](https://github.com/fdshg693/AI-tools)）を参照。

## 0.49.0 - 2026-12-29

### Removed

- source の SSOT yaml（`ai-tools.yaml`・`repo-tools.yaml`・`repo-hooks.yaml`・`repo-templates.yaml`・`device-setup.yaml`）を、source のルートから読まなくなった。`registry/<name>` だけを読む。**`registry/` ができた 2026-11-10 より前のコミットを source に固定していると読めないので、新しいコミットに変える。** yaml をルートに置いている自作の source は、`registry/` に移す。

## 0.48.2 - 2026-12-28

### Fixed

- Windows で複数の `skill-tools` を同時に動かすと、ロックの取得が `Permission denied` で失敗し、コマンドが止まったり操作の記録が抜けたりすることがあったのを直した。

## 0.48.0 - 2026-12-28

### Changed

- 送信に同意していて `telemetry.user` を書いていない端末では、`feedback add` で送る内容に、グローバルの Git の `user.name` を付ける。初めて使うときに stderr で 1 度だけ案内し、その 1 件は名前なしで送る。**名前を付けたくなければ、グローバル設定に `telemetry: {user: ""}` と書く。** 同意していない端末では、今までどおり何も送らず、Git の設定も読まない。[docs/telemetry.md](docs/telemetry.md#名前)
- `config show` の `telemetry.user` に、名前がどこから来たかを出す。

## 0.47.0 - 2026-12-28

### Added

- クラウドも読む `feedback list` に、誰から届いたかの `by` 列を足した。自分の端末からの分は `me`、ほかは送る側の名前と `install_id` の先頭 8 桁。`--by me` / `--by others` で絞り込める。`--json` には `mine`（真偽値）を足した。手元だけの一覧の列は変わらない。試験的な機能。[docs/telemetry.md](docs/telemetry.md#誰から届いたかを見分ける)
- グローバル設定の `telemetry.my_installs` に、ほかの自分の端末の `install_id` を登録できる。**書くと 0.46.x 以前の全コマンドが終了コード `2` になるので、先に更新する。**
- `config show` に、この端末の `install_id` の先頭 8 桁とファイルの場所、登録した端末の数を出す。

### Fixed

- 設定ファイルが UTF-8 でないとき、内部エラーで落ちていた。設定の誤りとして、終了コード `2` で止まる。

## 0.46.4 - 2026-12-28

### Fixed

- フックの登録ファイルが、JSON としては正しいが形が違う（`{"hooks": []}` など）とき、`status` がエラーで止まっていた。読めない登録ファイルと同じく、そのフックを `drifted` と出して続ける。

## 0.46.3 - 2026-12-28

### Fixed

- `SKILL.md` に値の無い `meta:` を書いたスキルを `skills install` / `skills sync` で入れると、端末に足りない設定の確認が行われず、`could not check the settings this needs` と出ていた。カタログと同じく「meta なし」と読む。

## 0.46.2 - 2026-12-28

### Fixed

- 設定の `hooks.agents.<agent>` の `destination`・`global_destination` に `"."` を書くと、内部エラー（`IndexError`）で落ちていた。設定の誤りとして、終了コード `2` で止まる。

## 0.46.0 - 2026-12-28

### Added

- `notes list [<skill>]` / `notes show <skill>` で、source にあるリポジトリごとのメモ（`repo-notes/<repo_id>/`）の一覧と本文を出す。source を直接読むので、導入していないスキル・link 方式・`--global`・`repo_notes.include` に書いていないリポジトリの分も読める。`--from <repo_id>` でリポジトリを選ぶ（`.` は今のリポジトリ。`show` の既定）。試験的な機能。

### Changed

- link 方式と `--global` でメモを入れなかったときの `note:` に、読むためのコマンド（`notes show`）を出す。

## 0.45.0 - 2026-12-28

### Added

- `skills upstream`（`--patch` も）が、自分の `repo_id` の `repo-notes/<repo_id>/` に書いた Markdown を、`--include-new` なしでも source へ書き戻す。ほかのリポジトリのメモ・Markdown でないファイル・link 方式と `--global` のスキルにあるメモは、理由を出して飛ばす（`--force` でも同じ）。メモだけのときは、版を上げる案内をしない。[docs/upstream.md](docs/upstream.md)

### Changed

- 残していないメモで止まったときに、`skills upstream` で残せることを案内する。

## 0.44.0 - 2026-12-28

### Added

- スキルの `repo-notes/<repo_id>/` に置いた Markdown（リポジトリごとのメモ）のうち、自分の `repo_id` の分だけを導入先に入れる。設定 `repo_notes: {include: [<repo_id>, ...]}` で、ほかのリポジトリの分も入れる（`"*"` は全部）。`skills install` / `update` / `sync` / `diff` / `adopt`・`skills installed --unmanaged`・`status` が同じ選び方を使う。`--mode link` と `--global` には入れず、`note:` で知らせる。試験的な機能。**`repo_notes` を書いたプロジェクトでは、0.43.x 以前の全コマンドが終了コード `2` になる。**[docs/configuration.md](docs/configuration.md#repo_notes)

## 0.43.0 - 2026-12-28

### Changed

- スキルのフォルダの `repo-notes/` に、source に無く記録も無いファイルがあると、フォルダを置き換える・消すコマンド（`skills update` / `remove` / `sync`、`skills install --overwrite`、`store update`、`store gc`）が、名前を出して終了コード `4` で止まる。今までは `note:` を出して、フォルダごと消していた。捨てるときは `--force`（`skills install` と `store gc` ではファイルを消す）。[docs/safety.md](docs/safety.md)
- スキルの `repo-notes/` を配らない（リポジトリごとのメモの置き場所。0.44.0 から、必要な分だけを配る）。

## 0.42.0 - 2026-12-28

### Added

- `proposals list [--from <repo_id>] [--all] [--json]` で申請を一覧し、`proposals resolve <path> --as registered|declined|duplicate [--id <canonical ID>] [--note <メモ>]` で結果を記録する。申請元では `proposals list --from . --all` で結果が分かる。`resolve` は記録するだけで、スキルを登録しない。

## 0.41.0 - 2026-12-28

### Added

- `proposals add <スキルのフォルダ> --reason "<理由>"` が、導入先で作ったスキルを、source への登録の申請として FB のルートの `proposals/` に写す。写すだけで、カタログには入らず、どこへも送らない。`--dry-run` で写すファイルを先に確かめられる。リンクを含む・200 ファイルか 10 MB を超える・同じ名前がカタログにあるときは、何も書かずに終了コード `2`。

### Fixed

- `feedback` の `--text`・`--title`・`--note` を縮めて書いた（`--tex` など）ときも、値を実行ログで伏せる。

## 0.40.0 - 2026-12-28

### Added

- `skills diff <skill>` が、入っているファイルから元のファイルへの差分を出す。手元の変更も含む。何も書き換えず、差分があっても終了コードは `0`。UTF-8 でないファイルは名前だけを出す。

## 0.39.0 - 2026-12-28

### Added

- `skills update`・`skills sync --update`・`store update`（`--dry-run` も）が、更新するスキルごとに、source で変わったファイル（`changed` / `added` / `removed`）を出す。スキルのフォルダ直下に `CHANGELOG.md` があれば、記録した版より後、今の版までの内容も出す。出せないとき（版が無い・上がっていない・`X.Y.Z` でないなど）は理由を 1 行で出す。追加した行はすべて字下げしてあり、`update` などの行の形は変わらない。
- `skills upstream` が、配置先のスキル直下に作られた `CHANGELOG.md` を飛ばしたことを表示する。

### Changed

- スキルのフォルダ直下の `CHANGELOG.md` を導入先に配らない。**0.38.x 以前で入れたスキルに `CHANGELOG.md` があれば、次の更新で 1 度だけ `removed: CHANGELOG.md` と出る。** 0.38.x 以前はこのファイルも配るので、新旧の版を混ぜて使うと `skill-tools.lock` のハッシュも合わない。同じプロジェクトで使う skill-tools の版をそろえる。[docs/bundle-policy.md](docs/bundle-policy.md)

### Fixed

- 手元の変更だけを `skills update --force` で戻すときに、`content changed, version not bumped` と出ない。

## 0.38.0 - 2026-12-28

### Added

- `feedback add` が、どのリポジトリで書いたか（`repo_id`）を FB ファイルの `from` に残す。決まらないときは `null` で保存する。収集 API には送らない。
- `feedback list --from <repo_id>` で、そのリポジトリで書いた FB だけを一覧する。`--from .` は今いるリポジトリを指す。送信元の無い FB（この版より前のファイルと、クラウドから取った分）は出さず、件数を stderr に出す。付けないときは今までどおり全件を出す。
- `feedback list --json` の各項目に `from` を足した。

### Changed

- `feedback list` の表に `from` の列を足し、対応済みの行の `status` に直した版も出す（`resolved:fixed (0.37.0)`）。

## 0.37.0 - 2026-12-28

### Added

- リポジトリの識別子 `repo_id`。`origin` の URL から `owner/repo`（github.com 以外は `host/owner/repo`）を作り、`config show` に出す。プロジェクトの `skill-tools.yaml` に `repo_id:` を書くと上書きできる。グローバル設定に書くと終了コード 2 になる。**`repo_id` を書いた設定では、0.36.x 以前の skill-tools は全コマンドが終了コード 2 になる。** [docs/configuration.md](docs/configuration.md#repo_id)

## 0.36.0 - 2026-12-27

### Added

- フックのカタログの版 2 を読む。版 1 も今までどおり読め、登録するコマンドも変わらない。**版 2 のカタログを配る source では、0.35.x 以前の skill-tools の `hooks` のコマンドは終了コード 2 になる。** 先に skill-tools を更新する。
- `hooks list --json` の各エージェントに `onError`（`pass` / `deny`、版 1 のカタログでは `null`）を足した。

### Fixed

- 版 2 のカタログで `onError: pass` のフックは、登録したファイルが無くなってもツールの呼び出しを止めない（今までは Claude Code・Codex・Cursor・Copilot で、対象のツールがすべて止まった）。`deny` のフックは今までどおり止まる。
- 版 2 のカタログから Claude Code に入れたフックが、同じ `.claude/settings.json` を読む GitHub Copilot CLI で、一部のツールを拒否しない。
- どちらも `hooks update` で入れ直すと効く。登録が変わるので、Codex では `/hooks` で信頼し直す。

## 0.35.0 - 2026-12-27

### Added

- `feedback list --cloud` で、収集 API に届いたフィードバックも手元の分と合わせて一覧できる。グローバル設定に `telemetry: {fetch_feedback: true}` を書くと毎回読む（`--no-cloud` でその回だけ止める）。AWS CLI のログインと、保存先のテーブルを読む権限が要る。既定では今までどおり手元の分だけを出し、通信しない。**`fetch_feedback` を書いたグローバル設定では、0.34.x 以前の skill-tools は全コマンドが終了コード 2 になる。** [docs/telemetry.md](docs/telemetry.md)
- `feedback list --json` の各項目に `origin`（`local` / `cloud`）を足した。
- `feedback resolve` が、取得したクラウドのフィードバックのファイルも受け付ける（印が付くのはこの端末だけ）。

## 0.34.3 - 2026-12-27

### Changed

- `telemetry.enabled: true` の端末が送るフィードバックの `id` を、FB ファイルの `id` と同じにした（今までは送るたびに別の値を作っていた）。送った記録と手元のファイルを対応付けられる。

## 0.34.0 - 2026-12-26

### Changed

- **利用記録の送信を、既定で無効にした。** グローバル設定に `telemetry: {enabled: true}` を書いた端末だけが送る（今までは、止めない限り送っていた）。書いていない端末では送信が止まり、残っていた送信待ちも送らずに捨てる。送っていないことと有効にする方法を、stderr に 1 度だけ案内する。
- `enabled: true` を以前から書いていた端末でも、更新後の最初の 1 回だけは、残っていた送信待ちを捨てる。同意の前の記録と見分けられないため。
- `enabled: true` の端末では、最初の記録をそのコマンドの最後に送る（今までは告知だけを出し、次のコマンドから送っていた）。
- 0.33.x 以前の版は、更新するまで今までどおり既定で送る。

## 0.33.0 - 2026-12-26

### Changed

- `index build` が `OPENROUTER_API_KEY` 無しでも動く。前回のベクトルが使える項目は引き継ぎ、残りは埋め込み無しで書いて、その件数を警告し、終了コード 0 で終わる（今までは終了コード 1）。後からキーを設定して `index build` を実行すると、7 日以内のインデックスでも足りない埋め込みを足す。キーがあるのに API が失敗したときは、今までどおりエラーで止まり、今あるインデックスを残す。
- インデックスの形式を 4 に上げた。形式 3 のインデックスはそのまま使え、ベクトルも引き継ぐ。**形式 4 のインデックスは、0.31.x 以前の skill-tools では読めない。** 同じ `index.path` を使う端末では、すべて更新する。

## 0.32.0 - 2026-12-26

### Changed

- `index search` が `OPENROUTER_API_KEY` 無しでも動く。語彙検索だけで結果を返し、意味検索を使っていないことを stderr に 1 行で知らせて、終了コード 0 で終わる（今までは終了コード 1）。キーがあっても API につながらない・失敗したときは、同じように理由を知らせて語彙検索に切り替える。API の応答を待つ上限は 60 秒から 10 秒に縮めた。

### Added

- `index search --json` の各結果に、使った方式 `method`（`hybrid` / `lexical`）を足した。
- 埋め込みの無い行を持つ形式 4 のインデックスを読める。形式 3 も今までどおり読める。

## 0.31.11 - 2026-12-26

### Changed

- `index search` の語彙検索が、本文に加えて名前と説明も見る。今までスキルの名前と説明は意味検索だけが使っていた。日本語の質問では、ひらがなだけの区切り（「から」「する」など）を順位付けに使わず、「PDFから」の `PDF` や `translate_prompt` の `prompt` のような語も一致する。結果の順位は変わる。インデックスの作り直しは要らない。

## 0.31.9 - 2026-12-26

### Changed

- GitHub source のサブモジュールのツリーを、コマンドが参照したものだけ取得する。API の回数が減り、`GITHUB_TOKEN` が無くても続けて実行できる回数が増える。使わないサブモジュールのツリーを取れないことでは止まらなくなった。使うサブモジュールのツリーを取れないときは、今までどおり終了コード 3 で、何も書かずに止まる。`skills install --no-deps` などの最後に出る足りない部品の案内だけは、確かめられなかったと警告して終える。

## 0.31.6 - 2026-12-26

### Changed

- GitHub source のファイルを、1 件ずつの API ではなくリポジトリごとの書庫のダウンロードで読む。`GITHUB_TOKEN` が無くても API のレート制限に当たりにくくなり、`skills install`・`templates install`・`index build` などが速くなる。導入されるファイルの中身は変わらない。書庫が使えないときは、警告を 1 行出して今までの読み方に切り替える。

## 0.31.4 - 2026-12-26

### Fixed

- GitHub から入れた（editable でない）skill-tools で、`skill-tools --version` が `FileNotFoundError` で落ちていたのを直した。

## 0.31.0 - 2026-12-25

### Added

- `skills upstream` で、配置先（プロジェクト・`--global`）で直した copy 方式のスキルのファイルを、設定中の local source（この端末の clone）のスキルのディレクトリへ書き戻せる。配置先・source・インストール時に記録したハッシュの 3 者を比べ、source 側も変わっていたファイルは衝突として何も書かずに終了コード 4 で止まる（`--force` で配置先の内容を優先）。書き戻したファイルのハッシュを manifest に記録し直すので、次の `skills update` は drift で止まらない。
- `skills upstream` は、配置先で消したファイルは `--include-deleted`、新しく作ったファイルは `--include-new` を付けたときだけ source に反映する。`.skill-tools` の `include:` で入ったファイル（`.env` など）は書き戻さない。git のコミットはしない。書いたファイルが属する git リポジトリと、版を上げてコミットする案内を出す。
- `skills upstream` が link 方式（`--mode link`）のスキルも書き戻す。編集が入っているストアのコピーを、ストアの記録したハッシュを基準に copy 方式と同じ 3 者比較で source へ書き戻し、ストアの記録を付け直す。同じストアを指す全プロジェクトの `skills update`・`store update` が drift で止まらなくなる。プロジェクト側の entry は変わらない。ストアの記録の付け直しに失敗したときは終了コード 4 で、source に書いた分を戻す。
- `skills upstream --patch [FILE]` で、source にも manifest にも書かずに、インストール時の中身から配置先の中身への差分を git 形式で標準出力（`FILE` を付けたらそのファイル）へ出せる。パスは source のルートからの相対なので、source のリポジトリで `git apply` するか、`feedback add` の本文に貼って渡せる。GitHub source（インストール時に記録した commit と比べる）・別の clone から入れた entry・衝突した entry にも使える。link 方式の entry はストアのコピーとの差分になる。
- `--patch` では、インストール後に source 側も変わっていて元の中身が無いファイルを `base unavailable`、UTF-8 で読めないファイルを `binary` として外し、stderr に出す。`--include-new`・`--include-deleted` は書き戻すときと同じに効く。`--force` とは併用できない（終了コード 2）。
- GitHub source・別の source の entry・衝突で止まったときの案内に、`--patch` を足した。
- `hooks upstream` で、配置先で直したフックのファイルを、元のソース（agent-tooling の `scenarios/`・adapter・共通モジュール）へ書き戻せる。カタログの `sourcemap.json` で差分を元のソースの行へ対応させ、source の `build` で配布ファイルを作り直し、作り直したファイルが配置先と一致したときだけ manifest のハッシュを付け直す。一致しない・ビルドが失敗したときは元のソースを戻して再ビルドし、終了コード 4 で止まる。
- source の配布ファイルもインストール後に変わっていたら衝突として止まる（`--force` で今のソースに当てる）。ビルダーが書いた行への変更・`sourcemap.json` の無いカタログ・`generated/` の未コミットの変更・ビルドに要るツールが無いときも終了コード 4。登録エントリの手編集は書き戻さず `hook.yaml` を直すよう案内する。
- `hooks upstream --patch [FILE]` で、元のソースのパスに読み替えた git 形式の差分を出せる。対応できなかった変更は配布ファイルのパスのまま印を付けて残す。
- `tools list --json` の各ツールに `editable` を足した。install コマンドに `--editable` があれば `true` で、source の clone をそのまま実行しているので、直した時点で反映される。`false`（`pnpm add -g .` やビルドが要るもの）は直した後に入れ直しが要る。
- `tools reinstall <name>...` で、source を直したツールの install コマンドをもう一度実行できる。名前の指定は必須。editable なツールは入れ直さずに `skip` と出す（`--force` で実行、`--dry-run` で実行せずに表示）。最後に、ツールごとにそのパスが属する git リポジトリと `git status --short` を標準エラーに出し、コミット先を示す。

## 0.30.0 - 2026-12-24

### Added

- テンプレートが、一緒に使うスキル・フック・ツールを `template.toml` の `[bundle]` に書ける。詳しくは [docs/templates.md](docs/templates.md#一緒に入る部品bundle)。0.29.x 以前は警告して無視する（0.26.0 以前はエラーになる）。
- `templates install --no-deps`: 同梱のスキル・フックを入れず、名前を知らせるだけにする。`--agent a,b`: 同梱のフックを登録するエージェントを指定する。
- `status` が、入っていない同梱の部品を `bundle-missing` の行で、直すコマンドとともに出す（`--json` では `bundles`）。要対応には数えない。
- `templates update` が、入っていない同梱の部品を知らせる。
- `templates list --json` と `index search --json` に `bundle` が載る。検索結果に出るのは `index build` をし直してから。

### Changed

- **`templates install` が、同梱のスキル・フックと、そのスキルが必須とする部品も入れる**。フックは登録ファイル（`.claude/settings.json` など）にも書く。ツールは導入コマンドを案内する。
- 導入済みのテンプレートへの `templates install` は、同梱の部品が欠けていれば、テンプレートのファイルには触れずに欠けたものだけを入れる。欠けが無ければ、これまでどおり止まる。
- `skills sync`・`hooks sync` が、導入済みのテンプレートに同梱の部品を消さない。消すものがあるのに `skill-tools.templates.lock` か source のテンプレートを読めないときは、何も消さずに止まる。
- `skills sync --locked` が、lockfile にある同梱のスキルを、`install_skills` に無くても入れる。

## 0.29.0 - 2026-12-24

### Added

- `skills install --no-deps`: 必須のスキル・フックを入れず、不足を警告するだけにする。
- `skills install --agent a,b`: 必須のフックを登録するエージェントを指定する。
- `skills install` が、関連するスキル（`meta.requires_skills`）のうち入っていないものを `related:` の 1 行で知らせる。
- `hooks install` が、そのフックを必須とするスキルが入っていなければ、名前と導入コマンドを知らせる（local source のみ）。`tools install` は、そのツールを使うスキルの名前を知らせる。

### Changed

- **`skills install` が、必須のスキルとフック（`meta.needs_skills`・`meta.needs_hooks`）も同じ範囲に入れる**。フックは登録ファイル（`.claude/settings.json` など）にも書く。入れたものは `needed by <名前>` と出し、`--dry-run` でも同じ内容を出す。既に入っている部品は、`--overwrite` を付けても変えない。詳しくは [docs/needs.md](docs/needs.md)。
- 導入済みのスキルを指定した `skills install` は、必須の部品が欠けていれば、スキルには触れずに欠けたものだけを入れる。欠けが無ければ、これまでどおり `skill already exists` で止まる。
- 必須のフックを登録するエージェントが決まらないときは、何も書かずに終了コード `2` で止まる。

## 0.28.0 - 2026-12-24

### Added

- スキルが `SKILL.md` の `meta.needs_skills`・`meta.needs_hooks` に書いた必須のスキル・フックを扱う。詳しくは [docs/needs.md](docs/needs.md)。
  - `status` が不足を `needs-missing` の行で、必要とするスキルと直すコマンドとともに出す（`--json` では `needs`）。`--exit-code` では要対応として `5` になる。
  - `skills update`・`hooks update` が不足を警告する。`skills remove`・`hooks remove` は、必要とするスキルが残っていれば警告して消す。
- 設定 `needs.skip`: 無くてよい部品を、理由を付けて外す。**0.27.x 以前はこのキーのある設定で止まる**ので、先に更新する。

### Changed

- **`skills sync` が、`install_skills` のスキルが必須とするスキルも入れ、消さない**。フックは入れず、不足を警告する。`--locked` は必須を足した一覧を lock と比べる。
- `hooks sync` が、入っているスキルが必須とするフックを、`hooks.install` に無くても消さない。

## 0.27.0 - 2026-12-24

### Removed

- **`skill-tools workflows list` / `workflows show`** と、それが読む `repo-workflows.yaml`。載っていた手順は `ms-learn`・`tav-cli` スキルにある。
- `feedback` の種別 `workflow`（`--kind workflow`）。フィードバック置き場の `workflows/` に残っている過去の記録は消さないが、`feedback list` には出ず、`feedback resolve` でも扱えない。

## 0.26.1 - 2026-12-24

### Changed

- `template.toml` に知らないキーがあっても、警告を stderr に出して無視する。以前は 1 件あるだけで、すべてのテンプレートが使えなくなった。`schema` が `1` 以外のときは、これまでどおりエラーになる。

## 0.26.0 - 2026-12-23

### Added

- `feedback add` がテンプレートを受け付ける（`--kind template`）。source の版と、このプロジェクトに入っている版を記録する。`feedback list` は今の版と並べる。
- `projects report --kind template`: テンプレートごとの今の導入数と、導入・更新・削除の累計回数。

### Changed

- **`templates install` / `update` / `remove` を `events.jsonl` に記録し、既定で収集 API へ送る**。送るのは操作・テンプレート名・版・プロジェクトのハッシュなどで、ファイル名や衝突の有無は送らない。止め方は今までと同じ（[docs/telemetry.md](docs/telemetry.md)）。
- `--kind` を付けない `feedback add` がテンプレートも探す。同じ名前のスキルやツールがあれば、候補を出して止まる。

## 0.25.0 - 2026-12-23

### Added

- **`skill-tools templates install|installed|update|diff|remove`**: テンプレートをプロジェクトに導入し、更新する。更新は、手元で変えていないファイルと、`AGENTS.md` の「導入先固有の運用」より前を新しい版にする。自分で書いたファイルと書き足しは残る。手元と上流の両方で変わったファイルだけを衝突として差分で示し、`--theirs` / `--ours` / `--local` で片付ける。メジャーの更新は `--major` を付けるまで見送る。詳しくは [docs/templates.md](docs/templates.md)。
- 導入の記録は、プロジェクトのルートの `skill-tools.templates.lock` に置く。導入したファイルと一緒にコミットする。
- 手でコピーしたテンプレートも、同じ場所に `templates install` を実行すれば管理に入る。
- `status` がテンプレートの状態も出す（`--json` では `templates`）。手元だけの変更は `customized` で、`--exit-code` の対象にしない。

### Changed

- `projects list` に `templates` の列が `status` の前に入った（`--json` では `templates`）。`projects scan`・`status --all-projects` などは、`skill-tools.templates.lock` だけがあるプロジェクトも扱う。
- `index search` で見つけたテンプレートの `canonicalId` を、`templates install` へそのまま渡せる。

## 0.24.0 - 2026-12-23

### Added

- **`skill-tools templates list`**: source の `repo-templates.yaml` が指すフォルダのテンプレート（プランや設計判断の記録など、リポジトリにコピーして使うフォルダ）を、名前・版・既定の導入先・説明で一覧にする。`--json` では、場所・一緒に導入するテンプレート・導入後に行うことも出す。導入のコマンドはまだ無い。
- `index build` / `index search` の対象にテンプレートを足した。`--kind template` で絞れる。`--json` のテンプレートの結果には `version` と `installTo` が付く。
- GitHub API の上限に達したときのエラーで、`GITHUB_TOKEN` が未設定なら設定を案内する。

### Changed

- `--kind` を付けない `index search` の結果にテンプレートも混ざる。0.23.x 以前は、この版が作ったインデックスを `unknown kind` で読めない。古い版を併用する端末では、すべて更新する。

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
